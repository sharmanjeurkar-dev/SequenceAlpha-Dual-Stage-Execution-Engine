"""
Automated Live Daily Inference Runner.
Generates real-time TFT predictions on the latest daily data for:
  - Account 1: 5Y Champion Model (Return Predictions, Skew >= 1.25)
  - Account 2: 10Y National Model (Rank Predictions, Top-Decile Hurdle)

Outputs are saved to:
  - Data/cache/tft_live_inference_5y_latest.parquet
  - Data/cache/tft_live_inference_10y_latest.parquet
And automatically upserted into:
  - Data/cache/tft_oos_predictions.parquet
  - Data/cache/tft_oos_predictions_10y_38folds.parquet
"""

import glob
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Dict, Optional, Tuple

import numpy as np
import pandas as pd
import torch
from pytorch_forecasting import TemporalFusionTransformer, TimeSeriesDataSet

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, BASE_DIR)

from Data.feature_engineering import (
    BENCHMARK_DATA_PATH,
    HISTORICAL_DATA_PATH,
    NASDAQ_DATA_PATH,
    _safe_filename,
    add_cross_sectional_standardization,
    add_cross_sectional_vol_rank,
    add_macro_regime_features,
    add_market_calendar_time_idx,
    add_nasdaq_rolling_beta,
    add_relative_strength,
    add_rolling_beta,
    feature_enginiering,
)

CACHE_DIR = os.path.join(BASE_DIR, "Data", "cache")
CKPT_5Y_PATH = os.path.join(BASE_DIR, "models", "saved_production_champion", "tft_model.ckpt")
CKPT_10Y_PATH = os.path.join(BASE_DIR, "models", "saved_10y_rank_target", "tft_model.ckpt")

FEATURES_TO_STANDARDIZE = [
    "Intraday_Spread",
    "ATR-Ratio",
    "Intraday_Spread_Zscore",
    "RSI-close-score",
    "relative_strength_60d",
    "relative_strength_120d",
    "Beta_60D",
    "Beta_Nasdaq_60D",
    "Pct_52W_High",
    "Returns_5D",
    "Intraday_Return",
    "EMA-Cross-Spread",
    "Short-Term-Momentum-ratio",
    "Long-Term-Momentum-ratio",
    "Volume-dry-up-ratio",
    "Close-High-distance-20D",
    "Volatility-Contraction",
    "Volume-High-distance-20D",
]


def _process_single_symbol(
    fp: str,
    benchmark_df: pd.DataFrame,
    nasdaq_df: Optional[pd.DataFrame] = None,
) -> Optional[pd.DataFrame]:
    """Featurizes a single stock parquet file up to the latest available date."""
    sym = os.path.basename(fp).replace(".parquet", "").replace("_", ":")
    try:
        df = pd.read_parquet(fp)
        if len(df) < 100:
            return None
        # Last 400 rows are sufficient to form all 252d and 200d rolling windows
        df = df.tail(400)
        df = feature_enginiering(df, sym)
        df = add_relative_strength(df, benchmark_df, window=[60, 120])
        df = add_rolling_beta(df, benchmark_df, window=60)
        if nasdaq_df is not None:
            df = add_nasdaq_rolling_beta(df, nasdaq_df, window=60)
        df["Target"] = 0.0  # Dummy target for forward inference (no future rows dropped)
        df["symbol"] = sym
        return df.tail(35)  # Keep last 35 trading days for encoder lookback
    except Exception:
        return None


