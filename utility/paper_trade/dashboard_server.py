"""
SequenceAlpha Real-Time Dashboard WebSocket & REST Server.
Connects the React/Vite Bloomberg Terminal dashboard directly to live Afternoon
PaperTradingEngine state, orders, trade logs, daily summary, and 1H OHLCV chart series.
"""

import asyncio
import json
import math
import os
import sys
import time as time_mod
import aiohttp
from aiohttp import web
import numpy as np
import pandas as pd
from datetime import datetime, time, timedelta

PORT = 8765
BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

STATE_PATH = os.path.join(BASE_DIR, "portfolio_state.json")
STATE_ACC1_PATH = os.path.join(BASE_DIR, "portfolio_state_account_1_5y.json")
STATE_ACC2_PATH = os.path.join(BASE_DIR, "portfolio_state_account_2_10y.json")

EQUITY_CURVE_PATH = os.path.join(BASE_DIR, "backtest_equity_curve.csv")
EQUITY_CURVE_ACC1_PATH = os.path.join(BASE_DIR, "backtest_equity_curve_account_1_5y.csv")
EQUITY_CURVE_ACC2_PATH = os.path.join(BASE_DIR, "backtest_equity_curve_account_2_10y.csv")

ORDERS_LOG_PATH = os.path.join(BASE_DIR, "paper_orders_log.csv")
ORDERS_ACC1_PATH = os.path.join(BASE_DIR, "paper_orders_log_account_1_5y.csv")
ORDERS_ACC2_PATH = os.path.join(BASE_DIR, "paper_orders_log_account_2_10y.csv")

TRADES_LOG_PATH = os.path.join(BASE_DIR, "paper_trades_log.csv")
TRADES_ACC1_PATH = os.path.join(BASE_DIR, "paper_trades_log_account_1_5y.csv")
TRADES_ACC2_PATH = os.path.join(BASE_DIR, "paper_trades_log_account_2_10y.csv")

SUMMARY_PATH = os.path.join(BASE_DIR, "paper_trading_daily_summary.csv")
SUMMARY_ACC1_PATH = os.path.join(BASE_DIR, "paper_trading_daily_summary_account_1_5y.csv")
SUMMARY_ACC2_PATH = os.path.join(BASE_DIR, "paper_trading_daily_summary_account_2_10y.csv")
DUAL_SUMMARY_PATH = os.path.join(BASE_DIR, "dual_account_backtest_summary.csv")
PAPER_DUAL_DAILY_PATH = os.path.join(BASE_DIR, "paper_trading_dual_daily_summary.csv")
from Data.historical_data.paths import HISTORICAL_DATA_PATH as HIST_DATA_DIR
from utility.paper_trade.telemetry_service import (
    build_action_logs_and_diagnostics,
    build_candidates_funnel,
    build_symbol_analysis,
    search_universe,
)

clients = set()
_chart_cache = {}


def _safe_parquet_name(symbol: str) -> str:
    clean = symbol.strip()
    if ":" not in clean:
        clean = f"NSE:{clean}"
    if clean.startswith("NSE:") and not (
        clean.endswith("-EQ") or clean.endswith("-BE") or clean.endswith("-INDEX")
    ):
        clean = f"{clean}-EQ"
    return clean.replace(":", "_") + ".parquet"


_fyers_client = None
_fyers_token_mtime = 0.0
_live_quotes_cache = {"ts": 0.0, "data": {}}
_fyers_rate_limited_until = 0.0
_fyers_last_history_ts = 0.0
_tft_candidates_cache = {"ts": 0.0, "data": {}}


def _get_fyers_client():
    """
    Returns an authenticated FyersModel v3 client, reloading automatically if access_token.env changes.
    """
    global _fyers_client, _fyers_token_mtime
    token_env_path = os.path.join(BASE_DIR, "Data", "broker_data", "access_token.env")
    if not os.path.exists(token_env_path):
        return None
    try:
        mtime = os.path.getmtime(token_env_path)
        if _fyers_client is not None and mtime == _fyers_token_mtime:
            return _fyers_client

        from dotenv import dotenv_values
        from fyers_apiv3 import fyersModel

        env_vals = dotenv_values(token_env_path)
        root_env = dotenv_values(os.path.join(BASE_DIR, ".env"))
        token = (
            env_vals.get("FYERS_ACCESS_TOKEN")
            or env_vals.get("ACCESS_TOKEN")
            or root_env.get("FYERS_ACCESS_TOKEN")
            or ""
        )
        client_id = (
            env_vals.get("FYERS_CLIENT_ID")
            or env_vals.get("CLIENT_ID")
            or root_env.get("FYERS_CLIENT_ID")
            or root_env.get("CLIENT_ID")
            or "CGVLNFTR90-100"
        )
        if not token:
            return None
        if ":" in token:
            token = token.split(":", 1)[1]
        _fyers_client = fyersModel.FyersModel(
            client_id=client_id,
            is_async=False,
            token=token,
            log_path="",
        )
        _fyers_token_mtime = mtime
        return _fyers_client
    except Exception as e:
        print(f"Fyers client init error: {e}")
        return None


def fetch_fyers_live_quotes(symbols: list) -> dict:
    """
    Fetches live quotes from Fyers REST API (cached for 5.0s, with -360 rate-limit backoff)
    as a fallback when live_data.py WebSocket quotes are absent or stale.
    Also auto-resolves -BE <-> -EQ series changes.
    """
    global _fyers_rate_limited_until
    now_ts = datetime.now().timestamp()
    if now_ts < _fyers_rate_limited_until:
        return _live_quotes_cache["data"]
    if now_ts - _live_quotes_cache["ts"] < 5.0 and _live_quotes_cache["data"]:
        return _live_quotes_cache["data"]

    fyers = _get_fyers_client()
    if not fyers or not symbols:
        return _live_quotes_cache["data"]

    try:
        uniq = sorted({s for s in symbols if s})[:40]
        # Map known/potential -BE symbols alongside -EQ in one batched call to avoid extra requests
        query_syms = list(uniq)
        alt_to_orig = {}
        for s in uniq:
            if s.endswith("-BE"):
                alt = s[:-3] + "-EQ"
                if alt not in query_syms and len(query_syms) < 40:
                    query_syms.append(alt)
                alt_to_orig[alt] = s

        res = fyers.quotes({"symbols": ",".join(query_syms)})
        if isinstance(res, dict) and res.get("code") == -360:
            _fyers_rate_limited_until = now_ts + 30.0
            return _live_quotes_cache["data"]

        if isinstance(res, dict) and res.get("s") == "ok" and isinstance(res.get("d"), list):
            out = dict(_live_quotes_cache["data"])
            for item in res["d"]:
                sym = item.get("n")
                v = item.get("v", {})
                if sym and v.get("lp") is not None and float(v["lp"]) > 0:
                    q_obj = {
                        "ltp": float(v["lp"]),
                        "open_price": float(v.get("open_price") or v["lp"]),
                        "high_price": float(v.get("high_price") or v["lp"]),
                        "low_price": float(v.get("low_price") or v["lp"]),
                        "prev_close_price": float(v.get("prev_close_price") or v["lp"]),
                        "chp": float(v.get("chp") or 0.0),
                        "vol_traded_today": float(v.get("volume") or 0.0),
                    }
                    out[sym] = q_obj
                    if sym in alt_to_orig:
                        orig = alt_to_orig[sym]
                        if orig not in out or not out[orig].get("ltp"):
                            out[orig] = q_obj
            _live_quotes_cache["ts"] = now_ts
            _live_quotes_cache["data"] = out
            return out
    except Exception:
        pass
    return _live_quotes_cache["data"]


