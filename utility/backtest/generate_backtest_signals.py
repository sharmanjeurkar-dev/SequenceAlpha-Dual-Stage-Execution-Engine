"""
Extracts and consolidates out-of-sample prediction signals from the 16 saved
walk-forward TFT models for use in Backtrader event-driven simulation.
"""

import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

import numpy as np
import pandas as pd
import torch
from pytorch_forecasting import TemporalFusionTransformer, TimeSeriesDataSet
from pytorch_forecasting.data import TorchNormalizer

from Data.feature_engineering import (
    build_training_set,
    walk_forward_out_of_sample_dataframe_slices,
)
from Executables.model_execute import (
    GROUP,
    MAX_ENCODER_LENGTH,
    MAX_PRED_LENGTH,
    TARGET,
    TIMEIDX,
    features,
)

OUTPUT_CACHE_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "Data", "cache", "tft_oos_predictions.parquet")
)


def build_dataset(train_df, test_df):
    train_clean = train_df.reset_index(drop=True) if not train_df.index.is_unique else train_df
    test_clean = test_df.reset_index(drop=True) if not test_df.index.is_unique else test_df
    training = TimeSeriesDataSet(
        train_clean,
        time_idx=TIMEIDX,
        target=TARGET,
        group_ids=[GROUP],
        max_encoder_length=MAX_ENCODER_LENGTH,
        max_prediction_length=MAX_PRED_LENGTH,
        time_varying_known_reals=[],
        time_varying_unknown_reals=features,
        target_normalizer=TorchNormalizer(method="identity"),
        allow_missing_timesteps=True,
        add_relative_time_idx=True,
        add_target_scales=False,
    )
    validation = training.from_dataset(training, test_df, stop_randomization=True)
    train_dl = training.to_dataloader(train=True, batch_size=256, num_workers=0, shuffle=True)
    val_dl = validation.to_dataloader(train=False, batch_size=256, num_workers=0, shuffle=False)
    return training, validation, train_dl, val_dl


