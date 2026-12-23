"""
Live Monte Carlo Entry & Exit Evaluation Engine for SequenceAlpha Paper Trading.

Bridges `entry-exit-model/monte_carlo.py` and `entry-exit-model/live_market_intraday_features.py`
into the live paper-trading loop:
- Stage-1 Entry MC (09:15 - 10:45 IST, 5-minute bars):
  Evaluates every shortlisted stock in `pending_mc_entries` using `simulate_wait_price`
  (N=5,000, alpha=0.10 upside CVaR, W=0.50). Only executes a fill when:
    1) Streak confirmation: P_t <= P_wait for 2 consecutive 5-min bars, OR
    2) Momentum + RVOL confirmation: P_t <= P_wait and P_t > VWAP and vol_surge_ratio >= 1.5, OR
    3) Deadline: 10:45 IST hard deadline hit (m == 0).
  P&L starts strictly from the morning MC fill price, never the prior afternoon shortlist price.

- Stage-2 Exit MC (daily afternoon check before EOD rollover):
  Evaluates held positions (1 <= holding_bar < expiry_bar) using `simulate_exit_price`
  (N=5,000, alpha=0.25 downside CVaR, W=0.10) with TFT p10/p50/p90 drift & implied vol.
  Books early profit when LTP >= P_wait and the position is net positive (> +0.5%).
"""

from __future__ import annotations

import math
import os
import sys
from datetime import datetime, time
from typing import Any, Callable, Dict, List, Optional