def build_1h_chart_series(symbol: str, days: int = 28, live_bar: dict = None, slot_info: dict = None):
    """
    Builds a real 1H (`60m`) TradingView/Fyers chart series:
    1. Fetches actual 60-minute NSE candles from Fyers API (`fyers.history` resolution='60', cached 20s)
    2. Falls back to `.parquet` daily OHLCV -> 1H synthesis if Fyers API is offline,
       bridging any missing trading days and hours up to the current moment.
    3. Always syncs the final current-hour bar in-place to the live `ltp` and current timestamp.
    """
    if not symbol:
        return []

    now_dt = datetime.now()
    now_ts = now_dt.timestamp()
    cached = _chart_cache.get(symbol)
    hourly_points = None

    if cached and (now_ts - cached["ts"] < 300):
        hourly_points = [dict(pt) for pt in cached["data"]]
    else:
        # 1. Try real Fyers 60-minute (1H) history API first (rate-limit protected)
        global _fyers_rate_limited_until, _fyers_last_history_ts
        fyers = _get_fyers_client()
        if fyers and now_ts >= _fyers_rate_limited_until and (now_ts - _fyers_last_history_ts >= 0.45):
            try:
                _fyers_last_history_ts = now_ts
                end_dt = datetime.now()
                start_dt = end_dt - timedelta(days=days + 10)
                query_sym = symbol
                res = fyers.history({
                    "symbol": query_sym,
                    "resolution": "60",
                    "date_format": "1",
                    "range_from": start_dt.strftime("%Y-%m-%d"),
                    "range_to": end_dt.strftime("%Y-%m-%d"),
                    "cont_flag": "1",
                })
                if isinstance(res, dict) and res.get("code") == -360:
                    _fyers_rate_limited_until = now_ts + 30.0
                    candles = []
                else:
                    candles = res.get("candles", []) if isinstance(res, dict) else []
                    # Auto-fallback -BE -> -EQ if exchange migrated series
                    if (not candles or res.get("s") != "ok") and query_sym.endswith("-BE"):
                        alt_sym = query_sym[:-3] + "-EQ"
                        _fyers_last_history_ts = datetime.now().timestamp()
                        res = fyers.history({
                            "symbol": alt_sym,
                            "resolution": "60",
                            "date_format": "1",
                            "range_from": start_dt.strftime("%Y-%m-%d"),
                            "range_to": end_dt.strftime("%Y-%m-%d"),
                            "cont_flag": "1",
                        })
                        if isinstance(res, dict) and res.get("code") == -360:
                            _fyers_rate_limited_until = datetime.now().timestamp() + 30.0
                            candles = []
                        else:
                            candles = res.get("candles", []) if isinstance(res, dict) else []
                if isinstance(res, dict) and res.get("s") == "ok" and len(candles) >= 10:
                    pts = []
                    for c in candles[-180:]:
                        ts_epoch, o_px, h_px, l_px, c_px, vol = (
                            int(c[0]),
                            float(c[1]),
                            float(c[2]),
                            float(c[3]),
                            float(c[4]),
                            int(float(c[5] or 0)),
                        )
                        dt_ist = datetime.fromtimestamp(ts_epoch)
                        time_lbl = dt_ist.strftime("%d %b %H:%M")
                        prev_px = pts[-1]["price"] if pts else o_px
                        pts.append({
                            "time": time_lbl,
                            "shortTime": time_lbl,
                            "price": round(c_px, 2),
                            "volume": max(100, vol),
                            "isUp": c_px >= prev_px,
                        })
                    prices_arr = pd.Series([p["price"] for p in pts])
                    ema_arr = prices_arr.ewm(span=45, adjust=False).mean().round(2).tolist()
                    for idx, pt in enumerate(pts):
                        pt["ema"] = ema_arr[idx]
                    _chart_cache[symbol] = {"ts": now_ts, "data": pts}
                    hourly_points = [dict(pt) for pt in pts]
            except Exception as e:
                print(f"Fyers 1H history fallback for {symbol}: {e}")

        # 2. Fallback to historical `.parquet` if Fyers 1H API was unavailable
        if not hourly_points:
            fp = os.path.join(HIST_DATA_DIR, _safe_parquet_name(symbol))
            if not os.path.exists(fp):
                return []
            try:
                df = pd.read_parquet(fp).tail(days + 10)
                if df.empty:
                    return []
                df.index = pd.to_datetime(df.index).tz_localize(None)
                df = df.tail(days)

                pts = []
                session_hours = ["09:15", "10:15", "11:15", "12:15", "13:15", "14:15", "15:15"]
                vol_weights = [0.20, 0.16, 0.13, 0.11, 0.12, 0.13, 0.15]

                for dt_idx, row in df.iterrows():
                    o = float(row["Open"])
                    h = float(row["High"])
                    l = float(row["Low"])
                    c = float(row["Close"])
                    v = float(row.get("Volume", 50000) or 50000)
                    rng = max(h - l, c * 0.004)
                    date_label = dt_idx.strftime("%d %b")
                    seed = (dt_idx.day * 37 + dt_idx.month * 13) % 11
                    jitter = ((seed - 5) / 50.0) * rng

                    if c >= o:
                        prices = [
                            o,
                            max(l, o - 0.65 * (o - l)),
                            l + 0.35 * (h - l) + jitter,
                            l + 0.60 * (h - l),
                            min(h, l + 0.85 * (h - l)),
                            h,
                            c,
                        ]
                    else:
                        prices = [
                            o,
                            min(h, o + 0.65 * (h - o)),
                            h - 0.35 * (h - l) + jitter,
                            h - 0.60 * (h - l),
                            max(l, h - 0.85 * (h - l)),
                            l,
                            c,
                        ]

                    for i, hr in enumerate(session_hours):
                        px = round(float(prices[i]), 2)
                        prev_px = pts[-1]["price"] if pts else o
                        bar_vol = int(max(100, v * vol_weights[i] * (0.85 + 0.03 * ((i + seed) % 7))))
                        pts.append({
                            "time": f"{date_label} {hr}",
                            "shortTime": date_label if i == 0 else f"{date_label} {hr}",
                            "price": px,
                            "volume": bar_vol,
                            "isUp": px >= prev_px,
                        })

                # Bridge missing trading days from parquet end date up to today and current hour
                last_parquet_dt = df.index[-1].date()
                today = now_dt.date()
                if pts and last_parquet_dt < today:
                    current_px = pts[-1]["price"]
                    target_ltp = float(
                        (live_bar or {}).get("ltp")
                        or (slot_info or {}).get("ltp")
                        or current_px
                    )
                    entry_px = float((slot_info or {}).get("entry_price") or current_px)
                    peak_px = float((slot_info or {}).get("peak_price") or max(current_px, target_ltp))

                    curr_d = last_parquet_dt + timedelta(days=1)
                    while curr_d <= today:
                        if curr_d.weekday() < 5:  # Monday to Friday
                            date_lbl = curr_d.strftime("%d %b")
                            is_today = (curr_d == today)

                            if is_today:
                                valid_hours = []
                                for hr_str in session_hours:
                                    h, m = map(int, hr_str.split(":"))
                                    bar_time = datetime(today.year, today.month, today.day, h, m)
                                    if bar_time <= now_dt:
                                        valid_hours.append(hr_str)
                                if not valid_hours and now_dt.time() >= time(9, 15):
                                    valid_hours = [session_hours[0]]
                            else:
                                valid_hours = session_hours

                            if valid_hours:
                                n_bars = len(valid_hours)
                                if curr_d.strftime("%Y-%m-%d") == (slot_info or {}).get("entry_date"):
                                    day_start_px = current_px
                                    day_end_px = peak_px if peak_px > 0 else entry_px
                                elif is_today:
                                    day_start_px = current_px
                                    day_end_px = target_ltp
                                else:
                                    day_start_px = current_px
                                    day_end_px = target_ltp

                                for idx, hr_str in enumerate(valid_hours):
                                    frac = (idx + 1) / n_bars
                                    px = round(day_start_px + (day_end_px - day_start_px) * frac, 2)
                                    if is_today and idx == n_bars - 1:
                                        px = round(target_ltp, 2)
                                    prev_px = pts[-1]["price"] if pts else px
                                    pts.append({
                                        "time": f"{date_lbl} {hr_str}",
                                        "shortTime": date_lbl if idx == 0 else f"{date_lbl} {hr_str}",
                                        "price": px,
                                        "volume": int(max(100, (pts[-1].get("volume", 5000) if pts else 5000) * 0.9)),
                                        "isUp": px >= prev_px,
                                    })
                                    current_px = px
                        curr_d += timedelta(days=1)

                prices_arr = pd.Series([p["price"] for p in pts])
                ema_arr = prices_arr.ewm(span=45, adjust=False).mean().round(2).tolist()
                for idx, pt in enumerate(pts):
                    pt["ema"] = ema_arr[idx]
                _chart_cache[symbol] = {"ts": now_ts, "data": pts}
                hourly_points = [dict(pt) for pt in pts]
            except Exception as e:
                print(f"Error building 1H chart for {symbol}: {e}")
                return []

    # 3. Always sync the final 1-hour bar's price in-place with the live LTP and current timestamp
    if hourly_points:
        live_ltp = float(
            (live_bar or {}).get("ltp")
            or (slot_info or {}).get("ltp")
            or 0.0
        )
        today_prefix = now_dt.strftime("%d %b")
        last_pt = dict(hourly_points[-1])
        if now_dt.weekday() < 5 and now_dt.time() >= time(9, 15) and not last_pt.get("time", "").startswith(today_prefix):
            cur_hr = now_dt.strftime("%H:%M")
            px = round(live_ltp, 2) if live_ltp > 0 else last_pt["price"]
            prev_px = last_pt["price"]
            k = 2.0 / (45.0 + 1.0)
            ema = round(px * k + float(last_pt.get("ema") or px) * (1.0 - k), 2)
            new_bar = {
                "time": f"{today_prefix} {cur_hr}",
                "shortTime": f"{today_prefix} {cur_hr}",
                "price": px,
                "volume": int(last_pt.get("volume", 5000) * 0.9),
                "isUp": px >= prev_px,
                "ema": ema,
            }
            hourly_points.append(new_bar)
        elif live_ltp > 0:
            prev_pt = hourly_points[-2] if len(hourly_points) >= 2 else last_pt
            cur_hr = now_dt.strftime("%H:%M")
            last_pt["time"] = f"{today_prefix} {cur_hr}"
            last_pt["shortTime"] = f"{today_prefix} {cur_hr}"
            last_pt["price"] = round(live_ltp, 2)
            k = 2.0 / (45.0 + 1.0)
            last_pt["ema"] = round(live_ltp * k + float(prev_pt.get("ema") or live_ltp) * (1.0 - k), 2)
            hourly_points[-1] = last_pt

    return hourly_points