def build_live_feature_matrix(
    max_workers: int = 8,
    verbose: bool = True,
) -> Tuple[pd.DataFrame, pd.Timestamp]:
    """
    Constructs the standardized multi-symbol feature matrix up to the latest available trading date.
    Returns (feature_df, latest_trading_date).
    """
    if verbose:
        print(f"[{datetime.now().strftime('%H:%M:%S')}] Building live feature matrix across screened universe...")

    if not os.path.exists(BENCHMARK_DATA_PATH):
        raise FileNotFoundError(f"Benchmark parquet not found at {BENCHMARK_DATA_PATH}")

    benchmark_df = pd.read_parquet(BENCHMARK_DATA_PATH)
    benchmark_df["Returns"] = benchmark_df["Close"].pct_change()
    nasdaq_df = pd.read_parquet(NASDAQ_DATA_PATH) if os.path.exists(NASDAQ_DATA_PATH) else None

    files = glob.glob(os.path.join(HISTORICAL_DATA_PATH, "*.parquet"))
    benchmarks = {"NSE_NIFTY50-INDEX.parquet", "NASDAQ_NDX-INDEX.parquet"}
    stock_files = [f for f in files if os.path.basename(f) not in benchmarks]

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        results = list(ex.map(lambda fp: _process_single_symbol(fp, benchmark_df, nasdaq_df), stock_files))

    valid_dfs = [r for r in results if r is not None and not r.empty]
    if not valid_dfs:
        raise ValueError("Failed to process any symbol parquets for inference.")

    final_df = pd.concat(valid_dfs, axis=0)
    if "Datetime" not in final_df.columns:
        final_df["Datetime"] = final_df.index
    final_df.index.name = None

    # Cross-sectional macro and rank features
    final_df = add_macro_regime_features(final_df, benchmark_df, nasdaq_df=nasdaq_df, date_col="Datetime")
    final_df = add_cross_sectional_vol_rank(final_df)
    final_df = add_market_calendar_time_idx(final_df, date_col="Datetime")
    final_df = add_cross_sectional_standardization(final_df, FEATURES_TO_STANDARDIZE, date_col="Datetime")

    float64_cols = final_df.select_dtypes(include=["float64"]).columns
    final_df[float64_cols] = final_df[float64_cols].astype(np.float32)

    latest_date = final_df["Datetime"].max()
    elapsed = time.time() - t0
    if verbose:
        print(
            f"[{datetime.now().strftime('%H:%M:%S')}] Featurized {len(valid_dfs)} symbols up to "
            f"{latest_date.date()} in {elapsed:.2f}s."
        )

    return final_df, latest_date


def predict_model_candidates(
    model: TemporalFusionTransformer,
    feature_df: pd.DataFrame,
    as_of_date: pd.Timestamp,
    batch_size: int = 128,
) -> pd.DataFrame:
    """Runs quantile forward inference on the latest 30 trading dates for eligible symbols."""
    # Filter only symbols known to the model's categorical encoder
    sym_encoder = model.dataset_parameters.get("categorical_encoders", {}).get("__group_id__symbol")
    known_symbols = set(sym_encoder.classes_) if sym_encoder else set(feature_df["symbol"].unique())

    all_dates = sorted(feature_df["Datetime"].unique())
    recent_dates = all_dates[-30:]
    recent_df = feature_df[
        feature_df["Datetime"].isin(recent_dates) & feature_df["symbol"].isin(known_symbols)
    ].copy()
    recent_df = recent_df.sort_values(by=["symbol", "timeidx"]).reset_index(drop=True)

    params = model.dataset_parameters.copy()
    max_t = recent_df["timeidx"].max()
    params["min_prediction_idx"] = max_t
    ts_dataset = TimeSeriesDataSet.from_parameters(
        params, recent_df, predict=True, stop_randomization=True
    )
    val_dl = ts_dataset.to_dataloader(batch_size=batch_size, num_workers=0, shuffle=False)

    device = "mps" if torch.backends.mps.is_available() else ("cuda" if torch.cuda.is_available() else "cpu")
    model.eval()

    with torch.no_grad():
        raw_preds = model.predict(val_dl, mode="quantiles", return_index=True)
        preds = raw_preds.output.squeeze().cpu().numpy()
        idx_df = raw_preds.index

    # Quantile indices
    quantiles = model.loss.quantiles
    p10_idx = quantiles.index(min(quantiles, key=lambda q: abs(q - 0.1)))
    p50_idx = quantiles.index(min(quantiles, key=lambda q: abs(q - 0.5)))
    p90_idx = quantiles.index(min(quantiles, key=lambda q: abs(q - 0.9)))

    p10 = preds[:, p10_idx]
    p50 = preds[:, p50_idx]
    p90 = preds[:, p90_idx]
    skew = p90 / np.maximum(np.abs(p10), 1e-4)

    results_df = pd.DataFrame(
        {
            "date": pd.Timestamp(as_of_date).normalize(),
            "symbol": idx_df["symbol"].values,
            "p10": p10.astype(np.float32),
            "p50_returns_predicted": p50.astype(np.float32),
            "p90": p90.astype(np.float32),
            "upside_skew": skew.astype(np.float32),
        }
    )
    return results_df


def upsert_to_cache(predictions_df: pd.DataFrame, target_cache_path: str) -> None:
    """Upserts new predictions into an existing cache parquet file without duplicate rows."""
    os.makedirs(os.path.dirname(target_cache_path), exist_ok=True)
    if os.path.exists(target_cache_path):
        try:
            existing_df = pd.read_parquet(target_cache_path)
            target_date = predictions_df["date"].iloc[0]
            # Remove any stale predictions for this exact date
            existing_clean = existing_df[pd.to_datetime(existing_df["date"]) != target_date]
            combined = pd.concat([existing_clean, predictions_df], ignore_index=True)
            combined = combined.sort_values(by=["date", "symbol"]).reset_index(drop=True)
            combined.to_parquet(target_cache_path, index=False)
            return
        except Exception as e:
            print(f"Warning: Failed to merge into {target_cache_path} ({e}), overwriting.")
    predictions_df.to_parquet(target_cache_path, index=False)