import numpy as np
import pandas as pd

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ENTRY_EXIT_DIR = os.path.join(BASE_DIR, "entry-exit-model")
for _p in (BASE_DIR, ENTRY_EXIT_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from live_market_intraday_features import (
    BARS_PER_DAY,
    _predicted_implied_daily_volatility,
    _prediction_daily_drift,
    build_live_intraday_features,
)
from monte_carlo import simulate_exit_price, simulate_wait_price
from premarket_intraday_features import load_data as load_intraday_parquet


def _resolve_intraday_stem(symbol: str) -> Optional[str]:
    clean = symbol.strip().upper()
    if ":" not in clean:
        clean = f"NSE:{clean}"
    base = clean.replace(":", "_")
    cands = [base]
    if base.endswith("-BE"):
        cands.append(base[:-3] + "-EQ")
    elif base.endswith("-EQ"):
        cands.append(base[:-3] + "-BE")

    from Data.historical_data.paths import HISTORICAL_INTRADAY_DATA_PATH

    for stem in cands:
        if os.path.isfile(os.path.join(HISTORICAL_INTRADAY_DATA_PATH, f"{stem}.parquet")):
            return stem
    return None


def _compute_live_entry_inputs(
    symbol: str,
    current_price: float,
    tft_p50: float,
    volatility_20d: float,
    live_5m_df: Optional[pd.DataFrame] = None,
) -> Dict[str, float]:
    """
    Computes (mu_5m, sigma_5m, vwap, vol_surge_ratio, day_open) for the current 5-min bar.
    Uses live 5-min intraday features when available, falling back cleanly to TFT daily drift
    and scaled 20D volatility if historical 5-min parquet bars are absent for the symbol.
    """
    # Conservative fallback derived directly from daily TFT p50 & 20D volatility
    daily_drift = float(_prediction_daily_drift(tft_p50))
    mu_fallback = daily_drift / float(BARS_PER_DAY)
    sigma_fallback = max(float(volatility_20d) / math.sqrt(float(BARS_PER_DAY)), 0.0005)
    fallback = {
        "mu_5m": mu_fallback,
        "sigma_5m": sigma_fallback,
        "vwap": current_price,
        "vol_surge_ratio": 1.0,
        "day_open": current_price,
        "has_intraday_data": False,
    }

    hist_df = None
    stem = _resolve_intraday_stem(symbol)
    if stem is not None:
        raw_5m = load_intraday_parquet(stem)
        if raw_5m is not None and not raw_5m.empty:
            cutoff = raw_5m.index[-1] - pd.Timedelta(days=35)
            hist_df = raw_5m[raw_5m.index >= cutoff].copy()

    combined = None
    if live_5m_df is not None and not live_5m_df.empty:
        live_copy = live_5m_df.copy()
        if hist_df is not None and not hist_df.empty:
            combined = pd.concat([hist_df, live_copy])
            combined = combined[~combined.index.duplicated(keep="last")].sort_index()
        else:
            combined = live_copy.sort_index()
    elif hist_df is not None and not hist_df.empty:
        combined = hist_df

    if combined is None or len(combined) < 2:
        return fallback

    try:
        feat = build_live_intraday_features(combined, tft_p50=tft_p50)
        if feat.empty:
            return fallback
        last_row = feat.iloc[-1]
        last_date = feat.index[-1].date()
        # Require a current-session 5m candle before using live VWAP/RVOL confirmation features
        target_session_date = (
            live_5m_df.index[-1].date()
            if (live_5m_df is not None and not live_5m_df.empty)
            else datetime.now().date()
        )
        if last_date != target_session_date:
            return fallback
        session_df = feat[feat.index.date == last_date]
        day_open = float(session_df["Open"].iloc[0]) if not session_df.empty else current_price

        mu_val = float(last_row.get("blended_drift_5m", mu_fallback))
        sig_val = float(last_row.get("vol_5m", sigma_fallback))
        vwap_val = float(last_row.get("vwap", current_price))
        rvol_val = float(last_row.get("vol_surge_ratio", 1.0))

        if math.isnan(mu_val) or math.isinf(mu_val):
            mu_val = mu_fallback
        if math.isnan(sig_val) or math.isinf(sig_val) or sig_val <= 0:
            sig_val = sigma_fallback
        if math.isnan(vwap_val) or vwap_val <= 0:
            vwap_val = current_price
        if math.isnan(rvol_val) or rvol_val < 0:
            rvol_val = 1.0

        return {
            "mu_5m": mu_val,
            "sigma_5m": max(sig_val, 0.0005),
            "vwap": vwap_val,
            "vol_surge_ratio": rvol_val,
            "day_open": day_open if day_open > 0 else current_price,
            "has_intraday_data": True,
        }
    except Exception:
        return fallback


def evaluate_pending_entries_step(
    pending_entries: List[dict],
    current_prices: Dict[str, float],
    now_dt: Optional[datetime] = None,
    live_5m_bars: Optional[Dict[str, pd.DataFrame]] = None,
    n_simulations: int = 5000,
    alpha: float = 0.10,
    weight: float = 0.50,
    deadline_time: time = time(10, 45),
    on_trigger_fill: Optional[Callable[[dict, float, str, float], Optional[dict]]] = None,
) -> List[dict]:
    """
    Evaluates one 5-minute MC step across all `pending_entries`.
    Mutates pending items in-place with updated `streak`, `last_p_wait`, `last_signal`,
    and `last_eval_time`. Calls `on_trigger_fill(pending, fill_price, reason, is_bps)`
    whenever a `BUY_NOW` condition fires.
    Returns list of executed buy order dicts.
    """
    if now_dt is None:
        now_dt = datetime.now()
    live_5m_bars = live_5m_bars or {}

    deadline_dt = now_dt.replace(
        hour=deadline_time.hour,
        minute=deadline_time.minute,
        second=0,
        microsecond=0,
    )
    secs_left = (deadline_dt - now_dt).total_seconds()
    is_deadline = now_dt >= deadline_dt
    m_rem = 0 if is_deadline else max(1, int(math.ceil(secs_left / 300.0)))
    K = max(1, int(alpha * n_simulations))

    executed_orders: List[dict] = []
    # Iterate over a shallow copy because on_trigger_fill removes filled entries
    for pending in list(pending_entries):
        sym = str(pending.get("symbol") or "").strip()
        if not sym:
            continue
        p_t = float(current_prices.get(sym) or 0.0)
        if p_t <= 0:
            continue

        # Only execute pending entries shortlisted on a prior date (or same-day manual queue)
        tft_p50 = float(pending.get("tft_p50") or 0.0)
        vol_20d = float(pending.get("volatility_20d") or 0.025)
        feats = _compute_live_entry_inputs(
            symbol=sym,
            current_price=p_t,
            tft_p50=tft_p50,
            volatility_20d=vol_20d,
            live_5m_df=live_5m_bars.get(sym),
        )
        day_open = feats["day_open"]
        now_iso = now_dt.strftime("%Y-%m-%d %H:%M:%S")
        pending["last_eval_time"] = now_iso
        pending["has_intraday_data"] = bool(feats.get("has_intraday_data", False))

        if is_deadline:
            is_bps = ((p_t * 1.0005 - day_open) / day_open * 10000.0) if day_open > 0 else 0.0
            reason = f"BUY_NOW: 10:45 MC deadline hit (IS {is_bps:+.1f} bps)"
            pending["last_signal"] = reason
            if on_trigger_fill is not None:
                order = on_trigger_fill(pending, p_t, reason, is_bps)
                if order:
                    executed_orders.append(order)
            continue

        f_mean, p_wait, cvar = simulate_wait_price(
            N=n_simulations,
            P_t=p_t,
            m=m_rem,
            W=weight,
            K=K,
            mu_t=feats["mu_5m"],
            sigma_t=feats["sigma_5m"],
        )
        pending["last_p_wait"] = round(float(p_wait), 2)
        pending["last_p_wait_ts"] = now_iso
        pending["last_f_mean"] = round(float(f_mean), 2)
        pending["last_cvar"] = round(float(cvar), 2)
        pending["last_mu"] = round(float(feats["mu_5m"]), 6)
        pending["last_sigma"] = round(float(feats["sigma_5m"]), 6)
        pending["last_ltp"] = round(float(p_t), 2)
        pending["last_m_rem"] = int(m_rem)
        pending["day_open"] = round(float(day_open), 2)

        prev_streak = int(pending.get("streak") or 0)
        streak = (prev_streak + 1) if p_t <= float(p_wait) else 0
        pending["streak"] = streak

        cond_streak = streak >= 2
        cond_momentum = (
            p_t <= float(p_wait)
            and p_t > feats["vwap"]
            and feats["vol_surge_ratio"] >= 1.5
        )

        if cond_streak or cond_momentum:
            is_bps = ((p_t * 1.0005 - day_open) / day_open * 10000.0) if day_open > 0 else 0.0
            if cond_streak:
                reason = (
                    f"BUY_NOW: MC streak confirmation ({streak}/2, "
                    f"LTP ₹{p_t:.2f} <= P_wait ₹{float(p_wait):.2f}, IS {is_bps:+.1f} bps)"
                )
            else:
                reason = (
                    f"BUY_NOW: MC momentum + RVOL ({feats['vol_surge_ratio']:.2f}x, "
                    f"LTP ₹{p_t:.2f} <= P_wait ₹{float(p_wait):.2f}, IS {is_bps:+.1f} bps)"
                )
            pending["last_signal"] = reason
            if on_trigger_fill is not None:
                order = on_trigger_fill(pending, p_t, reason, is_bps)
                if order:
                    executed_orders.append(order)
        else:
            pending["last_signal"] = (
                f"WAIT (streak {streak}/2, LTP ₹{p_t:.2f} vs P_wait ₹{float(p_wait):.2f}, m={m_rem})"
            )

    return executed_orders


def evaluate_mc_exits_for_slots(
    slots: List[dict],
    current_prices: Dict[str, float],
    tft_quantiles: Dict[str, Dict[str, float]],
    n_simulations: int = 5000,
    alpha: float = 0.25,
    weight: float = 0.10,
    min_profit_buffer: float = 0.005,
) -> List[dict]:
    """
    Evaluates Stage-2 Exit Monte Carlo on all active held slots with 1 <= holding_bar < expiry_bar.
    Returns list of exit recommendations: [{slot_id, symbol, price, p_wait, f_mean, cvar, reason}].
    """
    K = max(1, int(alpha * n_simulations))
    recommendations: List[dict] = []

    for s in slots:
        sym = s.get("symbol")
        if not sym or int(s.get("current_shares") or 0) <= 0:
            continue
        hold_bar = int(s.get("holding_bar") or 0)
        exp_bar = int(s.get("expiry_bar") or 5)
        if hold_bar < 1 or hold_bar >= exp_bar:
            continue

        ltp = float(current_prices.get(sym) or s.get("ltp") or 0.0)
        entry_px = float(s.get("entry_price") or 0.0)
        if ltp <= 0 or entry_px <= 0:
            continue

        # Only consider MC early profit booking when position is net positive above buffer
        if ltp <= entry_px * (1.0 + min_profit_buffer):
            continue

        q = tft_quantiles.get(sym)
        if not q:
            continue
        p10 = float(q.get("p10", -0.03))
        p50 = float(q.get("p50", 0.0))
        p90 = float(q.get("p90", 0.03))

        mu_d = float(_prediction_daily_drift(p50))
        sig_d = max(
            float(_predicted_implied_daily_volatility(p10, p90)),
            float(s.get("volatility_20d") or 0.015),
        )
        m_rem = max(1, exp_bar - hold_bar)

        f_mean, p_wait, cvar = simulate_exit_price(
            N=n_simulations,
            P_t=ltp,
            m=m_rem,
            W=weight,
            K=K,
            mu_t=mu_d,
            sigma_t=sig_d,
        )

        if ltp >= float(p_wait):
            recommendations.append({
                "slot_id": s["slot_id"],
                "symbol": sym,
                "price": round(ltp, 2),
                "p_wait": round(float(p_wait), 2),
                "f_mean": round(float(f_mean), 2),
                "cvar": round(float(cvar), 2),
                "reason": (
                    f"MC Early Profit Exit (LTP ₹{ltp:.2f} >= P_wait ₹{float(p_wait):.2f}, "
                    f"bar {hold_bar}/{exp_bar})"
                ),
            })

    return recommendations