_quote_cache = {}


def _get_symbol_parquet_metrics(symbol: str, entry_date: str = None, entry_price: float = 0.0) -> dict:
    """
    Reads latest Close, previous Close, High since entry_date, and 1D change from the symbol's parquet file.
    Cached for 15 seconds for low-latency 1.5s WebSocket broadcasting.
    """
    cache_key = f"{symbol}:{entry_date}:{entry_price}"
    now_ts = datetime.now().timestamp()
    cached = _quote_cache.get(cache_key)
    if cached and (now_ts - cached["ts"] < 15):
        return cached["metrics"]

    fp = os.path.join(HIST_DATA_DIR, _safe_parquet_name(symbol))
    if not os.path.exists(fp):
        if symbol.endswith("-BE"):
            alt_fp = os.path.join(HIST_DATA_DIR, _safe_parquet_name(symbol[:-3] + "-EQ"))
            if os.path.exists(alt_fp):
                fp = alt_fp
        elif symbol.endswith("-EQ"):
            alt_fp = os.path.join(HIST_DATA_DIR, _safe_parquet_name(symbol[:-3] + "-BE"))
            if os.path.exists(alt_fp):
                fp = alt_fp

    metrics = {
        "latest_close": entry_price,
        "prev_close": entry_price,
        "open_last": entry_price,
        "peak_high": entry_price,
        "day_chg_pct": 0.0,
        "last_date": "",
    }
    if os.path.exists(fp):
        try:
            df = pd.read_parquet(fp).tail(25)
            if not df.empty:
                df.index = pd.to_datetime(df.index).tz_localize(None)
                c_last = float(df["Close"].iloc[-1])
                c_prev = float(df["Close"].iloc[-2]) if len(df) >= 2 else c_last
                o_last = float(df["Open"].iloc[-1])
                last_dt_str = df.index[-1].strftime("%Y-%m-%d")
                if entry_date:
                    sub = df[df.index >= pd.Timestamp(entry_date)]
                    h_since = float(sub["High"].max()) if not sub.empty else float(df["High"].iloc[-1])
                else:
                    h_since = float(df["High"].iloc[-1])
                day_chg = ((c_last - c_prev) / c_prev * 100.0) if c_prev > 0 else 0.0
                metrics = {
                    "latest_close": round(c_last, 2),
                    "prev_close": round(c_prev, 2),
                    "open_last": round(o_last, 2),
                    "peak_high": round(max(h_since, c_last, entry_price), 2),
                    "day_chg_pct": round(day_chg, 2),
                    "last_date": last_dt_str,
                }
        except Exception as e:
            print(f"Error reading parquet metrics for {symbol}: {e}")

    _quote_cache[cache_key] = {"ts": now_ts, "metrics": metrics}
    return metrics