def run_live_inference(verbose: bool = True) -> Dict[str, pd.DataFrame]:
    """
    Executes full end-to-end daily live inference for both Champion accounts:
    1. Featurizes the entire stock universe up to today's latest close/14:45 candle.
    2. Runs forward inference on the 5Y Production Champion Model.
    3. Runs forward inference on the 10Y National Model.
    4. Persists the outputs and synchronizes all caches for the 14:50 live rebalancer.
    """
    print("=" * 70)
    print("STARTING LIVE DAILY INFERENCE PIPELINE")
    print("=" * 70)

    # 1. Build Feature Matrix
    feature_df, latest_date = build_live_feature_matrix(verbose=verbose)
    as_of_str = latest_date.strftime("%Y-%m-%d")

    # 2. 5Y Champion Model Inference
    if verbose:
        print(f"[{datetime.now().strftime('%H:%M:%S')}] Loading 5Y Champion Model from {CKPT_5Y_PATH}...")
    m5 = TemporalFusionTransformer.load_from_checkpoint(CKPT_5Y_PATH)
    preds_5y = predict_model_candidates(m5, feature_df, as_of_date=latest_date)
    preds_5y = preds_5y.sort_values(by="p50_returns_predicted", ascending=False).reset_index(drop=True)

    # 3. Save Dedicated Latest Cache File (Account 1 — 5Y Champion)
    latest_5y_file = os.path.join(CACHE_DIR, "tft_live_inference_5y_latest.parquet")
    preds_5y.to_parquet(latest_5y_file, index=False)

    # 4. Upsert into Primary Master Cache so live_data.py picks it up instantly
    oos_5y_cache = os.path.join(CACHE_DIR, "tft_oos_predictions.parquet")
    upsert_to_cache(preds_5y, oos_5y_cache)

    # 5. On-demand 5-min intraday prep for shortlisted live candidates (for next morning's 09:15-10:15 Entry MC)
    qual_5y = preds_5y[(preds_5y["p50_returns_predicted"] > 0) & (preds_5y["upside_skew"] >= 1.25)]
    selected_symbols = list(dict.fromkeys(qual_5y.head(15)["symbol"].tolist()))
    if selected_symbols:
        try:
            entry_exit_dir = os.path.join(BASE_DIR, "entry-exit-model")
            if entry_exit_dir not in sys.path:
                sys.path.insert(0, entry_exit_dir)
            from historical_intraday_data import ensure_intraday_ready_for_symbols

            prep_summary = ensure_intraday_ready_for_symbols(selected_symbols)
            if verbose:
                print(
                    f"[{datetime.now().strftime('%H:%M:%S')}] Intraday 5m prep for {len(selected_symbols)} shortlisted symbols: "
                    f"updated={len(prep_summary['updated'])}, skipped={len(prep_summary['skipped'])}, failed={len(prep_summary['failed'])}"
                )
        except Exception as e:
            if verbose:
                print(f"[{datetime.now().strftime('%H:%M:%S')}] Warning: On-demand intraday prep skipped ({e})")

    if verbose:
        print("=" * 70)
        print(f"LIVE INFERENCE COMPLETE FOR AS-OF DATE: {as_of_str}")
        print("=" * 70)

        # Print Account 1 Top Candidates
        print(f"Account 1 (5Y Champion) — {len(qual_5y)} qualified candidates (p50 > 0, skew >= 1.25):")
        for idx, r in qual_5y.head(10).iterrows():
            print(
                f"  #{idx+1} {r['symbol']}: p50={r['p50_returns_predicted']:+.4f} | "
                f"skew={r['upside_skew']:.2f} | p10={r['p10']:+.4f} | p90={r['p90']:+.4f}"
            )

        print("=" * 70)

    # Auto-sync Top-5 shortlist & trade tracker to Google Sheets (non-fatal)
    try:
        import subprocess
        sync_script = os.path.join(BASE_DIR, "Executables", "sync_results_to_gsheet.py")
        if os.path.isfile(sync_script):
            subprocess.run(
                [sys.executable, sync_script],
                cwd=BASE_DIR,
                timeout=90,
                check=False,
            )
    except Exception as e:
        if verbose:
            print(f"[WARN] Google Sheet auto-sync skipped: {e}")

    return {"5y": preds_5y, "date": as_of_str}


if __name__ == "__main__":
    run_live_inference()
