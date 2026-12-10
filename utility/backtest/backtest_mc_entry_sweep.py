"""
Standalone Backtest & Hyperparameter Sweep for SequenceAlpha Stage-1 Entry Model
(Monte Carlo + Minimax Intraday Entry Timing).

Strictly read-only with respect to existing codebase files:
- Imports `simulate_trade_entry` and `day_slice_index_df` from `entry-exit-model/monte_carlo.py`
- Imports `build_live_intraday_features` from `entry-exit-model/live_market_intraday_features.py`
- Imports `load_data` from `entry-exit-model/premarket_intraday_features.py`
- Uses real daily TFT OOS `p50_returns_predicted` from the cached prediction parquets
- Compares Baseline (9:15 AM Open entry + 5 bps slippage) vs MC+Minimax Entry across
  Account 1 (5Y Champion) and Account 2 (10Y National) over all trades in the 1-year
  5-minute intraday window.
"""

import os
import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import time
import numpy as np
import pandas as pd

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
ENTRY_EXIT_DIR = os.path.join(BASE_DIR, "entry-exit-model")
for _p in (BASE_DIR, ENTRY_EXIT_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from Data.historical_data.historical_data_scraper import (
    HISTORICAL_INTRADAY_DATA_PATH,
    _safe_filename,
)
from premarket_intraday_features import load_data
from live_market_intraday_features import build_live_intraday_features
from monte_carlo import day_slice_index_df, simulate_trade_entry

CACHE_5Y = os.path.join(BASE_DIR, "Data", "cache", "tft_oos_predictions_production_champion.parquet")
CACHE_10Y = os.path.join(BASE_DIR, "Data", "cache", "tft_oos_predictions_10y_common_period.parquet")

SLIPPAGE = 0.0005  # Matches monte_carlo.py slippage = 0.0005 (5 bps)


def load_p50_lookup(cache_path: str) -> dict[tuple[str, str], float]:
    """Maps (symbol, 'YYYY-MM-DD') -> p50_returns_predicted from TFT OOS cache."""
    df = pd.read_parquet(cache_path, columns=["symbol", "date", "p50_returns_predicted"])
    df["date_str"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
    return dict(zip(zip(df["symbol"], df["date_str"]), df["p50_returns_predicted"]))


def prepare_symbol_day_cache(
    trades_df: pd.DataFrame,
    p50_lookup: dict[tuple[str, str], float],
    live_weight: float,
) -> dict[tuple[str, str], pd.DataFrame]:
    """
    Pre-builds intraday feature DataFrames for every matched (symbol, entry_date) pair
    using the real morning TFT p50 for that date.
    """
    saved_files = set(os.listdir(HISTORICAL_INTRADAY_DATA_PATH))
    pairs = (
        trades_df[["symbol", "entry_date"]]
        .drop_duplicates()
        .values.tolist()
    )

    by_sym: dict[str, list[str]] = {}
    for sym, d_str in pairs:
        if _safe_filename(sym) in saved_files:
            by_sym.setdefault(sym, []).append(d_str)

    day_cache: dict[tuple[str, str], pd.DataFrame] = {}
    for sym, dates in by_sym.items():
        safe_sym = sym.replace(":", "_")
        raw_df = load_data(safe_sym)
        if raw_df is None or raw_df.empty:
            continue

        # Map each intraday bar's date to that morning's TFT p50 (fallback 0.03 if missing)
        bar_dates = pd.Series(raw_df.index.strftime("%Y-%m-%d"), index=raw_df.index)
        p50_series = bar_dates.map(lambda d: p50_lookup.get((sym, d), 0.03)).astype(float)

        # Build features with per-day p50
        # Note: build_live_intraday_features slices to 09:15-11:30 first, so align p50 after slice
        feat_df = build_live_intraday_features(
            raw_df,
            tft_p50=0.0,
            live_weight=live_weight,
        )
        # Re-apply exact per-day tft_p50 onto the sliced feat_df
        sliced_p50 = pd.Series(feat_df.index.strftime("%Y-%m-%d"), index=feat_df.index).map(
            lambda d: p50_lookup.get((sym, d), 0.03)
        ).astype(float)
        feat_df = build_live_intraday_features(
            raw_df.loc[feat_df.index],
            tft_p50=sliced_p50,
            live_weight=live_weight,
        )

        for d_str in dates:
            day_df = day_slice_index_df(feat_df, d_str)
            if day_df is not None and len(day_df) >= 2:
                day_cache[(sym, d_str)] = day_df

    return day_cache


def _eval_single_config(args):
    """Worker function to evaluate one (ALPHA, W, end_time_str, live_weight) config."""
    alpha, w, end_h, end_m, live_weight, n_paths, day_cache, trades_records, seed = args
    np.random.seed(seed)
    cutoff = time(end_h, end_m)

    # 1. Run simulate_trade_entry once per unique (symbol, entry_date)
    entry_results: dict[tuple[str, str], tuple[str, float, float, float]] = {}
    for key, day_df in day_cache.items():
        sub_df = day_df[day_df["time"] <= cutoff]
        if len(sub_df) < 2:
            sub_df = day_df
        day_open = float(sub_df["Open"].iloc[0])
        sig, p_fill, is_bps = simulate_trade_entry(
            sub_df, N=n_paths, ALPHA=alpha, W=w
        )
        entry_results[key] = (sig, float(p_fill), float(is_bps), day_open)

    # 2. Apply fills to all matched trades and compare vs 9:15 Open Baseline
    is_bps_list = []
    base_pnls = []
    mc_pnls = []
    orig_pnls = []
    beat_open_count = 0
    sig_counts = {"streak": 0, "momentum": 0, "deadline": 0}

    for tr in trades_records:
        key = (tr["symbol"], tr["entry_date"])
        if key not in entry_results:
            continue

        sig, p_fill, is_bps, day_open = entry_results[key]
        is_bps_list.append(is_bps)

        if "streak" in sig:
            sig_counts["streak"] += 1
        elif "momentum" in sig:
            sig_counts["momentum"] += 1
        else:
            sig_counts["deadline"] += 1

        open_fill = day_open * (1.0 + SLIPPAGE)
        if p_fill < open_fill:
            beat_open_count += 1

        cost_basis = float(tr["cost_basis"])
        exit_price = float(tr["exit_price"])
        commission = float(tr["total_commission"])

        # Same capital deployed at 9:15 Open (+5 bps slippage) vs MC Fill (+5 bps slippage)
        base_shares = cost_basis / open_fill
        base_net_pnl = base_shares * (exit_price - open_fill) - commission

        mc_shares = cost_basis / p_fill
        mc_net_pnl = mc_shares * (exit_price - p_fill) - commission

        base_pnls.append(base_net_pnl)
        mc_pnls.append(mc_net_pnl)
        orig_pnls.append(float(tr["net_pnl"]))

    n_trades = len(mc_pnls)
    base_arr = np.array(base_pnls)
    mc_arr = np.array(mc_pnls)
    is_arr = np.array(is_bps_list)

    def _pf(arr):
        gw = arr[arr > 0].sum()
        gl = abs(arr[arr < 0].sum())
        return round(float(gw / gl), 3) if gl > 0 else np.nan

    return {
        "ALPHA": alpha,
        "W": w,
        "Cutoff": f"{end_h:02d}:{end_m:02d}",
        "LiveWt": live_weight,
        "Trades": n_trades,
        "Avg_IS_bps": round(float(is_arr.mean()), 2),
        "Med_IS_bps": round(float(np.median(is_arr)), 2),
        "Beat_Open_%": round(100.0 * beat_open_count / max(n_trades, 1), 1),
        "Base_915_PnL": round(float(base_arr.sum()), 2),
        "MC_Entry_PnL": round(float(mc_arr.sum()), 2),
        "PnL_Delta_INR": round(float(mc_arr.sum() - base_arr.sum()), 2),
        "Base_WR_%": round(float((base_arr > 0).mean() * 100.0), 2),
        "MC_WR_%": round(float((mc_arr > 0).mean() * 100.0), 2),
        "Base_PF": _pf(base_arr),
        "MC_PF": _pf(mc_arr),
        "Streak_%": round(100.0 * sig_counts["streak"] / max(n_trades, 1), 1),
        "Mom_%": round(100.0 * sig_counts["momentum"] / max(n_trades, 1), 1),
        "Dead_%": round(100.0 * sig_counts["deadline"] / max(n_trades, 1), 1),
    }


def run_account_sweep(
    account_name: str,
    trades_csv: str,
    cache_path: str,
    n_paths: int = 800,
) -> pd.DataFrame:
    print(f"\n{'='*90}")
    print(f"RUNNING MC + MINIMAX ENTRY SWEEP: {account_name}")
    print(f"{'='*90}")

    trades_df = pd.read_csv(trades_csv)
    trades_df = trades_df[pd.to_datetime(trades_df["entry_date"]) >= "2025-12-08"].copy()
    p50_lookup = load_p50_lookup(cache_path)

    # Hyperparameter grid (focused, high-signal grid)
    live_weights = [0.15, 0.35, 0.60]
    alphas = [0.05, 0.10, 0.25]
    weights = [0.0, 0.25, 0.50, 0.75, 1.0]
    cutoffs = [(10, 15), (10, 45), (11, 30)]

    trades_records = trades_df.to_dict("records")
    all_results = []

    for lw in live_weights:
        day_cache = prepare_symbol_day_cache(trades_df, p50_lookup, live_weight=lw)
        print(f"  [LiveWt={lw}] Matched symbol-days: {len(day_cache)} | Launching {len(alphas)*len(weights)*len(cutoffs)} configs...")

        tasks = []
        for alpha in alphas:
            for w in weights:
                for (eh, em) in cutoffs:
                    tasks.append((alpha, w, eh, em, lw, n_paths, day_cache, trades_records, 42))

        with ProcessPoolExecutor(max_workers=min(8, os.cpu_count() or 4)) as ex:
            for res in ex.map(_eval_single_config, tasks):
                all_results.append(res)

    res_df = pd.DataFrame(all_results).sort_values("PnL_Delta_INR", ascending=False).reset_index(drop=True)
    return res_df


if __name__ == "__main__":
    acc1_df = run_account_sweep(
        "ACCOUNT 1 (5Y CHAMPION)",
        os.path.join(BASE_DIR, "trades_acc1_baseline.csv"),
        CACHE_5Y,
        n_paths=600,
    )
    acc1_df.to_csv(os.path.join(BASE_DIR, "mc_entry_sweep_account_1.csv"), index=False)

    acc2_df = run_account_sweep(
        "ACCOUNT 2 (10Y NATIONAL)",
        os.path.join(BASE_DIR, "trades_acc2_baseline.csv"),
        CACHE_10Y,
        n_paths=600,
    )
    acc2_df.to_csv(os.path.join(BASE_DIR, "mc_entry_sweep_account_2.csv"), index=False)

    cols = [
        "ALPHA", "W", "Cutoff", "LiveWt", "Trades",
        "Avg_IS_bps", "Beat_Open_%", "Base_915_PnL", "MC_Entry_PnL",
        "PnL_Delta_INR", "Base_PF", "MC_PF", "Streak_%", "Mom_%", "Dead_%"
    ]

    print("\n" + "=" * 110)
    print("TOP 10 CONFIGS — ACCOUNT 1 (5Y CHAMPION) vs 9:15 AM OPEN BASELINE")
    print("=" * 110)
    print(acc1_df[cols].head(10).to_string(index=False))

    print("\n" + "=" * 110)
    print("DEFAULT CONFIG (ALPHA=0.10, W=0.50, LiveWt=0.35) — ACCOUNT 1")
    print("=" * 110)
    d1 = acc1_df[(acc1_df["ALPHA"] == 0.10) & (acc1_df["W"] == 0.50) & (acc1_df["LiveWt"] == 0.35)]
    print(d1[cols].to_string(index=False))

    print("\n" + "=" * 110)
    print("TOP 10 CONFIGS — ACCOUNT 2 (10Y NATIONAL) vs 9:15 AM OPEN BASELINE")
    print("=" * 110)
    print(acc2_df[cols].head(10).to_string(index=False))

    print("\n" + "=" * 110)
    print("DEFAULT CONFIG (ALPHA=0.10, W=0.50, LiveWt=0.35) — ACCOUNT 2")
    print("=" * 110)
    d2 = acc2_df[(acc2_df["ALPHA"] == 0.10) & (acc2_df["W"] == 0.50) & (acc2_df["LiveWt"] == 0.35)]
    print(d2[cols].to_string(index=False))