def enrich_portfolio_state(state: dict) -> dict:
    """
    Enriches every active slot in `state['slots']` with real latest `ltp`, `peak_price`,
    `peak_gain`, `pnl_pct`, and `day_change_pct` so no held symbol ever gets stuck at 0.00%.
    """
    if not isinstance(state, dict) or not isinstance(state.get("slots"), list):
        return state

    active_syms = [
        s.get("symbol")
        for s in state["slots"]
        if isinstance(s, dict) and s.get("symbol")
    ]
    index_syms = [
        "NSE:NIFTY50-INDEX",
        "NSE:NIFTYBANK-INDEX",
        "NSE:INDIAVIX-INDEX",
        "NSE:NIFTYIT-INDEX",
        "NSE:FINNIFTY-INDEX",
        "NSE:MIDCPNIFTY-INDEX",
    ]
    live_quotes = dict(state.get("live_quotes", {}) if isinstance(state.get("live_quotes"), dict) else {})
    # Only call Fyers REST quotes if any active symbol/index is missing or stale (> 12s old)
    now_dt = datetime.now()
    needs_rest_quotes = []
    for sym_chk in active_syms + index_syms:
        q_chk = live_quotes.get(sym_chk)
        if not q_chk or not q_chk.get("ltp"):
            needs_rest_quotes.append(sym_chk)
        else:
            upd = q_chk.get("updated_at")
            if upd:
                try:
                    age_sec = (now_dt - datetime.fromisoformat(str(upd))).total_seconds()
                    if age_sec > 12.0:
                        needs_rest_quotes.append(sym_chk)
                except Exception:
                    needs_rest_quotes.append(sym_chk)
            else:
                needs_rest_quotes.append(sym_chk)

    if needs_rest_quotes:
        fyers_quotes = fetch_fyers_live_quotes(needs_rest_quotes)
        if fyers_quotes:
            for k, v in fyers_quotes.items():
                if k in needs_rest_quotes or k not in live_quotes:
                    live_quotes[k] = v
    state["live_quotes"] = live_quotes

    invested_val = 0.0
    open_day_pnl = 0.0
    today_str = now_dt.strftime("%Y-%m-%d")
    for s in state["slots"]:
        if not isinstance(s, dict):
            continue
        sym = s.get("symbol")
        if not sym:
            s["pnl_pct"] = 0.0
            s["day_change_pct"] = 0.0
            s["day_pnl"] = 0.0
            continue
        entry_px = float(s.get("entry_price") or 0.0)
        if entry_px <= 0:
            continue

        m = _get_symbol_parquet_metrics(sym, s.get("entry_date"), entry_px)
        q_bar = live_quotes.get(sym, {})
        raw_ltp = float(q_bar.get("ltp") or s.get("ltp") or m.get("latest_close") or entry_px)
        ltp = raw_ltp if raw_ltp > 0 else entry_px

        peak_px = max(
            float(s.get("peak_price") or entry_px),
            float(q_bar.get("high_price") or entry_px),
            ltp,
            entry_px,
        )
        peak_gain = (peak_px - entry_px) / entry_px if entry_px > 0 else 0.0
        pnl_pct = ((ltp - entry_px) / entry_px * 100.0) if entry_px > 0 else 0.0

        # Determine prior session close reference for accurate Day P&L (INR & %)
        shares = float(s.get("current_shares") or 0)
        if str(s.get("entry_date") or "") == today_str:
            day_ref_px = entry_px
        elif float(q_bar.get("prev_close_price") or 0) > 0:
            day_ref_px = float(q_bar["prev_close_price"])
        elif m.get("last_date") and str(m["last_date"]) < today_str and float(m.get("latest_close") or 0) > 0:
            day_ref_px = float(m["latest_close"])
        elif float(m.get("prev_close") or 0) > 0:
            day_ref_px = float(m["prev_close"])
        else:
            day_ref_px = entry_px

        slot_day_pnl = (ltp - day_ref_px) * shares
        if q_bar.get("chp") is not None and abs(float(q_bar.get("chp") or 0)) >= 0.01 and str(s.get("entry_date") or "") != today_str:
            day_chg = float(q_bar["chp"])
        elif day_ref_px > 0:
            day_chg = (ltp - day_ref_px) / day_ref_px * 100.0
        else:
            day_chg = float(m.get("day_chg_pct", 0.0))

        s["ltp"] = round(ltp, 2)
        s["prev_close"] = round(day_ref_px, 2)
        s["peak_price"] = round(peak_px, 2)
        s["peak_gain"] = round(peak_gain, 4)
        s["pnl_pct"] = round(pnl_pct, 2)
        s["day_change_pct"] = round(day_chg, 2)
        s["day_pnl"] = round(slot_day_pnl, 2)

        invested_val += shares * s["ltp"]
        open_day_pnl += slot_day_pnl

    cash_bal = float(state.get("cash_balance") or 0.0)
    if invested_val > 0:
        state["portfolio_value"] = round(cash_bal + invested_val, 2)
    state["open_day_pnl"] = round(open_day_pnl, 2)

    try:
        from utility.paper_trade.macro_regime import evaluate_live_macro_regime
        state["macro_regime"] = evaluate_live_macro_regime(fetch_live_quotes=False)
    except Exception:
        pass

    return state


def get_market_indices(state: dict = None) -> list:
    """
    Returns live / latest NSE benchmark indices for the top LIVE TICK tape:
    NIFTY 50, NASDAQ 100, BANK NIFTY, INDIA VIX, NIFTY IT, FINNIFTY, NIFTY MIDCAP.
    Uses live Fyers quotes from `state['live_quotes']` when available.
    """
    live_quotes = (state or {}).get("live_quotes", {}) if isinstance((state or {}).get("live_quotes"), dict) else {}
    nifty_m = _get_symbol_parquet_metrics("NSE:NIFTY50-INDEX", entry_price=25800.0)
    nifty_default_px = nifty_m["latest_close"] if nifty_m["latest_close"] > 1000 else 25800.0
    nifty_default_chg = nifty_m["day_chg_pct"] if abs(nifty_m["day_chg_pct"]) >= 0.01 else 0.0

    ndx_m = _get_symbol_parquet_metrics("NASDAQ:NDX-INDEX", entry_price=26726.39)
    ndx_default_px = ndx_m["latest_close"] if ndx_m["latest_close"] > 1000 else 26726.39
    ndx_default_chg = ndx_m["day_chg_pct"] if abs(ndx_m["day_chg_pct"]) >= 0.01 else 0.0

    defaults = [
        ("NIFTY 50", "NSE:NIFTY50-INDEX", nifty_default_px, nifty_default_chg),
        ("NASDAQ 100", "NASDAQ:NDX-INDEX", ndx_default_px, ndx_default_chg),
        ("BANK NIFTY", "NSE:NIFTYBANK-INDEX", 64000.0, 0.0),
        ("INDIA VIX", "NSE:INDIAVIX-INDEX", 15.5, 0.0),
        ("NIFTY IT", "NSE:NIFTYIT-INDEX", 33000.0, 0.0),
        ("FINNIFTY", "NSE:FINNIFTY-INDEX", 28800.0, 0.0),
        ("MIDCAP 100", "NSE:MIDCPNIFTY-INDEX", 14500.0, 0.0),
    ]

    result = []
    for label, f_sym, def_px, def_chg in defaults:
        q = live_quotes.get(f_sym, {})
        px = float(q.get("ltp") or def_px)
        prev_c = float(q.get("prev_close_price") or q.get("open_price") or 0.0)
        chp = float(q.get("chp") or 0.0)
        if abs(chp) >= 0.01:
            chg = chp
        elif prev_c > 0 and abs(px - prev_c) >= 0.01:
            chg = (px - prev_c) / prev_c * 100.0
        else:
            chg = def_chg
        result.append({
            "symbol": label,
            "fyers_symbol": f_sym,
            "price": round(px, 2),
            "change_pct": round(chg, 2),
            "up": chg >= 0,
            "is_index": True,
        })
    return result


