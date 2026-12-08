"""
Live Market Intraday Features for SequenceAlpha Stage-1 Execution Engine.
Computes intraday features on 5-minute OHLCV bars (usable in both live trading
and historical backtesting) with strict per-day resets and zero lookahead bias:
  1. Intraday VWAP & VWAP Deviation
  2. Volume Surge Ratio (bar-level Slot RVOL + cumulative morning volume surge)
  3. Blended 5-Minute Drift (fusing static daily TFT p50 with live 5-min momentum)
"""

import os
import sys

import numpy as np
import pandas as pd
from numpy.typing import NDArray

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_ROOT_DIR = os.path.abspath(os.path.join(_THIS_DIR, ".."))
for _p in (_THIS_DIR, _ROOT_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from premarket_intraday_features import (
    _log_returns,
    _slice_to_time_limit,
    _slot_volume,
    _volatility,
    load_data,
)

# NSE cash market: 09:15 to 15:30 = 375 minutes = 75 five-minute bars per day
BARS_PER_DAY = 75
TFT_HORIZON_DAYS = 5


def compute_intraday_vwap(df: pd.DataFrame) -> pd.DataFrame:
    """
    Computes cumulative intraday VWAP (resetting every trading day at 09:15)
    and relative distance from VWAP (vwap_dev).
    """
    out = df.copy()
    typical_price = (out["High"] + out["Low"] + out["Close"]) / 3.0
    tp_vol = typical_price * out["Volume"]

    dates = out.index.date
    cum_tp_vol = tp_vol.groupby(dates).cumsum()
    cum_vol = out["Volume"].groupby(dates).cumsum()

    out["vwap"] = np.where(cum_vol > 0, cum_tp_vol / cum_vol, out["Close"])
    out["vwap_dev"] = np.where(
        out["vwap"] > 0, (out["Close"] - out["vwap"]) / out["vwap"], 0.0
    )
    return out


def compute_vol_surge_ratio(df: pd.DataFrame, lookback_days: int = 20) -> pd.DataFrame:
    """
    Computes two time-of-day normalized volume surge metrics (zero lookahead):
      - vol_surge_ratio: Current 5-min bar Volume / 20-day mean Volume for that exact 5-min slot.
      - cum_vol_surge_ratio: Cumulative intraday Volume up to this bar / 20-day mean cumulative
        Volume up to this exact same time slot.
    """
    out = df.copy()
    if "slot_rvol" not in out.columns:
        out = _slot_volume(out, lookback_days=lookback_days)

    out["vol_surge_ratio"] = out["slot_rvol"]

    if "time" not in out.columns:
        out["time"] = out.index.time

    out["cum_vol"] = out.groupby(out.index.date)["Volume"].cumsum()
    cum_slot_mean = out.groupby("time")["cum_vol"].transform(
        lambda s: s.shift(1).rolling(window=lookback_days, min_periods=1).mean()
    )
    out["cum_vol_surge_ratio"] = np.where(
        cum_slot_mean > 0,
        out["cum_vol"] / cum_slot_mean,
        1.0,
    )
    return out


def compute_blended_5m_drift(
    df: pd.DataFrame,
    tft_p50: float | pd.Series = 0.0,
    live_weight: float = 0.35,
    ewm_span: int = 4,
    horizon_days: int = TFT_HORIZON_DAYS,
) -> pd.DataFrame:
    """
    Computes the blended 5-minute expected drift (mu_5m) for Monte Carlo simulation:
      - tft_drift_5m: Static daily TFT 5-day median return (p50) converted to per-5-min log drift:
            ln(1 + p50) / (horizon_days * 75)
      - live_momentum_5m: Short-horizon EWMA of today's 5-min log returns (resets daily).
      - blended_drift_5m: (1 - w) * tft_drift_5m + w * live_momentum_5m,
        where w ramps smoothly from 0 at bar 1 (09:15) up to `live_weight` as morning bars accumulate.
    """
    out = df.copy()
    if "log_returns" not in out.columns:
        out = _log_returns(out)

    # 1. Static daily TFT p50 scaled to a single 5-minute bar
    if isinstance(tft_p50, pd.Series):
        tft_p50 = tft_p50.reindex(out.index).fillna(0.0)
    p50_arr = np.clip(np.asarray(tft_p50, dtype=float), -0.95, 5.0)
    out["tft_drift_5m"] = np.log1p(p50_arr) / (horizon_days * BARS_PER_DAY)

    # 2. Live intraday momentum (EWMA of today's 5-min log returns, resetting each day)
    out["live_momentum_5m"] = out.groupby(out.index.date)["log_returns"].transform(
        lambda s: s.ewm(span=ewm_span, min_periods=1).mean()
    )

    # 3. Ramp live weight smoothly across the first `ewm_span` bars of the day
    bar_num = out.groupby(out.index.date).cumcount()  # 0 at 09:15, 1 at 09:20, ...
    effective_w = live_weight * np.minimum(bar_num / float(max(ewm_span, 1)), 1.0)

    out["blended_drift_5m"] = (1.0 - effective_w) * out[
        "tft_drift_5m"
    ] + effective_w * out["live_momentum_5m"]
    return out


def build_live_intraday_features(
    df: pd.DataFrame,
    tft_p50: float | pd.Series = 0.0,
    vol_window: int = 12,
    slot_lookback_days: int = 20,
    live_weight: float = 0.35,
    ewm_span: int = 4,
) -> pd.DataFrame:
    """
    End-to-end feature builder for the Stage-1 Monte Carlo + Minimax Entry Engine.
    """
    out = _slice_to_time_limit(df)
    out = _log_returns(out)
    out = _volatility(out, window=vol_window)
    out = compute_intraday_vwap(out)
    out = compute_vol_surge_ratio(out, lookback_days=slot_lookback_days)
    out = compute_blended_5m_drift(
        out,
        tft_p50=tft_p50,
        live_weight=live_weight,
        ewm_span=ewm_span,
    )
    return out


def _prediction_daily_drift(p_50: NDArray[np.float64]):
    p_50_n = np.clip(p_50, -0.95, 5.0)
    return np.log1p(p_50_n) / 5


def _predicted_implied_daily_volatility(
    p_10: NDArray[np.float64],
    p_90: NDArray[np.float64],
):
    return (np.log1p(p_90) - np.log1p(p_10)) / (2 * 1.2816 * np.sqrt(5.0))


if __name__ == "__main__":
    raw_df = load_data("NSE_PCJEWELLER-EQ")
    if raw_df is not None:
        # Example: assuming TFT morning p50 forecast = +4.0% (0.04)
        feat_df = build_live_intraday_features(raw_df, tft_p50=0.04)
        cols = [
            "Close",
            "vwap",
            "vwap_dev",
            "vol_5m",
            "vol_surge_ratio",
            "cum_vol_surge_ratio",
            "blended_drift_5m",
        ]
        print(feat_df[cols].tail(12))
