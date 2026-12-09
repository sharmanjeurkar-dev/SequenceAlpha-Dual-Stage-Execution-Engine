"""
Live Macro Regime Gateway for SequenceAlpha Live Paper Trading.
Evaluates both Domestic (NSE Nifty 50) and Global (NASDAQ 100) market regimes.

Option A Regime Architecture:
1. Nifty 50 Health:
   - Bull/Healthy: Nifty >= 200D SMA AND (Nifty >= 50D SMA OR 20D annualized vol <= 15%)
   - Bear/Caution: Nifty < 200D SMA OR (Nifty < 50D SMA AND 20D annualized vol > 15%)
2. NASDAQ 100 Global Macro Shock:
   - Normal/Risk-On: NDX >= 200D SMA AND (NDX >= 50D SMA OR 20D annualized vol <= 22%)
   - Risk-Off: NDX < 200D SMA OR (NDX < 50D SMA AND 20D annualized vol > 22%)

Combined Regime Logic:
- If EITHER Nifty is in Bear OR NASDAQ is in Global Risk-Off:
    is_bear_regime = True
    Throttles daily new cohort from 3 positions down to 1 position.
    Elevates cash buffer from 5% to 30%.
- If BOTH are Healthy:
    is_bear_regime = False
    Full active deployment (3 positions, 5% cash buffer).
"""

import os
import sys
import time
from datetime import datetime, date
from typing import Dict, Any, Optional
import numpy as np
import pandas as pd
import requests

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from Data.historical_data.paths import HISTORICAL_DATA_PATH

NIFTY_PARQUET = os.path.join(HISTORICAL_DATA_PATH, "NSE_NIFTY50-INDEX.parquet")
NASDAQ_PARQUET = os.path.join(HISTORICAL_DATA_PATH, "NASDAQ_NDX-INDEX.parquet")


def fetch_live_index_quote(ticker: str) -> Optional[float]:
    """
    Fetches real-time price snapshot for index tickers from Yahoo Finance with fast 3-second timeout.
    e.g., '^NSEI' for Nifty 50, '^NDX' for NASDAQ 100.
    """
    headers = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"}
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?interval=1d&range=1d"
    try:
        resp = requests.get(url, headers=headers, timeout=3.5)
        if resp.status_code == 200:
            data = resp.json()
            meta = data.get("chart", {}).get("result", [{}])[0].get("meta", {})
            ltp = meta.get("regularMarketPrice", None)
            if ltp and float(ltp) > 0:
                return float(ltp)
    except Exception:
        pass
    return None