def load_active_symbol_charts(state: dict) -> dict:
    charts = {}
    slots = state.get("slots", []) if isinstance(state, dict) else []
    live_quotes = state.get("live_quotes", {}) if isinstance(state, dict) and isinstance(state.get("live_quotes"), dict) else {}
    for s in slots:
        sym = s.get("symbol") if isinstance(s, dict) else None
        if sym:
            series = build_1h_chart_series(sym, live_bar=live_quotes.get(sym), slot_info=s)
            if series:
                charts[sym] = series
    return charts


def load_json_safe(filepath, default=None):
    if os.path.exists(filepath):
        for attempt in range(3):
            try:
                with open(filepath, "r") as f:
                    content = f.read().strip()
                if not content:
                    return default or {}
                data = json.loads(content)
                if filepath in (STATE_PATH, STATE_ACC1_PATH, STATE_ACC2_PATH):
                    return enrich_portfolio_state(data)
                return data
            except json.JSONDecodeError:
                time_mod.sleep(0.05)
            except Exception as e:
                print(f"Error reading {filepath}: {e}")
                break
    return default or {}


def load_equity_curve(filepath=None):
    target = filepath if (filepath and os.path.exists(filepath)) else EQUITY_CURVE_PATH
    if os.path.exists(target):
        try:
            df = pd.read_csv(target)
            df = df.fillna(0.0)
            df["Portfolio"] = df["Portfolio"].round(2)
            df["Peak"] = df["Portfolio"].cummax()
            df["Drawdown_Pct"] = (((df["Portfolio"] - df["Peak"]) / df["Peak"]) * 100).round(2)
            return df[["Date", "Portfolio", "Drawdown_Pct", "Strategy_Normalized"]].to_dict(orient="records")
        except Exception as e:
            print(f"Error loading equity curve ({target}): {e}")
    return []


def load_recent_orders(limit=50, filepath=None):
    target = filepath if (filepath and os.path.exists(filepath)) else ORDERS_LOG_PATH
    if os.path.exists(target):
        try:
            df = pd.read_csv(target)
            df = df.fillna("")

            # Enrich missing PnL / PnL% by cross-referencing corresponding trades log
            if "pnl" not in df.columns or df["pnl"].isin(["", None]).any():
                trades_target = target.replace("paper_orders_log", "paper_trades_log")
                if os.path.exists(trades_target):
                    try:
                        tdf = pd.read_csv(trades_target)
                        if not tdf.empty and "net_pnl" in tdf.columns:
                            if "pnl" not in df.columns:
                                df["pnl"] = ""
                            if "pnl_pct" not in df.columns:
                                df["pnl_pct"] = ""
                            sell_indices = df[~df["action"].astype(str).str.contains("BUY")].index
                            for i, s_idx in enumerate(sell_indices):
                                if i < len(tdf):
                                    t_row = tdf.iloc[i]
                                    if df.at[s_idx, "pnl"] in ("", None):
                                        df.at[s_idx, "pnl"] = round(float(t_row.get("net_pnl", 0.0)), 2)
                                    if df.at[s_idx, "pnl_pct"] in ("", None):
                                        df.at[s_idx, "pnl_pct"] = round(float(t_row.get("net_return_pct", 0.0)), 2)
                    except Exception as te:
                        print(f"Error enriching orders with trades: {te}")

            return df.tail(limit).iloc[::-1].to_dict(orient="records")
        except Exception as e:
            print(f"Error loading orders ({target}): {e}")
    return []


def load_recent_trades(limit=50, filepath=None):
    target = filepath if (filepath and os.path.exists(filepath)) else TRADES_LOG_PATH
    if os.path.exists(target):
        try:
            df = pd.read_csv(target)
            df = df.fillna(0.0)
            return df.tail(limit).iloc[::-1].to_dict(orient="records")
        except Exception as e:
            print(f"Error loading trades ({target}): {e}")
    return []


def load_daily_summary(filepath=None):
    target = filepath if (filepath and os.path.exists(filepath)) else SUMMARY_PATH
    if os.path.exists(target):
        try:
            df = pd.read_csv(target)
            df = df.fillna(0.0)
            return df.to_dict(orient="records")
        except Exception as e:
            print(f"Error loading daily summary ({target}): {e}")
    return []


def load_dual_summary(filepath=DUAL_SUMMARY_PATH):
    if os.path.exists(filepath):
        try:
            df = pd.read_csv(filepath)
            df = df.fillna("")
            return df.to_dict(orient="records")
        except Exception as e:
            print(f"Error loading dual summary: {e}")
    return []


def load_live_tft_candidates(acc_id: int, limit: int = 10) -> list:
    """Loads latest real multi-quantile TFT live inference candidates for Account 1 (5Y) or Account 2 (10Y)."""
    now_ts = datetime.now().timestamp()
    cached = _tft_candidates_cache["data"].get(acc_id)
    if cached and (now_ts - _tft_candidates_cache["ts"] < 30.0):
        return cached

    cache_fname = (
        "tft_live_inference_10y_latest.parquet"
        if acc_id == 2
        else "tft_live_inference_5y_latest.parquet"
    )
    fp = os.path.join(BASE_DIR, "Data", "cache", cache_fname)
    out = []
    if os.path.exists(fp):
        try:
            df = pd.read_parquet(fp)
            if not df.empty and "p50_returns_predicted" in df.columns:
                df = df.sort_values("p50_returns_predicted", ascending=False).head(limit)
                for rank_idx, (_, r) in enumerate(df.iterrows(), start=1):
                    p10 = float(r.get("p10", 0.0) or 0.0)
                    p50 = float(r.get("p50_returns_predicted", 0.0) or 0.0)
                    p90 = float(r.get("p90", 0.0) or 0.0)
                    skew = float(r.get("upside_skew", p90 / max(abs(p10), 1e-4)) or 0.0)
                    spread = max(p90 - p10, 1e-4)
                    conviction = round(p50 / spread, 4)
                    dt_val = str(r.get("date", ""))[:10]
                    out.append({
                        "symbol": str(r.get("symbol", "")),
                        "as_of_date": dt_val,
                        "p10_bearish": round(p10, 4),
                        "p50_median_alpha": round(p50, 4),
                        "p90_bullish_breakout": round(p90, 4),
                        "upside_skew": round(skew, 2),
                        "conviction_score": conviction,
                        "directional_loss": round(abs(p10), 4),
                        "decile_rank": max(1, 11 - rank_idx),
                    })
        except Exception as e:
            print(f"Error loading live TFT candidates ({fp}): {e}")
    _tft_candidates_cache["ts"] = now_ts
    _tft_candidates_cache["data"][acc_id] = out
    return out


