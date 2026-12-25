"""
Telemetry, Feature Analytics, Monte Carlo Evaluation & Action Log Service
for SequenceAlpha Dashboard.

Computes strictly real metrics from:
- Daily OHLCV parquets & Data/feature_engineering.py (22 canonical TFT features)
- Intraday 5-minute parquets & entry-exit-model/live_market_intraday_features.py
- Stage-1/Stage-2 Monte Carlo entry & exit models (entry-exit-model/monte_carlo.py)
- Live TFT inference caches (5Y Champion & 10Y National)
- Portfolio states, order logs, trade ledgers, macro regime & operational logs.
"""

from __future__ import annotations

import json
import math
import os
import sys
import time as time_mod
from datetime import datetime, time
from typing import Any

import numpy as np
import pandas as pd

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ENTRY_EXIT_DIR = os.path.join(BASE_DIR, "entry-exit-model")
for _p in (BASE_DIR, ENTRY_EXIT_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from Data.feature_engineering import (
    add_macro_regime_features,
    add_nasdaq_rolling_beta,
    add_relative_strength,
    add_rolling_beta,
    feature_enginiering,
)
from Data.historical_data.paths import (
    HISTORICAL_DATA_PATH,
    HISTORICAL_INTRADAY_DATA_PATH,
)
from live_market_intraday_features import (
    _predicted_implied_daily_volatility,
    _prediction_daily_drift,
    build_live_intraday_features,
)
from monte_carlo import simulate_exit_price, simulate_wait_price
from premarket_intraday_features import load_data as load_intraday_parquet
from utility.paper_trade.macro_regime import evaluate_live_macro_regime

# Canonical 22 model training features (matches Executables/model_execute.py)
# Human-readable financial names explicitly distinguishing Return Volatility vs Trading Volume
CANONICAL_FEATURES_META: list[dict[str, str]] = [
    {
        "key": "Returns_5D",
        "label": "5-Day Price Return",
        "subtitle": "Trailing 5-session close-to-close return",
        "group": "Momentum & Trend",
        "format": "pct",
    },
    {
        "key": "Intraday_Return",
        "label": "Daily Open-to-Close Return",
        "subtitle": "Single-session open-to-close price change",
        "group": "Momentum & Trend",
        "format": "pct",
    },
    {
        "key": "EMA-Cross-Spread",
        "label": "EMA 9 vs EMA 21 Trend Spread",
        "subtitle": "Short-term exponential moving average divergence",
        "group": "Momentum & Trend",
        "format": "pct",
    },
    {
        "key": "Long-Term-Momentum-ratio",
        "label": "Price to 200-Day SMA Ratio",
        "subtitle": "Long-term trend position relative to 200-day average",
        "group": "Momentum & Trend",
        "format": "num",
    },
    {
        "key": "relative_strength_60d",
        "label": "60-Day Relative Strength vs Nifty 50",
        "subtitle": "60-session excess return over Nifty 50 benchmark",
        "group": "Momentum & Trend",
        "format": "pct",
    },
    {
        "key": "RSI-close-score",
        "label": "Relative Strength Index (14-Day RSI)",
        "subtitle": "14-day price momentum oscillator (0 to 100)",
        "group": "Momentum & Trend",
        "format": "num",
    },
    {
        "key": "ATR-Ratio",
        "label": "ATR Compression Ratio (14D / 50D)",
        "subtitle": "14-day vs 50-day Average True Range volatility ratio",
        "group": "Volatility & Range",
        "format": "num",
    },
    {
        "key": "Volatility-Contraction",
        "label": "Price Volatility Contraction (20D vs 100D)",
        "subtitle": "20-day vs 100-day close standard deviation change",
        "group": "Volatility & Range",
        "format": "pct",
    },
    {
        "key": "Intraday_Spread",
        "label": "Daily High-Low Price Range",
        "subtitle": "Session high-minus-low price span as % of close",
        "group": "Volatility & Range",
        "format": "pct",
    },
    {
        "key": "Intraday_Spread_Zscore",
        "label": "Daily Price Range Z-Score (20-Day)",
        "subtitle": "Standardized deviation of daily high-low range",
        "group": "Volatility & Range",
        "format": "z",
    },
    {
        "key": "Vol_Percentile_Rank",
        "label": "Cross-Sectional Return Volatility Rank",
        "subtitle": "Universe percentile of 25-day return volatility",
        "group": "Volatility & Range",
        "format": "pct",
    },
    {
        "key": "Volume-dry-up-ratio",
        "label": "Trading Volume Dry-Up Ratio (5D / 50D)",
        "subtitle": "5-day average share volume vs 50-day share volume",
        "group": "Volume & Structure",
        "format": "num",
    },
    {
        "key": "Close-High-distance-20D",
        "label": "Drawdown from 20-Day High",
        "subtitle": "Percentage distance below trailing 20-day peak close",
        "group": "Volume & Structure",
        "format": "pct",
    },
    {
        "key": "Volume-High-distance-20D",
        "label": "Trading Volume vs 20-Day Peak Volume",
        "subtitle": "Daily share volume distance from 20-day maximum volume",
        "group": "Volume & Structure",
        "format": "pct",
    },
    {
        "key": "Pct_52W_High",
        "label": "Drawdown from 52-Week High",
        "subtitle": "Percentage distance below trailing 252-day high",
        "group": "Volume & Structure",
        "format": "pct",
    },
    {
        "key": "Beta_60D",
        "label": "60-Day Beta to Nifty 50",
        "subtitle": "Rolling 60-day return sensitivity to Nifty 50",
        "group": "Cross-Market & Macro",
        "format": "num",
    },
    {
        "key": "Beta_Nasdaq_60D",
        "label": "60-Day Beta to NASDAQ 100",
        "subtitle": "Rolling 60-day return sensitivity to NASDAQ 100",
        "group": "Cross-Market & Macro",
        "format": "num",
    },
    {
        "key": "Macro_Nifty_Trend_200D",
        "label": "Nifty 50 Trend vs 200-Day SMA",
        "subtitle": "Domestic benchmark distance from 200-day average",
        "group": "Cross-Market & Macro",
        "format": "pct",
    },
    {
        "key": "Macro_Nifty_Vol_20D",
        "label": "Nifty 50 Annualized Volatility (20-Day)",
        "subtitle": "20-day annualized return volatility of Nifty 50",
        "group": "Cross-Market & Macro",
        "format": "pct",
    },
    {
        "key": "Market_Breadth_SMA50",
        "label": "Universe Market Breadth (> 50-Day SMA)",
        "subtitle": "Percentage of NSE stocks trading above 50-day average",
        "group": "Cross-Market & Macro",
        "format": "pct",
    },
    {
        "key": "Macro_Nasdaq_Mom_5D",
        "label": "NASDAQ 100 Risk-Adjusted Momentum (5-Day)",
        "subtitle": "5-day NASDAQ return scaled by 60-day return volatility",
        "group": "Cross-Market & Macro",
        "format": "z",
    },
    {
        "key": "Macro_Nasdaq_Nifty_Spread_20D",
        "label": "20-Day NASDAQ 100 vs Nifty 50 Return Spread",
        "subtitle": "20-day global vs domestic benchmark return differential",
        "group": "Cross-Market & Macro",
        "format": "pct",
    },
]

INTRADAY_FEATURES_META: list[dict[str, str]] = [
    {
        "key": "vwap",
        "label": "Intraday Volume-Weighted Average Price",
        "subtitle": "Cumulative session rupee turnover divided by share volume",
        "format": "inr",
    },
    {
        "key": "vwap_dev",
        "label": "Price Deviation from Intraday VWAP",
        "subtitle": "Percentage distance of current price from session VWAP",
        "format": "pct",
    },
    {
        "key": "vol_surge_ratio",
        "label": "5-Minute Relative Trading Volume",
        "subtitle": "Current 5-min bar share volume vs 20-day slot average",
        "format": "x",
    },
    {
        "key": "cum_vol_surge_ratio",
        "label": "Cumulative Session Relative Trading Volume",
        "subtitle": "Cumulative morning share volume vs 20-day time-of-day mean",
        "format": "x",
    },
    {
        "key": "blended_drift_5m",
        "label": "Blended Expected Price Drift (5-Min)",
        "subtitle": "Daily TFT median alpha fused with live 5-min momentum",
        "format": "bps",
    },
    {
        "key": "vol_5m",
        "label": "Intraday Realized Return Volatility (5-Min)",
        "subtitle": "Rolling 5-minute log-return standard deviation",
        "format": "pct",
    },
]

_universe_cache: dict[str, Any] = {"ts": 0.0, "items": [], "vol_dist": [], "breadth_series": {}}
_benchmark_cache: dict[str, Any] = {"ts": 0.0, "nifty": None, "nasdaq": None}
_analysis_cache: dict[str, dict[str, Any]] = {}
_inference_lookup_cache: dict[int, dict[str, Any]] = {1: {"ts": 0.0, "map": {}}, 2: {"ts": 0.0, "map": {}}}


def _clean_float(val: Any, digits: int = 4) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return None
        return round(f, digits)
    except Exception:
        return None


def _file_to_symbol(fname: str) -> str:
    stem = fname[:-8] if fname.endswith(".parquet") else fname
    if "_" in stem:
        exch, rest = stem.split("_", 1)
        return f"{exch}:{rest}"
    return stem


def _symbol_to_parquet_candidates(symbol: str) -> list[str]:
    clean = symbol.strip().upper()
    if ":" not in clean:
        clean = f"NSE:{clean}"
    if clean.startswith("NSE:") and not any(
        clean.endswith(sfx) for sfx in ("-EQ", "-BE", "-BZ", "-SM", "-INDEX")
    ):
        clean = f"{clean}-EQ"
    base = clean.replace(":", "_")
    cands = [f"{base}.parquet"]
    if base.endswith("-BE"):
        cands.append(f"{base[:-3]}-EQ.parquet")
    elif base.endswith("-EQ"):
        cands.append(f"{base[:-3]}-BE.parquet")
    return cands


def _resolve_daily_parquet(symbol: str) -> tuple[str | None, str]:
    cands = _symbol_to_parquet_candidates(symbol)
    for c in cands:
        fp = os.path.join(HISTORICAL_DATA_PATH, c)
        if os.path.isfile(fp):
            return fp, _file_to_symbol(c)
    return None, symbol.strip().upper()


def _resolve_intraday_symbol_stem(symbol: str) -> str | None:
    for c in _symbol_to_parquet_candidates(symbol):
        fp = os.path.join(HISTORICAL_INTRADAY_DATA_PATH, c)
        if os.path.isfile(fp):
            return c[:-8]
    return None


def _get_benchmarks() -> tuple[pd.DataFrame | None, pd.DataFrame | None]:
    now_ts = time_mod.time()
    if _benchmark_cache["nifty"] is not None and (now_ts - _benchmark_cache["ts"] < 300.0):
        return _benchmark_cache["nifty"], _benchmark_cache["nasdaq"]

    nifty_fp = os.path.join(HISTORICAL_DATA_PATH, "NSE_NIFTY50-INDEX.parquet")
    nasdaq_fp = os.path.join(HISTORICAL_DATA_PATH, "NASDAQ_NDX-INDEX.parquet")
    nifty_df = None
    nasdaq_df = None
    if os.path.isfile(nifty_fp):
        nifty_df = pd.read_parquet(nifty_fp)
        nifty_df.index = pd.to_datetime(nifty_df.index).tz_localize(None)
        nifty_df = nifty_df.sort_index()
        nifty_df["Returns"] = nifty_df["Close"].pct_change()
    if os.path.isfile(nasdaq_fp):
        nasdaq_df = pd.read_parquet(nasdaq_fp)
        nasdaq_df.index = pd.to_datetime(nasdaq_df.index).tz_localize(None)
        nasdaq_df = nasdaq_df.sort_index()

    _benchmark_cache["ts"] = now_ts
    _benchmark_cache["nifty"] = nifty_df
    _benchmark_cache["nasdaq"] = nasdaq_df
    return nifty_df, nasdaq_df


def get_inference_lookup(acc_id: int) -> dict[str, dict[str, Any]]:
    now_ts = time_mod.time()
    slot = _inference_lookup_cache.get(acc_id, {"ts": 0.0, "map": {}})
    if slot["map"] and (now_ts - slot["ts"] < 30.0):
        return slot["map"]

    fname = "tft_live_inference_10y_latest.parquet" if acc_id == 2 else "tft_live_inference_5y_latest.parquet"
    fp = os.path.join(BASE_DIR, "Data", "cache", fname)
    mapping: dict[str, dict[str, Any]] = {}
    if os.path.isfile(fp):
        try:
            df = pd.read_parquet(fp)
            if not df.empty and "p50_returns_predicted" in df.columns:
                df = df.sort_values("p50_returns_predicted", ascending=False).reset_index(drop=True)
                n_total = max(len(df), 1)
                for idx, row in df.iterrows():
                    sym = str(row.get("symbol", "")).strip()
                    p10 = float(row.get("p10", 0.0) or 0.0)
                    p50 = float(row.get("p50_returns_predicted", 0.0) or 0.0)
                    p90 = float(row.get("p90", 0.0) or 0.0)
                    skew = float(row.get("upside_skew", p90 / max(abs(p10), 1e-4)) or 0.0)
                    decile = min(10, max(1, 10 - int((idx / n_total) * 10)))
                    entry_obj = {
                        "symbol": sym,
                        "rank": int(idx + 1),
                        "total_ranked": int(n_total),
                        "decile": int(decile),
                        "as_of_date": str(row.get("date", ""))[:10],
                        "p10": round(p10, 4),
                        "p50": round(p50, 4),
                        "p90": round(p90, 4),
                        "upside_skew": round(skew, 3),
                        "uncertainty_spread": round(p90 - p10, 4),
                    }
                    mapping[sym] = entry_obj
                    # Also index base ticker so -BE / -EQ lookups match cleanly
                    if sym.endswith("-EQ") or sym.endswith("-BE"):
                        alt = sym[:-3] + ("-BE" if sym.endswith("-EQ") else "-EQ")
                        if alt not in mapping:
                            mapping[alt] = entry_obj
        except Exception as e:
            print(f"[Telemetry] Error reading {fp}: {e}")

    _inference_lookup_cache[acc_id] = {"ts": now_ts, "map": mapping}
    return mapping


def get_universe_index() -> dict[str, Any]:
    """
    Indexes all daily parquets in Data/historical_data/data/daily, plus caches cross-sectional
    25D volatility distribution and recent market breadth (> SMA50) so single-symbol feature
    analysis matches universe statistics without scanning 700 files per request.
    """
    now_ts = time_mod.time()
    if _universe_cache["items"] and (now_ts - _universe_cache["ts"] < 300.0):
        return _universe_cache

    items: list[dict[str, Any]] = []
    vol_list: list[float] = []
    breadth_counts: dict[str, list[int]] = {}
    intraday_files = (
        set(os.listdir(HISTORICAL_INTRADAY_DATA_PATH))
        if os.path.isdir(HISTORICAL_INTRADAY_DATA_PATH)
        else set()
    )
    inf_5y = get_inference_lookup(1)

    if os.path.isdir(HISTORICAL_DATA_PATH):
        for fname in sorted(os.listdir(HISTORICAL_DATA_PATH)):
            if not fname.endswith(".parquet") or fname.endswith("-INDEX.parquet"):
                continue
            fp = os.path.join(HISTORICAL_DATA_PATH, fname)
            sym = _file_to_symbol(fname)
            try:
                df = pd.read_parquet(fp, columns=["Close", "Volume"]).tail(180)
                if len(df) < 25:
                    continue
                df.index = pd.to_datetime(df.index).tz_localize(None)
                c_last = float(df["Close"].iloc[-1])
                c_prev = float(df["Close"].iloc[-2]) if len(df) >= 2 else c_last
                chg_1d = ((c_last - c_prev) / c_prev * 100.0) if c_prev > 0 else 0.0
                turnover_20d = float((df["Close"] * df["Volume"]).tail(20).mean())
                vol_25d = float(df["Close"].pct_change().tail(25).std() or 0.0)
                if vol_25d > 0 and not math.isnan(vol_25d):
                    vol_list.append(vol_25d)

                # Accumulate recent 90-day breadth (> SMA50)
                sma50 = df["Close"].rolling(50).mean()
                tail_b = (df["Close"] > sma50).tail(90)
                for dt_k, val_b in tail_b.items():
                    d_str = dt_k.strftime("%Y-%m-%d")
                    if d_str not in breadth_counts:
                        breadth_counts[d_str] = [0, 0]
                    breadth_counts[d_str][1] += 1
                    if bool(val_b):
                        breadth_counts[d_str][0] += 1

                inf = inf_5y.get(sym)
                series_tag = sym.split("-")[-1] if "-" in sym else "EQ"
                items.append({
                    "symbol": sym,
                    "ticker": sym.replace("NSE:", "").split("-")[0],
                    "series": series_tag,
                    "last_date": df.index[-1].strftime("%Y-%m-%d"),
                    "close": round(c_last, 2),
                    "change_1d_pct": round(chg_1d, 2),
                    "turnover_20d": round(turnover_20d, 0),
                    "has_intraday": fname in intraday_files,
                    "p50_5y": inf["p50"] if inf else None,
                    "rank_5y": inf["rank"] if inf else None,
                })
            except Exception:
                continue

    breadth_series = {
        d: round(v[0] / max(v[1], 1), 4) for d, v in breadth_counts.items() if v[1] >= 10
    }
    vol_arr = sorted(vol_list)
    _universe_cache.update({
        "ts": now_ts,
        "items": items,
        "vol_dist": vol_arr,
        "breadth_series": breadth_series,
    })
    return _universe_cache


def search_universe(query: str = "", limit: int = 30) -> list[dict[str, Any]]:
    idx = get_universe_index()
    items = idx["items"]
    q = (query or "").strip().upper()
    if not q:
        # Return highest ranked TFT 5Y stocks first, then highest turnover
        ranked = sorted(
            items,
            key=lambda x: (x["rank_5y"] is None, x["rank_5y"] or 9999, -(x["turnover_20d"] or 0)),
        )
        return ranked[:limit]

    exact_or_prefix = []
    substring = []
    for it in items:
        if it["ticker"].startswith(q) or it["symbol"].startswith(q):
            exact_or_prefix.append(it)
        elif q in it["symbol"]:
            substring.append(it)
    return (exact_or_prefix + substring)[:limit]


def _is_nse_market_live(live_quote: dict[str, Any] | None = None) -> bool:
    now = datetime.now()
    if now.weekday() < 5 and time(9, 15) <= now.time() <= time(15, 30):
        return True
    if live_quote and live_quote.get("updated_at"):
        try:
            age = (now - datetime.fromisoformat(str(live_quote["updated_at"]))).total_seconds()
            if age < 45.0 and now.weekday() < 5 and time(9, 0) <= now.time() <= time(15, 45):
                return True
        except Exception:
            pass
    return False


def _compute_daily_features_and_gates(
    symbol: str,
    acc_id: int,
    state_dict: dict[str, Any] | None = None,
) -> dict[str, Any]:
    fp, resolved_parquet_sym = _resolve_daily_parquet(symbol)
    if not fp:
        return {
            "found": False,
            "symbol": symbol,
            "error": f"No daily historical parquet found for {symbol}.",
        }

    raw_df = pd.read_parquet(fp)
    raw_df.index = pd.to_datetime(raw_df.index).tz_localize(None)
    raw_df = raw_df.sort_index()
    raw_df = raw_df.loc[~raw_df.index.duplicated(keep="first")].copy()

    # Hygiene metrics on raw unstandardized OHLCV
    c_last = float(raw_df["Close"].iloc[-1])
    c_prev = float(raw_df["Close"].iloc[-2]) if len(raw_df) >= 2 else c_last
    h_last = float(raw_df["High"].iloc[-1])
    l_last = float(raw_df["Low"].iloc[-1])
    turnover_series = raw_df["Close"] * raw_df["Volume"]
    avg_turnover_20d = float(turnover_series.tail(20).mean())
    vol_20d_daily = float(raw_df["Close"].pct_change().tail(20).std() or 0.0)
    as_of_date = raw_df.index[-1].strftime("%Y-%m-%d")

    # Daily OHLCV history (up to 320 trading days for full scrollable history)
    daily_bars = [
        {
            "time": dt.strftime("%Y-%m-%d"),
            "shortTime": dt.strftime("%d %b '%y"),
            "open": round(float(r["Open"]), 2),
            "high": round(float(r["High"]), 2),
            "low": round(float(r["Low"]), 2),
            "price": round(float(r["Close"]), 2),
            "volume": int(float(r.get("Volume", 0) or 0)),
        }
        for dt, r in raw_df.tail(320).iterrows()
    ]

    # Compute all 22 canonical features via Data/feature_engineering.py
    nifty_df, nasdaq_df = _get_benchmarks()
    feat_df = feature_enginiering(raw_df.copy(), symbol)
    if nifty_df is not None and not feat_df.empty:
        feat_df = add_rolling_beta(feat_df, nifty_df, window=60)
        feat_df = add_relative_strength(feat_df, nifty_df, window=[60])
    if nasdaq_df is not None and not feat_df.empty:
        feat_df = add_nasdaq_rolling_beta(feat_df, nasdaq_df, window=60)

    if not feat_df.empty:
        feat_df["Datetime"] = feat_df.index
        if nifty_df is not None:
            feat_df = add_macro_regime_features(
                feat_df, nifty_df, nasdaq_df=nasdaq_df, date_col="Datetime"
            )

        # Empirical cross-sectional Vol_Percentile_Rank & Market_Breadth_SMA50 from universe index
        uni = get_universe_index()
        vol_dist = uni.get("vol_dist", [])
        if vol_dist and "Daily_Vol" in feat_df.columns:
            arr_v = np.array(vol_dist, dtype=np.float64)
            feat_df["Vol_Percentile_Rank"] = (
                np.searchsorted(arr_v, feat_df["Daily_Vol"].fillna(0.0).to_numpy()) / max(len(arr_v), 1)
            )
        else:
            feat_df["Vol_Percentile_Rank"] = feat_df["Daily_Vol"].rank(pct=True)

        breadth_map = uni.get("breadth_series", {})
        if breadth_map:
            mapped_b = feat_df.index.strftime("%Y-%m-%d").map(breadth_map)
            sma50_local = (feat_df["Close"] > feat_df["Sma-50"]).astype(float)
            feat_df["Market_Breadth_SMA50"] = [
                float(mb) if (mb is not None and not pd.isna(mb)) else float(sl)
                for mb, sl in zip(mapped_b, sma50_local)
            ]

    # Build structured 22-feature list with rolling 160-day time series
    tail_feat = feat_df.tail(160) if not feat_df.empty else pd.DataFrame()
    features_list: list[dict[str, Any]] = []
    for meta in CANONICAL_FEATURES_META:
        k = meta["key"]
        if not tail_feat.empty and k in tail_feat.columns:
            s = tail_feat[k].dropna()
            series_pts = [
                {"time": dt.strftime("%Y-%m-%d"), "value": _clean_float(val, 4)}
                for dt, val in s.items()
                if _clean_float(val, 4) is not None
            ]
            latest_v = series_pts[-1]["value"] if series_pts else None
            prev_v = series_pts[-2]["value"] if len(series_pts) >= 2 else latest_v
            vals_60 = [p["value"] for p in series_pts[-60:] if p["value"] is not None]
            min_60 = round(min(vals_60), 4) if vals_60 else None
            max_60 = round(max(vals_60), 4) if vals_60 else None
        else:
            series_pts = []
            latest_v = None
            prev_v = None
            min_60 = None
            max_60 = None

        features_list.append({
            "key": k,
            "label": meta["label"],
            "subtitle": meta.get("subtitle", ""),
            "group": meta["group"],
            "format": meta["format"],
            "latest": latest_v,
            "prev": prev_v,
            "min_60d": min_60,
            "max_60d": max_60,
            "series": series_pts,
        })

    # TFT Inference & Gating Checks
    inf_map = get_inference_lookup(acc_id)
    tft_info = inf_map.get(symbol) or inf_map.get(resolved_parquet_sym)
    quarantine_dict = (state_dict or {}).get("quarantine", {}) if isinstance(state_dict, dict) else {}
    in_quarantine = symbol in quarantine_dict or resolved_parquet_sym in quarantine_dict
    quarantine_bars_left = quarantine_dict.get(symbol) or quarantine_dict.get(resolved_parquet_sym) or 0

    raw_sym_upper = symbol.strip().upper()
    series_code = raw_sym_upper.split("-")[-1] if "-" in raw_sym_upper else "EQ"
    circuit_locked = abs(h_last - l_last) < 1e-6

    p50_val = tft_info["p50"] if tft_info else None
    skew_val = tft_info["upside_skew"] if tft_info else None
    if acc_id == 2:
        conv_pass = bool(p50_val is not None and p50_val >= 0.035)
        conv_rule = "p50 >= +3.50% (10Y Decile Hurdle)"
        skew_pass = True
        skew_rule = "Not required on Account 2 (10Y)"
    else:
        conv_pass = bool(p50_val is not None and p50_val > 0.0)
        conv_rule = "p50 > 0.00% (Positive Alpha Rank)"
        skew_pass = bool(skew_val is not None and skew_val >= 1.25)
        skew_rule = "p90 / |p10| >= 1.25 (5Y Upside Skew)"

    price_pass = c_last >= 20.0
    turnover_pass = avg_turnover_20d >= 1e7
    quarantine_pass = not in_quarantine
    circuit_pass = not circuit_locked

    macro_info = evaluate_live_macro_regime(fetch_live_quotes=False)

    gates = [
        {
            "key": "conviction",
            "label": "TFT Conviction Gate",
            "rule": conv_rule,
            "value": f"{p50_val * 100:+.2f}%" if p50_val is not None else "Not in latest inference",
            "passed": conv_pass,
        },
        {
            "key": "upside_skew",
            "label": "Upside / Downside Skew",
            "rule": skew_rule,
            "value": f"{skew_val:.2f}x" if skew_val is not None else "N/A",
            "passed": skew_pass,
        },
        {
            "key": "hygiene_price",
            "label": "Hygiene Price Floor",
            "rule": "Daily Close >= ₹20.00",
            "value": f"₹{c_last:,.2f}",
            "passed": price_pass,
        },
        {
            "key": "hygiene_turnover",
            "label": "Hygiene Liquidity Floor",
            "rule": "20D Avg Turnover >= ₹1.00 Cr",
            "value": f"₹{avg_turnover_20d / 1e7:.2f} Cr",
            "passed": turnover_pass,
        },
        {
            "key": "circuit_lock",
            "label": "Circuit Lock Check",
            "rule": "Prior Daily High != Low",
            "value": "Normal Range" if circuit_pass else "Locked (High == Low)",
            "passed": circuit_pass,
        },
        {
            "key": "quarantine",
            "label": "5-Bar Stop Quarantine",
            "rule": "Excluded for 5 bars after stop loss",
            "value": "Clear" if quarantine_pass else f"Quarantined ({quarantine_bars_left} bars)",
            "passed": quarantine_pass,
        },
        {
            "key": "series",
            "label": "Exchange Segment Series",
            "rule": "NSE Cash Market (-EQ / -BE)",
            "value": f"-{series_code}",
            "passed": series_code in ("EQ", "BE"),
        },
    ]

    all_passed = all(g["passed"] for g in gates)

    return {
        "found": True,
        "symbol": raw_sym_upper,
        "resolved_parquet_symbol": resolved_parquet_sym,
        "as_of_date": as_of_date,
        "latest_close": round(c_last, 2),
        "prev_close": round(c_prev, 2),
        "change_1d_pct": round(((c_last - c_prev) / c_prev * 100.0) if c_prev > 0 else 0.0, 2),
        "avg_turnover_20d": round(avg_turnover_20d, 2),
        "volatility_20d": round(vol_20d_daily, 4),
        "series_code": series_code,
        "daily_bars": daily_bars,
        "features": features_list,
        "tft": tft_info,
        "gates": gates,
        "all_gates_passed": all_passed,
        "macro_regime": {
            "status": macro_info.get("regime_status", "UNKNOWN"),
            "is_bear": bool(macro_info.get("is_bear_regime", False)),
            "target_cohort_size": macro_info.get("target_cohort_size", 3),
            "cash_buffer_pct": macro_info.get("cash_buffer_pct", 15.0),
        },
    }


def _compute_intraday_and_mc(
    symbol: str,
    tft_info: dict[str, Any] | None,
    slot_info: dict[str, Any] | None,
    daily_vol_20d: float,
    latest_price: float,
    pending_entry: dict[str, Any] | None = None,
    live_quote: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Computes:
    1. 5-minute intraday features (VWAP, VWAP dev, Slot RVOL, Cum RVOL, Blended 5m Drift, 5m Vol)
    2. Entry Monte Carlo parameters + authoritative decision signal (N=10,000, alpha=0.10, W=0.50)
    3. Exit Monte Carlo parameters + authoritative decision signal (N=10,000, alpha=0.25, W=0.10)
    Explicitly flags `available: False` whenever underlying 5-min data or active holding is absent.
    """
    stem = _resolve_intraday_symbol_stem(symbol)
    p50_val = float(tft_info["p50"]) if (tft_info and tft_info.get("p50") is not None) else 0.0
    p10_val = float(tft_info["p10"]) if (tft_info and tft_info.get("p10") is not None) else (p50_val - 0.03)
    p90_val = float(tft_info["p90"]) if (tft_info and tft_info.get("p90") is not None) else (p50_val + 0.03)

    intraday_payload: dict[str, Any] = {
        "available": False,
        "reason": f"No 5-minute intraday parquet available for {symbol}.",
        "as_of_session": None,
        "features": [],
    }
    mc_entry_payload: dict[str, Any] = {
        "available": False,
        "mode": "entry",
        "reason": f"Entry Monte Carlo unavailable: 5-minute intraday bars not present for {symbol}.",
    }

    if stem is not None:
        raw_5m = load_intraday_parquet(stem)
        if raw_5m is not None and not raw_5m.empty:
            try:
                # Keep last 25 trading days for accurate 20D slot RVOL without unnecessary overhead
                cutoff_dt = raw_5m.index[-1] - pd.Timedelta(days=40)
                sub_5m = raw_5m[raw_5m.index >= cutoff_dt].copy()
                feat_5m = build_live_intraday_features(sub_5m, tft_p50=p50_val)
                last_session_date = feat_5m.index[-1].date()
                session_df = feat_5m[feat_5m.index.date == last_session_date].copy()

                # Build rolling 5-min feature graphs over last 90 bars
                tail_5m = feat_5m.tail(90)
                intra_feats = []
                for meta in INTRADAY_FEATURES_META:
                    k = meta["key"]
                    if k in tail_5m.columns:
                        pts = []
                        for dt_i, v_i in tail_5m[k].dropna().items():
                            val_num = float(v_i) * 10000.0 if meta["format"] == "bps" else float(v_i)
                            cleaned = _clean_float(val_num, 4)
                            if cleaned is not None:
                                pts.append({"time": dt_i.strftime("%d %b %H:%M"), "value": cleaned})
                        intra_feats.append({
                            "key": k,
                            "label": meta["label"],
                            "subtitle": meta.get("subtitle", ""),
                            "format": meta["format"],
                            "latest": pts[-1]["value"] if pts else None,
                            "series": pts,
                        })

                intraday_payload = {
                    "available": True,
                    "reason": None,
                    "as_of_session": str(last_session_date),
                    "features": intra_feats,
                }

                # Entry Monte Carlo over morning window (09:15 - 10:45)
                morning_df = session_df[
                    (session_df.index.time >= time(9, 15))
                    & (session_df.index.time <= time(10, 45))
                ].copy()
                if len(morning_df) >= 3:
                    rng_state = np.random.get_state()
                    np.random.seed(42 + abs(hash(symbol)) % 10000)
                    try:
                        T = len(morning_df)
                        N = 10000
                        ALPHA = 0.10
                        W = 0.50
                        K = max(1, int(ALPHA * N))
                        closes = morning_df["Close"].to_numpy(dtype=float)
                        drifts = morning_df["blended_drift_5m"].to_numpy(dtype=float)
                        vols = morning_df["vol_5m"].to_numpy(dtype=float)
                        vwaps = morning_df["vwap"].to_numpy(dtype=float)
                        vrats = morning_df["vol_surge_ratio"].to_numpy(dtype=float)
                        times_lbl = [ts.strftime("%H:%M") for ts in morning_df.index]
                        day_open = float(morning_df["Open"].iloc[0])

                        streak = 0
                        chosen_idx = T - 1
                        signal_str = "WAIT: monitoring morning drift"
                        last_f_mean = float(closes[-1])
                        last_p_wait = float(closes[-1])
                        last_cvar = float(closes[-1])

                        # Evaluate step-by-step matching entry-exit-model/monte_carlo.py
                        for t_idx in range(T):
                            m_rem = (T - 1) - t_idx
                            p_t = float(closes[t_idx])
                            mu_t = float(drifts[t_idx])
                            sig_t = max(float(vols[t_idx]), 0.0005)
                            if m_rem == 0:
                                chosen_idx = t_idx
                                signal_str = "BUY_NOW: 10:45 deadline hit"
                                break
                            f_mean, p_wait, cwar = simulate_wait_price(
                                N=2500, P_t=p_t, m=m_rem, W=W, K=max(1, int(ALPHA * 2500)), mu_t=mu_t, sigma_t=sig_t
                            )
                            last_f_mean, last_p_wait, last_cvar = float(f_mean), float(p_wait), float(cwar)
                            if p_t <= p_wait:
                                streak += 1
                            else:
                                streak = 0

                            if streak >= 2:
                                chosen_idx = t_idx
                                signal_str = f"BUY_NOW: streak confirmation ({streak}/2)"
                                break
                            elif p_t <= p_wait and p_t > vwaps[t_idx] and vrats[t_idx] >= 1.5:
                                chosen_idx = t_idx
                                signal_str = f"BUY_NOW: momentum + RVOL ({vrats[t_idx]:.2f}x)"
                                break

                        # Anchor forward simulation parameters at the decision / active evaluation bar
                        sim_idx = min(chosen_idx, max(0, T - 4))
                        m_steps = max(4, T - sim_idx)
                        p_anchor = float(closes[sim_idx])
                        mu_anchor = float(drifts[sim_idx])
                        sig_anchor = max(float(vols[sim_idx]), 0.0008)
                        f_m_full, p_w_full, cw_full = simulate_wait_price(
                            N=N, P_t=p_anchor, m=m_steps, W=W, K=K, mu_t=mu_anchor, sigma_t=sig_anchor
                        )
                        p_fill = float(closes[chosen_idx]) * 1.0005
                        is_bps = ((p_fill - day_open) / day_open * 10000.0) if day_open > 0 else 0.0

                        mc_entry_payload = {
                            "available": True,
                            "mode": "entry",
                            "is_live_queue": False,
                            "session_date": str(last_session_date),
                            "n_simulations": N,
                            "alpha": ALPHA,
                            "weight": W,
                            "steps": int(m_steps),
                            "anchor_time": times_lbl[sim_idx],
                            "decision_time": times_lbl[chosen_idx],
                            "start_price": round(p_anchor, 2),
                            "day_open": round(day_open, 2),
                            "fill_price": round(p_fill, 2),
                            "is_bps": round(is_bps, 2),
                            "mu": round(mu_anchor, 6),
                            "sigma": round(sig_anchor, 6),
                            "f_mean": round(float(f_m_full), 2),
                            "p_wait": round(float(p_w_full), 2),
                            "cvar": round(float(cw_full), 2),
                            "signal": signal_str,
                            "streak": int(streak),
                            "step_labels": times_lbl[sim_idx : sim_idx + m_steps + 1],
                            "realized_path": [round(float(x), 2) for x in closes[sim_idx:]],
                            "chosen_offset": int(chosen_idx - sim_idx),
                        }
                    finally:
                        np.random.set_state(rng_state)
            except Exception as e:
                intraday_payload["reason"] = f"Intraday feature computation error: {e}"

    # If the symbol is actively queued in `pending_mc_entries`, anchor Entry MC
    # directly to today's live evaluation state so the chart matches the live queue 1:1.
    if isinstance(pending_entry, dict) and pending_entry.get("symbol"):
        try:
            now_dt = datetime.now()
            eval_str = str(pending_entry.get("last_eval_time") or "").strip()
            eval_dt = now_dt
            if eval_str:
                try:
                    eval_dt = datetime.strptime(eval_str, "%Y-%m-%d %H:%M:%S")
                except Exception:
                    eval_dt = now_dt

            p_anchor = float(
                pending_entry.get("last_ltp")
                or (live_quote or {}).get("ltp")
                or latest_price
                or pending_entry.get("shortlist_price")
                or 0.0
            )
            if p_anchor > 0:
                day_open = float(
                    pending_entry.get("day_open")
                    or (live_quote or {}).get("open_price")
                    or pending_entry.get("shortlist_price")
                    or p_anchor
                )
                deadline_dt = eval_dt.replace(hour=10, minute=45, second=0, microsecond=0)
                raw_m = pending_entry.get("last_m_rem")
                if raw_m is not None:
                    m_steps = max(4, min(18, int(raw_m)))
                else:
                    secs_left = max(0.0, (deadline_dt - eval_dt).total_seconds())
                    m_steps = max(4, min(18, int(secs_left // 300) or 10))

                vol_20d_eff = float(pending_entry.get("volatility_20d") or daily_vol_20d or 0.02)
                mu_anchor = (
                    float(pending_entry["last_mu"])
                    if pending_entry.get("last_mu") is not None
                    else float((p50_val / 5.0) / 75.0)
                )
                sig_anchor = (
                    max(float(pending_entry["last_sigma"]), 0.0005)
                    if pending_entry.get("last_sigma") is not None
                    else max(float(vol_20d_eff / math.sqrt(75.0)), 0.0008)
                )

                p_w_live = pending_entry.get("last_p_wait")
                f_m_live = pending_entry.get("last_f_mean")
                cw_live = pending_entry.get("last_cvar")
                if p_w_live is None or f_m_live is None or cw_live is None:
                    rng_state = np.random.get_state()
                    np.random.seed(42 + abs(hash(symbol)) % 10000)
                    try:
                        f_m_calc, p_w_calc, cw_calc = simulate_wait_price(
                            N=10000, P_t=p_anchor, m=m_steps, W=0.50, K=1000, mu_t=mu_anchor, sigma_t=sig_anchor
                        )
                    finally:
                        np.random.set_state(rng_state)
                    f_m_live = float(f_m_calc) if f_m_live is None else float(f_m_live)
                    p_w_live = float(p_w_calc) if p_w_live is None else float(p_w_live)
                    cw_live = float(cw_calc) if cw_live is None else float(cw_live)

                step_labels = [
                    (eval_dt + pd.Timedelta(minutes=5 * k)).strftime("%H:%M")
                    for k in range(m_steps + 1)
                ]
                is_bps = ((p_anchor * 1.0005 - day_open) / day_open * 10000.0) if day_open > 0 else 0.0
                mc_entry_payload = {
                    "available": True,
                    "mode": "entry",
                    "is_live_queue": True,
                    "session_date": eval_dt.strftime("%Y-%m-%d"),
                    "n_simulations": 10000,
                    "alpha": 0.10,
                    "weight": 0.50,
                    "steps": int(m_steps),
                    "anchor_time": step_labels[0],
                    "decision_time": step_labels[0],
                    "start_price": round(p_anchor, 2),
                    "day_open": round(day_open, 2),
                    "fill_price": round(p_anchor * 1.0005, 2),
                    "is_bps": round(is_bps, 2),
                    "mu": round(mu_anchor, 6),
                    "sigma": round(sig_anchor, 6),
                    "f_mean": round(float(f_m_live), 2),
                    "p_wait": round(float(p_w_live), 2),
                    "last_p_wait_ts": pending_entry.get("last_p_wait_ts") or pending_entry.get("last_eval_time"),
                    "has_intraday_data": bool(pending_entry.get("has_intraday_data", True)),
                    "cvar": round(float(cw_live), 2),
                    "signal": str(pending_entry.get("last_signal") or "PENDING_MORNING_MC"),
                    "streak": int(pending_entry.get("streak") or 0),
                    "step_labels": step_labels,
                    "realized_path": [round(p_anchor, 2)],
                    "chosen_offset": 0,
                }
        except Exception as e:
            print(f"[Telemetry] Live pending MC override failed for {symbol}: {e}")

    # Exit Monte Carlo (Active Holding or Candidate Horizon Projection)
    mc_exit_payload: dict[str, Any] = {
        "available": False,
        "mode": "exit",
        "reason": "Exit Monte Carlo applies to active portfolio holdings with remaining holding bars.",
    }
    if slot_info and slot_info.get("symbol"):
        entry_px = float(slot_info.get("entry_price") or latest_price)
        cur_px = float(slot_info.get("ltp") or latest_price or entry_px)
        hold_bar = int(slot_info.get("holding_bar") or 0)
        exp_bar = int(slot_info.get("expiry_bar") or 5)
        rem_days = max(1, exp_bar - hold_bar)

        mu_d = float(_prediction_daily_drift(p50_val))
        sig_d = max(
            float(_predicted_implied_daily_volatility(p10_val, p90_val)),
            max(daily_vol_20d, 0.008),
        )
        N_ex = 10000
        ALPHA_ex = 0.25
        W_ex = 0.10
        K_ex = max(1, int(ALPHA_ex * N_ex))

        rng_state = np.random.get_state()
        np.random.seed(99 + abs(hash(symbol)) % 10000)
        try:
            f_m_ex, p_w_ex, cw_ex = simulate_exit_price(
                N=N_ex,
                P_t=cur_px,
                m=rem_days,
                W=W_ex,
                K=K_ex,
                mu_t=mu_d,
                sigma_t=sig_d,
            )
        finally:
            np.random.set_state(rng_state)

        if hold_bar >= exp_bar:
            ex_sig = "EXIT_NOW: Day-5 holding horizon reached"
        elif cur_px >= float(p_w_ex):
            ex_sig = "EXIT_NOW: Early profit booking (LTP >= P_wait)"
        else:
            ex_sig = f"HOLD: Continuation value ₹{float(p_w_ex):.2f} exceeds LTP"

        step_lbls = [f"Day {hold_bar + d}" for d in range(rem_days + 1)]
        mc_exit_payload = {
            "available": True,
            "mode": "exit",
            "n_simulations": N_ex,
            "alpha": ALPHA_ex,
            "weight": W_ex,
            "steps": int(rem_days),
            "holding_bar": hold_bar,
            "expiry_bar": exp_bar,
            "entry_price": round(entry_px, 2),
            "stop_price": round(float(slot_info.get("stop_price") or entry_px * 0.955), 2),
            "target_1_price": round(entry_px * 1.06, 2),
            "start_price": round(cur_px, 2),
            "mu": round(mu_d, 6),
            "sigma": round(sig_d, 6),
            "f_mean": round(float(f_m_ex), 2),
            "p_wait": round(float(p_w_ex), 2),
            "cvar": round(float(cw_ex), 2),
            "signal": ex_sig,
            "step_labels": step_lbls,
            "realized_path": [round(cur_px, 2)],
        }

    return {
        "intraday": intraday_payload,
        "mc_entry": mc_entry_payload,
        "mc_exit": mc_exit_payload,
    }


def build_symbol_analysis(
    symbol: str,
    acc_id: int = 1,
    mode: str = "live",
    state_dict: dict[str, Any] | None = None,
    intraday_chart_series: list[dict[str, Any]] | None = None,
    orders_list: list[dict[str, Any]] | None = None,
    trades_list: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    cache_key = f"{symbol}:{acc_id}:{mode}"
    now_ts = time_mod.time()
    cached = _analysis_cache.get(cache_key)
    if cached and (now_ts - cached["ts"] < (10.0 if mode == "live" else 45.0)):
        return cached["data"]

    base = _compute_daily_features_and_gates(symbol, acc_id=acc_id, state_dict=state_dict)
    if not base.get("found"):
        return base

    if mode == "daily_only":
        out = {
            **base,
            "data_basis": "DAILY_ONLY",
            "data_basis_notice": "Computed strictly from daily EOD OHLCV parquets and daily TFT inference caches (no intraday ticks).",
        }
        _analysis_cache[cache_key] = {"ts": now_ts, "data": out}
        return out

    # Locate slot, entry/exit markers, and live quote status
    slots = (state_dict or {}).get("slots", []) if isinstance(state_dict, dict) else []
    slot_info = next(
        (s for s in slots if isinstance(s, dict) and s.get("symbol") == base["symbol"]),
        None,
    )
    live_quotes = (
        (state_dict or {}).get("live_quotes", {})
        if isinstance(state_dict, dict) and isinstance((state_dict or {}).get("live_quotes"), dict)
        else {}
    )
    live_q = live_quotes.get(base["symbol"])
    is_live = _is_nse_market_live(live_q)

    cur_ltp = float(
        (slot_info or {}).get("ltp")
        or (live_q or {}).get("ltp")
        or base["latest_close"]
    )

    # Build entry / exit reference markers for price chart dashed crosshairs
    markers: list[dict[str, Any]] = []
    if slot_info and slot_info.get("entry_price"):
        ep = float(slot_info["entry_price"])
        markers.append({
            "type": "ENTRY",
            "date": str(slot_info.get("entry_date") or ""),
            "price": round(ep, 2),
            "label": f"Entry ₹{ep:.2f}",
        })
        if slot_info.get("stop_price"):
            sp = float(slot_info["stop_price"])
            markers.append({
                "type": "STOP",
                "date": "",
                "price": round(sp, 2),
                "label": f"Stop ₹{sp:.2f}",
            })
        markers.append({
            "type": "TARGET_1",
            "date": "",
            "price": round(ep * 1.06, 2),
            "label": f"T1 ₹{ep * 1.06:.2f}",
        })

    # Include recent closed trade entry/exit markers for this symbol if present
    for tr in (trades_list or []):
        if str(tr.get("symbol", "")).upper() == base["symbol"]:
            ep_t = _clean_float(tr.get("entry_price"), 2)
            xp_t = _clean_float(tr.get("exit_price"), 2)
            if ep_t and not any(m["type"] == "ENTRY" and m["date"] == str(tr.get("entry_date", "")) for m in markers):
                markers.append({
                    "type": "ENTRY",
                    "date": str(tr.get("entry_date", "")),
                    "price": ep_t,
                    "label": f"Entry ₹{ep_t:.2f}",
                })
            if xp_t:
                markers.append({
                    "type": "EXIT",
                    "date": str(tr.get("exit_date", "")),
                    "price": xp_t,
                    "label": f"Exit ₹{xp_t:.2f}",
                })

    pending_list = (
        (state_dict or {}).get("pending_mc_entries", [])
        if isinstance(state_dict, dict) and isinstance((state_dict or {}).get("pending_mc_entries"), list)
        else []
    )
    pending_entry = next(
        (p for p in pending_list if isinstance(p, dict) and p.get("symbol") == base["symbol"]),
        None,
    )

    mc_bundle = _compute_intraday_and_mc(
        symbol=base["symbol"],
        tft_info=base.get("tft"),
        slot_info=slot_info,
        daily_vol_20d=float(base.get("volatility_20d") or 0.02),
        latest_price=cur_ltp,
        pending_entry=pending_entry,
        live_quote=live_q,
    )

    out = {
        **base,
        "data_basis": "LIVE_AND_DAILY",
        "is_live_feed": is_live,
        "last_live_data_ts": (state_dict or {}).get("last_live_data_ts") if isinstance(state_dict, dict) else None,
        "capital_alerts": (state_dict or {}).get("capital_alerts", []) if isinstance(state_dict, dict) else [],
        "ltp": round(cur_ltp, 2),
        "slot": slot_info,
        "markers": markers,
        "intraday_bars": intraday_chart_series or [],
        **mc_bundle,
    }
    _analysis_cache[cache_key] = {"ts": now_ts, "data": out}
    return out


def build_candidates_funnel(acc_id: int, state_dict: dict[str, Any] | None = None, limit: int = 20) -> list[dict[str, Any]]:
    inf_map = get_inference_lookup(acc_id)
    # Deduplicate by actual canonical rank entries
    seen_ranks: set[int] = set()
    ordered = []
    for item in sorted(inf_map.values(), key=lambda x: x["rank"]):
        if item["rank"] not in seen_ranks:
            seen_ranks.add(item["rank"])
            ordered.append(item)
        if len(ordered) >= limit:
            break

    slots = (state_dict or {}).get("slots", []) if isinstance(state_dict, dict) else []
    held_syms = {s.get("symbol") for s in slots if isinstance(s, dict) and s.get("symbol")}
    quarantine_dict = (state_dict or {}).get("quarantine", {}) if isinstance(state_dict, dict) else {}

    uni_by_sym = {u["symbol"]: u for u in get_universe_index()["items"]}
    funnel_rows: list[dict[str, Any]] = []

    for c in ordered:
        sym = c["symbol"]
        u = uni_by_sym.get(sym)
        if not u and (sym.endswith("-BE") or sym.endswith("-EQ")):
            alt = sym[:-3] + ("-EQ" if sym.endswith("-BE") else "-BE")
            u = uni_by_sym.get(alt)

        close_px = u["close"] if u else None
        turn_20d = u["turnover_20d"] if u else None
        has_intra = bool(u["has_intraday"]) if u else (_resolve_intraday_symbol_stem(sym) is not None)

        p50_ok = (c["p50"] >= 0.035) if acc_id == 2 else (c["p50"] > 0.0)
        skew_ok = True if acc_id == 2 else (c["upside_skew"] >= 1.25)
        hygiene_ok = bool(
            (close_px is None or close_px >= 20.0)
            and (turn_20d is None or turn_20d >= 1e7)
        )
        quar_ok = sym not in quarantine_dict
        is_held = sym in held_syms

        if is_held:
            stage_status = "HELD_IN_PORTFOLIO"
        elif not p50_ok:
            stage_status = "REJECTED_CONVICTION"
        elif not skew_ok:
            stage_status = "REJECTED_SKEW"
        elif not hygiene_ok:
            stage_status = "REJECTED_HYGIENE"
        elif not quar_ok:
            stage_status = "QUARANTINED"
        else:
            stage_status = "QUALIFIED_READY"

        funnel_rows.append({
            "rank": c["rank"],
            "symbol": sym,
            "as_of_date": c["as_of_date"],
            "close": close_px,
            "turnover_20d_cr": round(turn_20d / 1e7, 2) if turn_20d else None,
            "p10": c["p10"],
            "p50": c["p50"],
            "p90": c["p90"],
            "upside_skew": c["upside_skew"],
            "p50_passed": p50_ok,
            "skew_passed": skew_ok,
            "hygiene_passed": hygiene_ok,
            "quarantine_passed": quar_ok,
            "mc_available": has_intra,
            "status": stage_status,
        })

    return funnel_rows


def build_action_logs_and_diagnostics(
    acc1_bundle: dict[str, Any],
    acc2_bundle: dict[str, Any],
    ws_clients_count: int = 0,
) -> dict[str, Any]:
    """
    Constructs:
    1. Structured chronological action events across Account 1 (5Y), Account 2 (10Y),
       hygiene gates, quarantine state, and operational log tails.
    2. Full System Health & Macro Regime diagnostics (housed in the Logs screen, never in top bar).
    """
    events: list[dict[str, Any]] = []

    def _load_full_order_timestamps(acc_label: str) -> dict[str, list[str]]:
        """Maps symbol -> sorted list of real execution ISO timestamps for non-BUY exit orders."""
        csv_name = (
            "paper_orders_log_account_2_10y.csv"
            if acc_label == "10Y"
            else "paper_orders_log_account_1_5y.csv"
        )
        fp = os.path.join(BASE_DIR, csv_name)
        out_map: dict[str, list[str]] = {}
        if os.path.isfile(fp):
            try:
                odf = pd.read_csv(fp)
                for _, r in odf.iterrows():
                    act_s = str(r.get("action", "")).upper()
                    sym_s = str(r.get("symbol", "")).strip()
                    ts_s = str(r.get("timestamp", "")).strip()
                    if sym_s and ts_s and "BUY" not in act_s:
                        out_map.setdefault(sym_s, []).append(ts_s)
            except Exception:
                pass
        return out_map

    def _ingest_account_events(bundle: dict[str, Any], acc_label: str):
        exit_ts_map = _load_full_order_timestamps(acc_label)

        for idx_o, o in enumerate(bundle.get("orders", [])):
            ts = str(o.get("timestamp", "")).strip()
            sym = str(o.get("symbol", ""))
            act = str(o.get("action", "ORDER"))
            sh = o.get("shares", 0)
            px = o.get("price", 0)
            comm = o.get("commission", 0)
            slip = o.get("slippage", 0)
            reason = str(o.get("reason", ""))
            events.append({
                "id": f"ord-{acc_label}-{idx_o}-{o.get('order_id', ts)}",
                "timestamp": ts,
                "account": acc_label,
                "category": "FILL",
                "symbol": sym,
                "summary": f"{act}: {sh} sh @ ₹{px}",
                "detail": reason,
                "payload": {
                    "execution_timestamp": ts,
                    "order_id": o.get("order_id"),
                    "turnover_inr": o.get("turnover"),
                    "commission_inr": comm,
                    "slippage_inr": slip,
                },
            })

        for idx_t, t in enumerate(bundle.get("trades", [])):
            ex_dt = str(t.get("exit_date", "")).strip()
            sym = str(t.get("symbol", "")).strip()
            net_pnl = t.get("net_pnl", 0)
            net_ret = t.get("net_return_pct", 0)
            outcome = str(t.get("outcome", ""))
            ex_reason = str(t.get("exit_reason", ""))

            # Match exact execution date & time from orders log on that exit_date
            cand_ts = [ts for ts in exit_ts_map.get(sym, []) if ts.startswith(ex_dt)]
            exec_ts = cand_ts[-1] if cand_ts else ex_dt

            events.append({
                "id": f"trd-{acc_label}-{idx_t}-{t.get('trade_id', sym + ex_dt)}",
                "timestamp": exec_ts,
                "account": acc_label,
                "category": "EXIT",
                "symbol": sym,
                "summary": f"Closed {sym} ({outcome}: ₹{float(net_pnl):+,.2f} / {float(net_ret):+.2f}%)",
                "detail": ex_reason,
                "payload": {
                    "entry_date": t.get("entry_date"),
                    "exit_execution_time": exec_ts,
                    "holding_days": t.get("holding_days"),
                    "entry_price": t.get("entry_price"),
                    "exit_price": t.get("exit_price"),
                    "gross_pnl": t.get("gross_pnl"),
                    "total_commission": t.get("total_commission"),
                    "net_pnl": net_pnl,
                },
            })

        q_map = bundle.get("quarantine", {}) or {}
        if isinstance(q_map, dict):
            for q_sym, q_bars in q_map.items():
                # Use the true historical stop-loss / exit execution timestamp, never current time
                sym_exits = exit_ts_map.get(q_sym, [])
                if sym_exits:
                    quar_ts = sym_exits[-1]
                else:
                    matching_tr = next(
                        (tr for tr in bundle.get("trades", []) if str(tr.get("symbol", "")) == q_sym),
                        None,
                    )
                    quar_ts = str(matching_tr.get("exit_date", "")) if matching_tr else "Prior Session Exit"
                events.append({
                    "id": f"quar-{acc_label}-{q_sym}",
                    "timestamp": quar_ts,
                    "account": acc_label,
                    "category": "GATE",
                    "symbol": q_sym,
                    "summary": f"Quarantine triggered on exit ({q_bars} bars remaining)",
                    "detail": "Excluded from fresh cohort entry following stop-loss or Day-5 loss exit.",
                    "payload": {
                        "triggered_at": quar_ts,
                        "remaining_bars": q_bars,
                    },
                })

    _ingest_account_events(acc1_bundle, "5Y")
    _ingest_account_events(acc2_bundle, "10Y")

    # Operational log lines: only ingest lines carrying an explicit execution date/time stamp
    import re
    iso_dt_re = re.compile(r"(\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}:\d{2})")
    bracket_time_re = re.compile(r"^\[(\d{2}:\d{2}:\d{2})\].*signal date=(\d{4}-\d{2}-\d{2})")

    lpath = os.path.join(BASE_DIR, "live_data.log")
    if os.path.isfile(lpath):
        try:
            with open(lpath, "r", errors="replace") as lf:
                lines = [ln.strip() for ln in lf.readlines() if ln.strip()][-40:]
            for idx_l, ln in enumerate(lines):
                m_iso = iso_dt_re.search(ln)
                m_brk = bracket_time_re.search(ln)
                if m_iso:
                    parsed_ts = m_iso.group(1).replace(" ", "T")
                elif m_brk:
                    parsed_ts = f"{m_brk.group(2)}T{m_brk.group(1)}"
                else:
                    continue
                events.append({
                    "id": f"log-STREAM-{idx_l}",
                    "timestamp": parsed_ts,
                    "account": "SYS",
                    "category": "STREAM",
                    "symbol": "",
                    "summary": ln[:140],
                    "detail": "Source: live_data.log",
                    "payload": {"execution_timestamp": parsed_ts, "raw": ln},
                })
        except Exception:
            pass

    def _sort_key(ev: dict[str, Any]) -> str:
        ts = str(ev.get("timestamp", ""))
        return ts if (len(ts) >= 10 and ts[:4].isdigit()) else "0000-00-00"

    events.sort(key=_sort_key, reverse=True)

    # System Health & Macro Regime Diagnostics
    token_path = os.path.join(BASE_DIR, "Data", "broker_data", "access_token.env")
    token_exists = os.path.isfile(token_path)
    token_updated = (
        datetime.fromtimestamp(os.path.getmtime(token_path)).strftime("%Y-%m-%d %H:%M:%S IST")
        if token_exists
        else "Missing"
    )
    token_age_hrs = (
        round((time_mod.time() - os.path.getmtime(token_path)) / 3600.0, 1)
        if token_exists
        else None
    )

    macro = evaluate_live_macro_regime(fetch_live_quotes=False)
    acc1_upd = acc1_bundle.get("portfolio", {}).get("last_updated", "Unknown")
    acc2_upd = acc2_bundle.get("portfolio", {}).get("last_updated", "Unknown")

    diagnostics = {
        "server_time_ist": datetime.now().strftime("%Y-%m-%d %H:%M:%S IST"),
        "market_session": "OPEN (09:15 - 15:30 IST)" if _is_nse_market_live() else "CLOSED (After-Hours / Post-Close)",
        "ws_active_clients": ws_clients_count,
        "fyers_token": {
            "present": token_exists,
            "last_refreshed": token_updated,
            "age_hours": token_age_hrs,
            "healthy": bool(token_exists and (token_age_hrs is not None and token_age_hrs < 24.0)),
        },
        "state_sync": {
            "account_1_5y_updated": acc1_upd,
            "account_2_10y_updated": acc2_upd,
            "daily_parquets_indexed": len(get_universe_index()["items"]),
            "intraday_5m_parquets_available": (
                len(os.listdir(HISTORICAL_INTRADAY_DATA_PATH))
                if os.path.isdir(HISTORICAL_INTRADAY_DATA_PATH)
                else 0
            ),
        },
        "macro_regime": macro,
    }

    return {
        "diagnostics": diagnostics,
        "events": events[:180],
    }