def evaluate_live_macro_regime(
    fetch_live_quotes: bool = True,
    nifty_parquet_path: str = NIFTY_PARQUET,
    nasdaq_parquet_path: str = NASDAQ_PARQUET,
) -> Dict[str, Any]:
    """
    Evaluates current daily and live intraday macro regime status for both Nifty 50 and NASDAQ 100.
    Returns a comprehensive regime status dictionary.
    """
    now_iso = datetime.now().isoformat()
    result: Dict[str, Any] = {
        "timestamp": now_iso,
        "is_bear_regime": False,
        "regime_status": "BULL / NORMAL",
        "action_mode": "FULL_DEPLOYMENT",
        "target_cohort_size": 3,
        "cash_buffer_pct": 5.0,
        "nifty": {
            "status": "UNKNOWN",
            "close": None,
            "sma_200": None,
            "sma_50": None,
            "vol_20d_ann": None,
            "is_bull": True,
            "reasons": [],
        },
        "nasdaq": {
            "status": "UNKNOWN",
            "close": None,
            "sma_200": None,
            "sma_50": None,
            "vol_20d_ann": None,
            "is_risk_off": False,
            "reasons": [],
        },
        "summary": "Macro indicators within normal bounds.",
    }

    # 1. Process Nifty 50
    if os.path.exists(nifty_parquet_path):
        try:
            n_df = pd.read_parquet(nifty_parquet_path)
            n_df.index = pd.to_datetime(n_df.index)
            if n_df.index.tz is not None:
                n_df.index = n_df.index.tz_localize(None)
            n_df = n_df.sort_index()

            # Append live quote if available
            live_nifty = fetch_live_index_quote("^NSEI") if fetch_live_quotes else None
            closes = n_df["Close"].copy()
            if live_nifty and abs(live_nifty - closes.iloc[-1]) > 1.0:
                closes.iloc[-1] = live_nifty

            n_close = float(closes.iloc[-1])
            n_sma200 = float(closes.rolling(200, min_periods=40).mean().iloc[-1])
            n_sma50 = float(closes.rolling(50, min_periods=20).mean().iloc[-1])
            n_vol20 = float(closes.pct_change().rolling(20, min_periods=10).std().iloc[-1] * np.sqrt(252))

            n_reasons = []
            if n_close < n_sma200:
                n_reasons.append(f"Close ({n_close:.1f}) < 200D SMA ({n_sma200:.1f})")
            if n_close < n_sma50 and n_vol20 > 0.15:
                n_reasons.append(f"Close < 50D SMA ({n_sma50:.1f}) with high vol ({n_vol20*100:.1f}% > 15%)")

            nifty_is_bull = len(n_reasons) == 0
            result["nifty"] = {
                "status": "BULL / HEALTHY" if nifty_is_bull else "BEAR / CAUTION",
                "close": round(n_close, 2),
                "sma_200": round(n_sma200, 2),
                "sma_50": round(n_sma50, 2),
                "vol_20d_ann": round(n_vol20 * 100, 2),
                "is_bull": nifty_is_bull,
                "reasons": n_reasons,
            }
        except Exception as e:
            result["nifty"]["reasons"].append(f"Calculation error: {e}")

    # 2. Process NASDAQ 100
    if os.path.exists(nasdaq_parquet_path):
        try:
            ndx_df = pd.read_parquet(nasdaq_parquet_path)
            ndx_df.index = pd.to_datetime(ndx_df.index)
            if ndx_df.index.tz is not None:
                ndx_df.index = ndx_df.index.tz_localize(None)
            ndx_df = ndx_df.sort_index()

            live_ndx = fetch_live_index_quote("^NDX") if fetch_live_quotes else None
            ndx_closes = ndx_df["Close"].copy()
            if live_ndx and abs(live_ndx - ndx_closes.iloc[-1]) > 5.0:
                ndx_closes.iloc[-1] = live_ndx

            ndx_close = float(ndx_closes.iloc[-1])
            ndx_sma200 = float(ndx_closes.rolling(200, min_periods=40).mean().iloc[-1])
            ndx_sma50 = float(ndx_closes.rolling(50, min_periods=20).mean().iloc[-1])
            ndx_vol20 = float(ndx_closes.pct_change().rolling(20, min_periods=10).std().iloc[-1] * np.sqrt(252))

            ndx_reasons = []
            if ndx_close < ndx_sma200:
                ndx_reasons.append(f"Close ({ndx_close:.1f}) < 200D SMA ({ndx_sma200:.1f})")
            if ndx_close < ndx_sma50 and ndx_vol20 > 0.22:
                ndx_reasons.append(f"Close < 50D SMA ({ndx_sma50:.1f}) with high vol ({ndx_vol20*100:.1f}% > 22%)")

            nasdaq_risk_off = len(ndx_reasons) > 0
            result["nasdaq"] = {
                "status": "GLOBAL RISK-OFF" if nasdaq_risk_off else "NORMAL / RISK-ON",
                "close": round(ndx_close, 2),
                "sma_200": round(ndx_sma200, 2),
                "sma_50": round(ndx_sma50, 2),
                "vol_20d_ann": round(ndx_vol20 * 100, 2),
                "is_risk_off": nasdaq_risk_off,
                "reasons": ndx_reasons,
            }
        except Exception as e:
            result["nasdaq"]["reasons"].append(f"Calculation error: {e}")

    # 3. Synthesize Combined Portfolio Macro Gateway (Option A)
    n_bull = result["nifty"].get("is_bull", True)
    ndx_risk_off = result["nasdaq"].get("is_risk_off", False)

    if not n_bull or ndx_risk_off:
        result["is_bear_regime"] = True
        result["regime_status"] = "BEAR / GLOBAL RISK-OFF"
        result["action_mode"] = "THROTTLED_DEPLOYMENT"
        result["target_cohort_size"] = 1
        result["cash_buffer_pct"] = 30.0

        all_cautions = []
        if not n_bull:
            all_cautions.append(f"Domestic Nifty Caution ({'; '.join(result['nifty']['reasons'])})")
        if ndx_risk_off:
            all_cautions.append(f"Global NASDAQ Shock ({'; '.join(result['nasdaq']['reasons'])})")
        result["summary"] = f"RISK GATE ACTIVE: { ' | '.join(all_cautions) }. Throttling new entries to 1 slot & preserving 30% cash."
    else:
        result["is_bear_regime"] = False
        result["regime_status"] = "BULL / NORMAL"
        result["action_mode"] = "FULL_DEPLOYMENT"
        result["target_cohort_size"] = 3
        result["cash_buffer_pct"] = 5.0
        result["summary"] = "Both Nifty 50 and NASDAQ 100 are healthy. Full cohort deployment active (3 slots, 5% cash buffer)."

    return result


if __name__ == "__main__":
    regime = evaluate_live_macro_regime(fetch_live_quotes=True)
    print("=" * 70)
    print("SEQUENCE ALPHA: LIVE MACRO REGIME GATEWAY")
    print("=" * 70)
    print(f"Timestamp:       {regime['timestamp']}")
    print(f"Regime Status:   {regime['regime_status']}")
    print(f"Action Mode:     {regime['action_mode']}")
    print(f"Target Cohort:   {regime['target_cohort_size']} slot(s) daily")
    print(f"Cash Buffer:     {regime['cash_buffer_pct']}%")
    print("-" * 70)
    print(f"Nifty 50:        {regime['nifty']['status']} | Close: {regime['nifty']['close']} | 200D SMA: {regime['nifty']['sma_200']}")
    print(f"NASDAQ 100:      {regime['nasdaq']['status']} | Close: {regime['nasdaq']['close']} | 200D SMA: {regime['nasdaq']['sma_200']}")
    print("-" * 70)
    print(f"Summary:         {regime['summary']}")
    print("=" * 70)