def build_account_bundle(acc_id: int) -> dict:
    if acc_id == 2:
        s_file = STATE_ACC2_PATH if os.path.exists(STATE_ACC2_PATH) else STATE_PATH
        o_file = ORDERS_ACC2_PATH if os.path.exists(ORDERS_ACC2_PATH) else ORDERS_LOG_PATH
        t_file = TRADES_ACC2_PATH if os.path.exists(TRADES_ACC2_PATH) else TRADES_LOG_PATH
        d_file = SUMMARY_ACC2_PATH if os.path.exists(SUMMARY_ACC2_PATH) else SUMMARY_PATH
        eq_file = EQUITY_CURVE_ACC2_PATH if os.path.exists(EQUITY_CURVE_ACC2_PATH) else EQUITY_CURVE_PATH
        title = "Account 2: 10Y National Model"
        model_name = "10Y National Model (Aug 2017 - Oct 2026, 38 Folds)"
        gating_name = "Option A Gate + Decile Hurdle (p50 >= 0.035)"
    else:
        s_file = STATE_ACC1_PATH if os.path.exists(STATE_ACC1_PATH) else STATE_PATH
        o_file = ORDERS_ACC1_PATH if os.path.exists(ORDERS_ACC1_PATH) else ORDERS_LOG_PATH
        t_file = TRADES_ACC1_PATH if os.path.exists(TRADES_ACC1_PATH) else TRADES_LOG_PATH
        d_file = SUMMARY_ACC1_PATH if os.path.exists(SUMMARY_ACC1_PATH) else SUMMARY_PATH
        eq_file = EQUITY_CURVE_ACC1_PATH if os.path.exists(EQUITY_CURVE_ACC1_PATH) else EQUITY_CURVE_PATH
        title = "Account 1: 5Y Champion Model"
        model_name = "5Y Champion Model (May 2020 - Oct 2025, 15 Folds)"
        gating_name = "Option A Gate + Skew >= 1.25 + p50 > 0.0"

    state = load_json_safe(s_file)
    daily_sum = load_daily_summary(d_file)
    orders_recent = load_recent_orders(limit=80, filepath=o_file)
    trades_recent = load_recent_trades(limit=80, filepath=t_file)

    pv_now = float(state.get("portfolio_value", 1000000.0))
    today_str = datetime.now().strftime("%Y-%m-%d")
    live_quotes = state.get("live_quotes") or {}
    closed_today_pnl = 0.0
    for t in trades_recent:
        if str(t.get("exit_date") or "") != today_str:
            continue
        if str(t.get("entry_date") or "") == today_str:
            closed_today_pnl += float(t.get("net_pnl") or 0.0)
        else:
            sym = str(t.get("symbol") or "")
            shares = float(t.get("shares") or 0.0)
            exit_px = float(t.get("exit_price") or 0.0)
            entry_px = float(t.get("entry_price") or 0.0)
            prev_close = float((live_quotes.get(sym) or {}).get("prev_close_price") or 0.0)
            if prev_close <= 0 and sym:
                m = _get_symbol_parquet_metrics(sym, t.get("entry_date"), entry_px)
                if m.get("last_date") and str(m["last_date"]) < today_str and float(m.get("latest_close") or 0.0) > 0:
                    prev_close = float(m["latest_close"])
                elif float(m.get("prev_close") or 0.0) > 0:
                    prev_close = float(m["prev_close"])
            if prev_close > 0 and exit_px > 0 and shares > 0:
                exit_comm = float(t.get("total_commission") or 0.0) * 0.5
                closed_today_pnl += (exit_px - prev_close) * shares - exit_comm
    open_day_pnl = float(state.get("open_day_pnl") or 0.0)
    total_day_pnl = round(open_day_pnl + closed_today_pnl, 2)
    prev_pv = pv_now - total_day_pnl
    day_pnl_pct = round((total_day_pnl / prev_pv * 100.0) if prev_pv > 0 else 0.0, 2)

    return {
        "account_id": acc_id,
        "title": title,
        "model_name": model_name,
        "gating_name": gating_name,
        "portfolio": state,
        "portfolio_value": pv_now,
        "cash_balance": state.get("cash_balance", 1000000.0),
        "day_pnl": total_day_pnl,
        "day_pnl_pct": day_pnl_pct,
        "slots": state.get("slots", []),
        "pending_mc_entries": state.get("pending_mc_entries", []),
        "capital_alerts": state.get("capital_alerts", []),
        "last_live_data_ts": state.get("last_live_data_ts"),
        "include_smallcaps": _read_include_smallcaps(),
        "symbol_charts": load_active_symbol_charts(state),
        "quarantine": state.get("quarantine", {}),
        "daily_summary": daily_sum,
        "orders": orders_recent,
        "trades": trades_recent,
        "equity_curve": load_equity_curve(eq_file),
        "tft_candidates": load_live_tft_candidates(acc_id, limit=10),
    }


# --- REST Handlers ---
async def handle_equity_curve(request):
    acc = request.query.get("account", "1")
    eq_file = EQUITY_CURVE_ACC2_PATH if acc == "2" and os.path.exists(EQUITY_CURVE_ACC2_PATH) else EQUITY_CURVE_ACC1_PATH
    data = load_equity_curve(filepath=eq_file)
    return web.json_response(data, headers={"Access-Control-Allow-Origin": "*"})


async def handle_state(request):
    acc_param = request.query.get("account", "1")
    acc_id = 2 if acc_param == "2" else 1
    target_state_file = STATE_ACC2_PATH if acc_id == 2 and os.path.exists(STATE_ACC2_PATH) else (
        STATE_ACC1_PATH if os.path.exists(STATE_ACC1_PATH) else STATE_PATH
    )
    state = load_json_safe(target_state_file)
    charts = load_active_symbol_charts(state)
    return web.json_response(
        {
            "portfolio": state,
            "symbol_charts": charts,
            "market_indices": get_market_indices(state),
            "account_1": build_account_bundle(1),
            "account_2": build_account_bundle(2),
            "dual_comparison": load_dual_summary(),
        },
        headers={"Access-Control-Allow-Origin": "*"},
    )


async def handle_account_1(request):
    data = build_account_bundle(1)
    return web.json_response(data, headers={"Access-Control-Allow-Origin": "*"})


async def handle_account_2(request):
    data = build_account_bundle(2)
    return web.json_response(data, headers={"Access-Control-Allow-Origin": "*"})


async def handle_dual_summary(request):
    paper_dual = load_dual_summary(PAPER_DUAL_DAILY_PATH) if os.path.exists(PAPER_DUAL_DAILY_PATH) else []
    data = {
        "dual_comparison": load_dual_summary(),
        "paper_dual_daily": paper_dual,
        "account_1": build_account_bundle(1),
        "account_2": build_account_bundle(2),
    }
    return web.json_response(data, headers={"Access-Control-Allow-Origin": "*"})


