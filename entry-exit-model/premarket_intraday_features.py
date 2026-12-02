import os
from datetime import time
from pathlib import Path

import numpy as np
import pandas as pd

from Data.historical_data.historical_data_scraper import HISTORICAL_INTRADAY_DATA_PATH


def load_data(symbol: str) -> pd.DataFrame | None:
    try:
        file_path = Path(HISTORICAL_INTRADAY_DATA_PATH) / f"{symbol}.parquet"
        if not file_path.is_file():
            raise FileNotFoundError
        else:
            df = pd.read_parquet(file_path)
            df.index = (
                df.index.tz_localize("UTC").tz_convert("Asia/Kolkata").tz_localize(None)
            )
            return df
    except FileNotFoundError:
        print("File not found")
        return None


def _slice_to_time_limit(df: pd.DataFrame) -> pd.DataFrame:
    final_df = df.copy()
    final_df["time"] = final_df.index.time
    market_hours = final_df["time"].between(time(9, 15), time(11, 30))
    final_df = final_df[market_hours]
    return final_df


def _log_returns(df: pd.DataFrame) -> pd.DataFrame:

    final_df = df.copy()
    prev_close = final_df.groupby(final_df.index.date)["Close"].shift(1)

    final_df["log_returns"] = np.where(
        prev_close.isna(),
        np.log(final_df["Close"] / final_df["Open"]),
        np.log(final_df["Close"] / prev_close),
    )

    # print(len(df))
    # print(df.loc[df["log_returns"] == 0, "log_returns"].count())

    return final_df


def _volatility(df: pd.DataFrame, window: int = 12) -> pd.DataFrame:
    """
    Computes intraday 5-min realized volatility (for Monte Carlo path simulation):
    - parkinson_vol: Single-bar High/Low range volatility (valid immediately at 9:15 AM).
    - vol_5m: Rolling intraday std of log_returns (grouped by day to prevent overnight bleed),
      falling back to parkinson_vol on the opening bar(s) where rolling std is NaN.
    """
    final_df = df.copy()
    if "log_returns" not in final_df.columns:
        final_df = _log_returns(final_df)
    # 1. Single-bar Parkinson volatility: sqrt(1 / (4 * ln(2)) * (ln(High / Low))^2)
    hl_ratio = np.where(final_df["Low"] > 0, final_df["High"] / final_df["Low"], 1.0)
    final_df["parkinson_vol"] = np.sqrt((np.log(hl_ratio) ** 2) / (4.0 * np.log(2.0)))
    # 2. Rolling intraday close-to-close log-return volatility (per-day, no cross-day bleed)
    rolling_std = final_df.groupby(final_df.index.date)["log_returns"].transform(
        lambda s: s.rolling(window=window, min_periods=2).std()
    )
    # Fallback to Parkinson vol on the first bar of each day (where rolling std is NaN)
    final_df["vol_5m"] = rolling_std.fillna(final_df["parkinson_vol"])
    return final_df


def _slot_volume(df: pd.DataFrame, lookback_days: int = 20) -> pd.DataFrame:
    """
    Computes time-of-day relative volume (Slot RVOL) with zero lookahead bias:
    - slot_vol_mean: Rolling mean Volume for the exact same 5-min slot (e.g. 09:20)
      over the prior `lookback_days` trading days (shifted by 1 day).
    - slot_rvol: Current bar Volume / slot_vol_mean (>1.5x signals institutional surge).
    """
    final_df = df.copy()
    if "time" not in final_df.columns:
        final_df["time"] = final_df.index.time
    final_df["slot_vol_mean"] = final_df.groupby("time")["Volume"].transform(
        lambda s: s.shift(1).rolling(window=lookback_days, min_periods=1).mean()
    )
    final_df["slot_rvol"] = np.where(
        final_df["slot_vol_mean"] > 0,
        final_df["Volume"] / final_df["slot_vol_mean"],
        1.0,
    )
    return final_df


if __name__ == "__main__":
    df = load_data("NSE_PCJEWELLER-EQ")
    if df is not None:
        final_df = _slice_to_time_limit(df=df)
        final_df = _log_returns(final_df)
        final_df = _volatility(final_df)
        final_df = _slot_volume(final_df)
        print(
            final_df[
                [
                    "Close",
                    "Volume",
                    "log_returns",
                    "vol_5m",
                    "slot_vol_mean",
                    "slot_rvol",
                ]
            ].tail(10)
        )