def generate_oos_predictions(
    checkpoint_dir=None,
    output_cache_path=None,
    jump=3,
    max_days=10,
    min_train_months=15,
    lookback_years=None,
):
    if checkpoint_dir is None:
        checkpoint_dir = os.getenv("MODEL_CHECKPOINT_DIR", "models/saved")
    if output_cache_path is None:
        output_cache_path = os.getenv("OOS_PREDICTIONS_CACHE", OUTPUT_CACHE_PATH)

    today = datetime.now()
    print(f"Using Model Checkpoints from: {checkpoint_dir}")
    print(f"Output Predictions Path:      {output_cache_path}")
    print("Step 1: Building multi-year dataset with H=5 forward target...")
    df, _ = build_training_set(
        snapshot_date=today.strftime("%Y-%m-%d"),
        target_type="cross_sectional_rank",
        forward_horizon=5,
        standardize_features=True,
    )

    if lookback_years is not None:
        start_date = today - pd.DateOffset(years=lookback_years)
        df = df[df["Datetime"] >= start_date].copy()
        print(f"Filtered dataset to {lookback_years}-year training cycle ({start_date.date()} to {today.date()}): {len(df):,} rows")

    float64_cols = df.select_dtypes(include=["float64"]).columns
    df[float64_cols] = df[float64_cols].astype(np.float32)
    df[features] = df[features].astype(np.float32)
    df.dropna(inplace=True)
    df = df.sort_values(by=["symbol", "Datetime"])
    print(f"Clean rows: {len(df):,}, Symbols: {df['symbol'].nunique()}, Dates: {df['Datetime'].nunique()}")

    print("Step 2: Slicing walk-forward out-of-sample folds...")
    df_acc_folds = walk_forward_out_of_sample_dataframe_slices(
        df=df,
        jump=jump,
        max_days=max_days,
        min_train_months=min_train_months,
    )
    print(f"Generated {len(df_acc_folds)} walk-forward folds.")

    all_fold_predictions = []

    for fold_id, (train_df, test_df) in enumerate(df_acc_folds):
        ckpt_path = os.path.join(checkpoint_dir, f"model_fold_{fold_id}")
        if not os.path.exists(ckpt_path):
            print(f"Checkpoint for fold {fold_id} not found at {ckpt_path}. Skipping.")
            continue

        print(f"\n--- Processing Fold {fold_id} ---")
        eval_start_date = getattr(test_df, "attrs", {}).get("eval_start_date", None)
        train_df = train_df.sort_values(by=["symbol", "timeidx"]).reset_index(drop=True)
        test_df = test_df.sort_values(by=["symbol", "timeidx"]).reset_index(drop=True)

        training, validation, train_dl, val_dl = build_dataset(
            train_df=train_df, test_df=test_df
        )

        model = TemporalFusionTransformer.load_from_checkpoint(ckpt_path)
        model.eval()

        # Generate predictions on GPU (Apple Silicon MPS / CUDA) if available
        accel = "mps" if torch.backends.mps.is_available() else ("cuda" if torch.cuda.is_available() else "cpu")
        raw_preds = model.predict(val_dl, mode="quantiles", return_index=True, trainer_kwargs=dict(accelerator=accel))
        preds = raw_preds.output.squeeze().cpu().numpy()
        index_df = raw_preds.index

        merged = index_df.copy()
        merged["p10"] = preds[:, 0]
        merged["p50_returns_predicted"] = preds[:, 1]
        merged["p90"] = preds[:, 2]

        test_df_reset = (
            test_df.reset_index(drop=True)
            if "Datetime" in test_df.columns
            else test_df.reset_index()
        )
        datelookup = test_df_reset.set_index(["symbol", "timeidx"])["Datetime"]
        merged = merged.join(datelookup, on=["symbol", "timeidx"])
        merged = merged.rename(columns={"Datetime": "date"})

        actual_lookup = test_df_reset.set_index([GROUP, TIMEIDX])[TARGET]
        lookup_keys = pd.Series(
            list(zip(merged[GROUP], merged[TIMEIDX] + MAX_PRED_LENGTH)),
            index=merged.index,
        )
        merged["actual_returns"] = lookup_keys.map(actual_lookup)
        merged["fold_id"] = fold_id

        # Strictly filter to out-of-sample evaluation period
        if eval_start_date is not None and "date" in merged.columns:
            merged = merged[merged["date"] >= eval_start_date]

        merged = merged.dropna(subset=["date", "p50_returns_predicted"])
        print(f"Fold {fold_id}: {len(merged):,} out-of-sample predictions extracted across {merged['date'].nunique()} dates.")
        all_fold_predictions.append(merged)

    if not all_fold_predictions:
        raise RuntimeError("No predictions were extracted from any fold!")

    full_oos_df = pd.concat(all_fold_predictions, ignore_index=True)
    # Deduplicate in case of date overlap, keeping latest fold
    full_oos_df = full_oos_df.sort_values(by=["date", "symbol", "fold_id"])
    full_oos_df = full_oos_df.drop_duplicates(subset=["date", "symbol"], keep="last")

    os.makedirs(os.path.dirname(output_cache_path), exist_ok=True)
    full_oos_df.to_parquet(output_cache_path, index=False)
    print(f"\n✓ Successfully saved {len(full_oos_df):,} out-of-sample predictions to {output_cache_path}")
    print(f"Date range: {full_oos_df['date'].min()} to {full_oos_df['date'].max()}")
    print(f"Unique symbols covered: {full_oos_df['symbol'].nunique()}")
    return full_oos_df


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Generate TFT Out-of-Sample Predictions Cache")
    parser.add_argument(
        "--checkpoint-dir",
        type=str,
        default=os.getenv("MODEL_CHECKPOINT_DIR", "models/saved"),
        help="Directory containing model checkpoints (default: models/saved or $MODEL_CHECKPOINT_DIR)",
    )
    parser.add_argument(
        "--output-path",
        type=str,
        default=os.getenv("OOS_PREDICTIONS_CACHE", OUTPUT_CACHE_PATH),
        help="Path to save out-of-sample predictions parquet cache",
    )
    parser.add_argument("--jump", type=int, default=3, help="Jump between walk-forward folds (default: 3)")
    parser.add_argument("--max-days", type=int, default=10, help="Max test days per fold (default: 10)")
    parser.add_argument(
        "--min-train-months",
        type=int,
        default=15,
        help="Minimum initial training window in months (default: 15, produces 15 folds)",
    )
    parser.add_argument(
        "--lookback-years",
        type=int,
        default=5,
        help="Historical lookback window in years (default: 5)",
    )
    args = parser.parse_args()

    generate_oos_predictions(
        checkpoint_dir=args.checkpoint_dir,
        output_cache_path=args.output_path,
        jump=args.jump,
        max_days=args.max_days,
        min_train_months=args.min_train_months,
        lookback_years=args.lookback_years,
    )