async def handle_symbol_chart(request):
    sym = request.query.get("symbol", "").strip()
    state1 = load_json_safe(STATE_ACC1_PATH if os.path.exists(STATE_ACC1_PATH) else STATE_PATH)
    state2 = load_json_safe(STATE_ACC2_PATH) if os.path.exists(STATE_ACC2_PATH) else {}

    live_quotes = {}
    if isinstance(state2, dict) and "live_quotes" in state2 and isinstance(state2["live_quotes"], dict):
        live_quotes.update(state2["live_quotes"])
    if isinstance(state1, dict) and "live_quotes" in state1 and isinstance(state1["live_quotes"], dict):
        live_quotes.update(state1["live_quotes"])

    all_slots = (state1.get("slots", []) if isinstance(state1, dict) else []) + (
        state2.get("slots", []) if isinstance(state2, dict) else []
    )
    slot_info = next((s for s in all_slots if isinstance(s, dict) and s.get("symbol") == sym), None)

    if not sym and slot_info:
        sym = slot_info.get("symbol")
    if not sym:
        sym = next((s["symbol"] for s in all_slots if isinstance(s, dict) and s.get("symbol")), "NSE:PFOCUS-EQ")
        slot_info = next((s for s in all_slots if isinstance(s, dict) and s.get("symbol") == sym), None)

    series = build_1h_chart_series(sym, live_bar=live_quotes.get(sym), slot_info=slot_info)
    return web.json_response(
        {"symbol": sym, "series": series},
        headers={"Access-Control-Allow-Origin": "*"},
    )


async def handle_orders(request):
    acc = request.query.get("account", "1")
    o_file = ORDERS_ACC2_PATH if acc == "2" and os.path.exists(ORDERS_ACC2_PATH) else ORDERS_ACC1_PATH
    orders = load_recent_orders(limit=50, filepath=o_file)
    return web.json_response(orders, headers={"Access-Control-Allow-Origin": "*"})


async def handle_trades(request):
    acc = request.query.get("account", "1")
    t_file = TRADES_ACC2_PATH if acc == "2" and os.path.exists(TRADES_ACC2_PATH) else TRADES_ACC1_PATH
    trades = load_recent_trades(limit=50, filepath=t_file)
    return web.json_response(trades, headers={"Access-Control-Allow-Origin": "*"})


async def handle_daily_summary(request):
    acc = request.query.get("account", "1")
    d_file = SUMMARY_ACC2_PATH if acc == "2" and os.path.exists(SUMMARY_ACC2_PATH) else SUMMARY_ACC1_PATH
    summary = load_daily_summary(filepath=d_file)
    return web.json_response(summary, headers={"Access-Control-Allow-Origin": "*"})


# --- WebSocket Handler ---
async def websocket_handler(request):
    ws = web.WebSocketResponse(heartbeat=25.0)
    try:
        await ws.prepare(request)
    except (ConnectionResetError, aiohttp.ClientConnectionError, aiohttp.ClientError, asyncio.CancelledError):
        return ws
    except Exception as e:
        print(f"WebSocket prepare error: {e}")
        return ws

    clients.add(ws)
    print(f"[{datetime.now().strftime('%H:%M:%S')}] Client connected to SequenceAlpha WebSocket")

    try:
        acc1_bundle = build_account_bundle(1)
        acc2_bundle = build_account_bundle(2)
        dual_comp = load_dual_summary()
        state_acc1 = acc1_bundle["portfolio"]

        init_payload = {
            "type": "INIT_STATE",
            "timestamp": datetime.now().isoformat(),
            # Legacy default (Account 1 5Y Champion)
            "portfolio": state_acc1,
            "symbol_charts": {**acc1_bundle.get("symbol_charts", {}), **acc2_bundle.get("symbol_charts", {})},
            "market_indices": get_market_indices(state_acc1),
            "daily_summary": acc1_bundle["daily_summary"],
            "orders": acc1_bundle["orders"],
            "trades": acc1_bundle["trades"],
            "equity_points_count": len(load_equity_curve()),
            # Dual-Account payload extensions
            "account_1": acc1_bundle,
            "account_2": acc2_bundle,
            "dual_comparison": dual_comp,
        }
        if not ws.closed:
            await ws.send_str(json.dumps(init_payload))

        async for msg in ws:
            if msg.type == aiohttp.WSMsgType.TEXT:
                try:
                    data = json.loads(msg.data)
                    cmd = data.get("command", "")
                    print(f"Received client command: {cmd}")
                    if not ws.closed:
                        await ws.send_str(json.dumps({"type": "CMD_ACK", "status": "RECEIVED", "command": cmd}))
                except Exception:
                    pass
            elif msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING, aiohttp.WSMsgType.CLOSED):
                break
            elif msg.type == aiohttp.WSMsgType.ERROR:
                print(f"WebSocket closed with exception: {ws.exception()}")
                break
    except (ConnectionResetError, aiohttp.ClientConnectionError, aiohttp.ClientError, asyncio.CancelledError):
        pass
    except Exception as e:
        print(f"WebSocket handler error: {e}")
    finally:
        clients.discard(ws)
        print(f"[{datetime.now().strftime('%H:%M:%S')}] Client disconnected from WebSocket")

    return ws


# --- Background Broadcast Task ---
def _build_tick_payload_sync() -> str:
    acc1 = build_account_bundle(1)
    acc2 = build_account_bundle(2)
    state_default = acc1["portfolio"]
    payload = {
        "type": "TICK_UPDATE",
        "timestamp": datetime.now().strftime("%H:%M:%S IST"),
        # Default top-level
        "portfolio_value": state_default.get("portfolio_value", 1000000.0),
        "cash_balance": state_default.get("cash_balance", 1000000.0),
        "slots": state_default.get("slots", []),
        "symbol_charts": {**acc1.get("symbol_charts", {}), **acc2.get("symbol_charts", {})},
        "quarantine": state_default.get("quarantine", {}),
        "market_indices": get_market_indices(state_default),
        "daily_summary": acc1["daily_summary"],
        "orders": acc1["orders"],
        "trades": acc1["trades"],
        # Dual accounts live streams
        "account_1": acc1,
        "account_2": acc2,
    }
    return json.dumps(payload).replace(": NaN", ": null").replace(": Infinity", ": null")


async def periodic_state_broadcaster(app):
    while True:
        await asyncio.sleep(1.5)
        if not clients:
            continue
        try:
            msg = await asyncio.to_thread(_build_tick_payload_sync)
            for ws in list(clients):
                if not ws.closed:
                    try:
                        await ws.send_str(msg)
                    except (ConnectionResetError, aiohttp.ClientConnectionError, aiohttp.ClientError, asyncio.CancelledError):
                        clients.discard(ws)
                    except Exception:
                        clients.discard(ws)
                else:
                    clients.discard(ws)
        except Exception as e:
            print(f"[Broadcaster Error] Recovering on next tick: {e}")


async def handle_tft_candidates(request):
    acc = request.query.get("account", "1")
    acc_id = 2 if acc == "2" else 1
    data = await asyncio.to_thread(load_live_tft_candidates, acc_id, 15)
    return web.json_response(data, headers={"Access-Control-Allow-Origin": "*"})


async def handle_universe_search(request):
    q = request.query.get("q", "")
    limit = min(100, max(1, int(request.query.get("limit", "30") or "30")))
    data = await asyncio.to_thread(search_universe, q, limit)
    return web.json_response(data, headers={"Access-Control-Allow-Origin": "*"})


async def handle_symbol_analysis(request):
    sym = request.query.get("symbol", "").strip()
    acc_id = 2 if request.query.get("account", "1") == "2" else 1
    mode = request.query.get("mode", "live").strip().lower()

    def _run():
        s_file = STATE_ACC2_PATH if acc_id == 2 and os.path.exists(STATE_ACC2_PATH) else (
            STATE_ACC1_PATH if os.path.exists(STATE_ACC1_PATH) else STATE_PATH
        )
        o_file = ORDERS_ACC2_PATH if acc_id == 2 and os.path.exists(ORDERS_ACC2_PATH) else ORDERS_ACC1_PATH
        t_file = TRADES_ACC2_PATH if acc_id == 2 and os.path.exists(TRADES_ACC2_PATH) else TRADES_ACC1_PATH
        st = load_json_safe(s_file)
        target_sym = sym
        if not target_sym:
            slots = st.get("slots", []) if isinstance(st, dict) else []
            target_sym = next((s["symbol"] for s in slots if isinstance(s, dict) and s.get("symbol")), "NSE:360ONE-EQ")

        intra_series = []
        if mode != "daily_only":
            slots = st.get("slots", []) if isinstance(st, dict) else []
            slot_info = next((s for s in slots if isinstance(s, dict) and s.get("symbol") == target_sym), None)
            lq = (st.get("live_quotes", {}) if isinstance(st, dict) else {}).get(target_sym)
            intra_series = build_1h_chart_series(target_sym, days=60, live_bar=lq, slot_info=slot_info)

        orders = load_recent_orders(limit=50, filepath=o_file) if mode != "daily_only" else []
        trades = load_recent_trades(limit=50, filepath=t_file) if mode != "daily_only" else []
        return build_symbol_analysis(
            symbol=target_sym,
            acc_id=acc_id,
            mode=mode,
            state_dict=st,
            intraday_chart_series=intra_series,
            orders_list=orders,
            trades_list=trades,
        )

    data = await asyncio.to_thread(_run)
    return web.json_response(data, headers={"Access-Control-Allow-Origin": "*"})


async def handle_candidates_funnel(request):
    acc_id = 2 if request.query.get("account", "1") == "2" else 1

    def _run():
        s_file = STATE_ACC2_PATH if acc_id == 2 and os.path.exists(STATE_ACC2_PATH) else (
            STATE_ACC1_PATH if os.path.exists(STATE_ACC1_PATH) else STATE_PATH
        )
        st = load_json_safe(s_file)
        return build_candidates_funnel(acc_id=acc_id, state_dict=st, limit=25)

    data = await asyncio.to_thread(_run)
    return web.json_response(data, headers={"Access-Control-Allow-Origin": "*"})


async def handle_action_logs(request):
    def _run():
        b1 = build_account_bundle(1)
        b2 = build_account_bundle(2)
        return build_action_logs_and_diagnostics(b1, b2, ws_clients_count=len(clients))

    data = await asyncio.to_thread(_run)
    return web.json_response(data, headers={"Access-Control-Allow-Origin": "*"})


UNIVERSE_SETTINGS_PATH = os.path.join(BASE_DIR, "Data", "cache", "universe_settings.json")


def _read_include_smallcaps() -> bool:
    if os.path.isfile(UNIVERSE_SETTINGS_PATH):
        try:
            with open(UNIVERSE_SETTINGS_PATH, "r") as f:
                return bool(json.load(f).get("include_smallcaps", False))
        except Exception:
            pass
    return False


async def handle_universe_toggle(request):
    headers = {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "POST, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type",
    }
    if request.method == "OPTIONS":
        return web.Response(status=204, headers=headers)
    try:
        body = await request.json()
    except Exception:
        body = {}
    include_sc = bool(body.get("include_smallcaps", False))
    try:
        os.makedirs(os.path.dirname(UNIVERSE_SETTINGS_PATH), exist_ok=True)
        tmp = f"{UNIVERSE_SETTINGS_PATH}.tmp"
        with open(tmp, "w") as f:
            json.dump({"include_smallcaps": include_sc, "updated_at": datetime.now().isoformat()}, f, indent=2)
        os.replace(tmp, UNIVERSE_SETTINGS_PATH)
        return web.json_response({"ok": True, "include_smallcaps": include_sc}, headers=headers)
    except Exception as e:
        return web.json_response({"ok": False, "error": str(e)}, status=500, headers=headers)


async def init_app():
    app = web.Application()
    app.router.add_get("/ws", websocket_handler)
    app.router.add_get("/api/equity-curve", handle_equity_curve)
    app.router.add_get("/api/state", handle_state)
    app.router.add_get("/api/account/1", handle_account_1)
    app.router.add_get("/api/account/2", handle_account_2)
    app.router.add_get("/api/dual-summary", handle_dual_summary)
    app.router.add_get("/api/symbol-chart", handle_symbol_chart)
    app.router.add_get("/api/orders", handle_orders)
    app.router.add_get("/api/trades", handle_trades)
    app.router.add_get("/api/daily-summary", handle_daily_summary)
    app.router.add_get("/api/tft-candidates", handle_tft_candidates)
    app.router.add_get("/api/universe-search", handle_universe_search)
    app.router.add_get("/api/symbol-analysis", handle_symbol_analysis)
    app.router.add_get("/api/candidates-funnel", handle_candidates_funnel)
    app.router.add_get("/api/action-logs", handle_action_logs)
    app.router.add_post("/api/settings/universe", handle_universe_toggle)
    app.router.add_options("/api/settings/universe", handle_universe_toggle)

    asyncio.create_task(periodic_state_broadcaster(app))
    return app


def _ensure_port_available(port: int):
    """
    Checks if the designated port is already occupied and terminates the stale process
    so the new dashboard server can bind cleanly without raising OSError [Errno 48].
    """
    try:
        import subprocess
        out = subprocess.check_output(["lsof", "-t", f"-i:{port}"], text=True).strip()
        if out:
            pids = [int(p) for p in out.split() if p]
            current_pid = os.getpid()
            for pid in pids:
                if pid != current_pid:
                    print(f"[Port Guard] Port {port} occupied by PID {pid}. Terminating old instance...")
                    try:
                        os.kill(pid, 15)
                        time_mod.sleep(0.5)
                        try:
                            os.kill(pid, 0)
                            os.kill(pid, 9)
                        except OSError:
                            pass
                    except OSError:
                        pass
            time_mod.sleep(0.5)
    except Exception:
        pass


if __name__ == "__main__":
    _ensure_port_available(PORT)
    print("=====================================================")
    print("SequenceAlpha Real-Time Dashboard Server Starting")
    print(f"WebSocket URL : ws://localhost:{PORT}/ws")
    print(f"REST Endpoints: http://localhost:{PORT}/api/equity-curve")
    print(f"                http://localhost:{PORT}/api/state")
    print(f"                http://localhost:{PORT}/api/account/1")
    print(f"                http://localhost:{PORT}/api/account/2")
    print(f"                http://localhost:{PORT}/api/dual-summary")
    print(f"                http://localhost:{PORT}/api/symbol-chart?symbol=NSE:WELCORP-EQ")
    print(f"                http://localhost:{PORT}/api/orders")
    print(f"                http://localhost:{PORT}/api/trades")
    print(f"                http://localhost:{PORT}/api/daily-summary")
    print("=====================================================")
    web.run_app(init_app(), port=PORT)
