"""
Standalone 3.5-Year Fixed-Trade Counterfactual Backtest & Hyperparameter Sweep
for SequenceAlpha Stage-3 Exit Model (Daily Monte Carlo + Minimax Optimal Stopping Exit).

Note: Evaluates fixed-trade counterfactuals (holding baseline entry share counts fixed
without re-running Backtrader live cash gating) while reconstructing exact daily MTM
exposure over each simulated `[entry_date, exit_dt]` interval.

Strictly read-only with respect to `entry-exit-model/`:
- Imports `simulate_trade_exit` directly from `entry-exit-model/monte_carlo.py`
- Loads daily OHLCV parquets from `Data/historical_data/data/daily/`
- Merges real daily TFT OOS quantiles (`p10`, `p50_returns_predicted`, `p90`)
- Evaluates across Account 1 (5Y Champion, 2023-2026) and outputs both:
  1. Trade-Level Comparison Report
  2. Counterfactual Portfolio-Level Comparison Report (Ending Capital, CAGR, Sharpe, Max DD, PF)
"""

import os
import sys
from datetime import timedelta
import numpy as np
import pandas as pd

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
ENTRY_EXIT_DIR = os.path.join(BASE_DIR, "entry-exit-model")
for _p in (BASE_DIR, ENTRY_EXIT_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from Data.historical_data.paths import HISTORICAL_DATA_PATH
from monte_carlo import simulate_trade_exit


def _safe_filename(symbol: str) -> str:
    return symbol.replace(":", "_") + ".parquet"

CACHE_5Y = os.path.join(BASE_DIR, "Data", "cache", "tft_oos_predictions_production_champion.parquet")


def build_symbol_daily_dfs(symbols: list[str], cache_path: str) -> dict[str, pd.DataFrame]:
    """Loads daily OHLCV + TFT (p_10, p_50, p_90) for each symbol."""
    tft = pd.read_parquet(cache_path, columns=["symbol", "date", "p10", "p50_returns_predicted", "p90"])
    tft["date"] = pd.to_datetime(tft["date"]).dt.normalize()
    tft = tft.rename(columns={"p10": "p_10", "p50_returns_predicted": "p_50", "p90": "p_90"})
    tft_by_sym = {s: g.set_index("date")[["p_10", "p_50", "p_90"]] for s, g in tft.groupby("symbol")}

    sym_dfs: dict[str, pd.DataFrame] = {}
    for sym in symbols:
        fp = os.path.join(HISTORICAL_DATA_PATH, _safe_filename(sym))
        if not os.path.exists(fp) or sym not in tft_by_sym:
            continue
        df = pd.read_parquet(fp)
        if not isinstance(df.index, pd.DatetimeIndex):
            df.index = pd.to_datetime(df.index)
        df.index = df.index.normalize()
        df = df[~df.index.duplicated(keep="last")].sort_index()
        merged = df[["Open", "High", "Low", "Close"]].join(tft_by_sym[sym], how="left")
        merged[["p_10", "p_50", "p_90"]] = merged[["p_10", "p_50", "p_90"]].ffill().fillna(0.0)
        sym_dfs[sym] = merged
    return sym_dfs


def _eval_exit_config(args):
    alpha, w, max_cal_days, n_paths, sym_dfs, sym_close_aligned, trades_records, eq_dates_arr, eq_vals, seed = args
    np.random.seed(seed)
    max_hold = timedelta(days=max_cal_days)

    # Deduplicate (symbol, entry_date) so partial exits share the same MC exit simulation
    unique_keys = list({(tr["symbol"], tr["entry_date"]) for tr in trades_records if tr["symbol"] in sym_dfs})
    exit_cache: dict[tuple[str, str], tuple[str, float, int, pd.Timestamp]] = {}

    for sym, ed_str in unique_keys:
        df = sym_dfs[sym]
        ed = pd.to_datetime(ed_str).date()
        sub = df.loc[str(ed) : str(ed + max_hold)]
        if len(sub) < 2:
            continue
        res = simulate_trade_exit(
            df=df,
            entry_date=ed,
            max_holding=max_hold,
            N=n_paths,
            ALPHA=alpha,
            W=w,
        )
        if res is None:
            continue
        sig, p_exit, d_idx = res
        exit_dt = sub.index[int(d_idx)]
        exit_cache[(sym, ed_str)] = (sig, float(p_exit), int(d_idx), exit_dt)

    mc_pnls, mc_rets, hold_days_list = [], [], []
    early_count = 0
    n_eq = len(eq_dates_arr)
    delta_cum = np.zeros(n_eq, dtype=float)

    for tr in trades_records:
        sym = tr["symbol"]
        key = (sym, tr["entry_date"])
        if key not in exit_cache:
            continue
        sig, p_exit, d_idx, exit_dt = exit_cache[key]
        if "Early" in sig:
            early_count += 1
        hold_days_list.append(d_idx)

        shares = float(tr["shares"])
        entry_price = float(tr["entry_price"])
        cost_basis = float(tr["cost_basis"])
        comm = float(tr["total_commission"])
        orig_pnl = float(tr["net_pnl"])

        mc_pnl = shares * (p_exit - entry_price) - comm
        mc_pnls.append(mc_pnl)
        mc_rets.append((mc_pnl / cost_basis) * 100.0 if cost_basis > 0 else 0.0)

        # Reconstruct exact daily exposure: remove baseline open MTM after mc_exit_dt,
        # and apply MC open MTM only while the MC position is actually held.
        entry_dt = pd.to_datetime(tr["entry_date"]).normalize()
        orig_exit_dt = pd.to_datetime(tr["exit_date"]).normalize()
        idx_entry = int(np.searchsorted(eq_dates_arr, np.datetime64(entry_dt), side="left"))
        idx_orig = int(np.searchsorted(eq_dates_arr, np.datetime64(orig_exit_dt), side="left"))
        idx_mc = int(np.searchsorted(eq_dates_arr, np.datetime64(exit_dt), side="left"))

        closes = sym_close_aligned[sym]
        if idx_mc < idx_orig:
            # MC exited earlier: on [idx_mc, idx_orig), replace baseline open MTM with locked-in mc_pnl
            mtm = shares * (closes[idx_mc:idx_orig] - entry_price) - 0.5 * comm
            delta_cum[idx_mc:idx_orig] += mc_pnl - mtm
        elif idx_mc > idx_orig:
            # MC held longer: on [idx_orig, idx_mc), replace baseline realized orig_pnl with live MC MTM
            mtm = shares * (closes[idx_orig:idx_mc] - entry_price) - 0.5 * comm
            delta_cum[idx_orig:idx_mc] += mtm - orig_pnl

        tail_start = max(idx_orig, idx_mc)
        if tail_start < n_eq:
            delta_cum[tail_start:] += mc_pnl - orig_pnl

    a = np.array(mc_pnls, dtype=float)
    r = np.array(mc_rets, dtype=float)
    wins, losses = a[a > 0], a[a < 0]
    pf = float(wins.sum() / abs(losses.sum())) if len(losses) else np.nan
    cum = np.cumsum(a)
    trade_dd = float(np.max(np.maximum.accumulate(np.insert(cum, 0, 0.0))[1:] - cum))

    # Reconstruct full 3.5Y portfolio equity curve with exact daily exposure
    eq_mc = eq_vals + delta_cum
    sv, ev = float(eq_mc[0]), float(eq_mc[-1])
    tot_ret = ((ev / sv) - 1.0) * 100.0
    cagr = ((ev / sv) ** (252.0 / len(eq_mc)) - 1.0) * 100.0 if ev > 0 else -100.0
    dr = pd.Series(eq_mc).pct_change().dropna()
    sharpe = ((dr.mean() * 252.0) - 0.065) / (dr.std() * np.sqrt(252.0)) if dr.std() > 0 else 0.0
    cm = np.maximum.accumulate(eq_mc)
    max_dd = abs(float(np.min((eq_mc - cm) / cm))) * 100.0

    return {
        "ALPHA": alpha,
        "W": w,
        "MaxCalDays": max_cal_days,
        "Trades": len(a),
        "Total_Net_PnL": round(float(a.sum()), 2),
        "Win_Rate_%": round(float((a > 0).mean() * 100.0), 2),
        "Avg_Win_%": round(float(r[a > 0].mean()), 2) if len(wins) else 0.0,
        "Avg_Loss_%": round(float(r[a < 0].mean()), 2) if len(losses) else 0.0,
        "PF": round(pf, 3),
        "Avg_Hold_d": round(float(np.mean(hold_days_list)), 2),
        "Early_Exit_%": round(100.0 * early_count / max(len(a), 1), 1),
        "Trade_DD": round(trade_dd, 2),
        "End_Cap": round(ev, 2),
        "Net_Profit": round(ev - sv, 2),
        "Return_%": round(tot_ret, 2),
        "CAGR_%": round(cagr, 2),
        "Sharpe": round(float(sharpe), 2),
        "Max_DD_%": round(max_dd, 2),
    }


if __name__ == "__main__":
    print("=" * 95)
    print("SEQUENCE ALPHA: DAILY MC + MINIMAX EXIT BACKTEST & SWEEP (ACCOUNT 1 — FULL 3.5 YEARS)")
    print("=" * 95)

    trades_df = pd.read_csv(os.path.join(BASE_DIR, "trades_acc1_baseline.csv"))
    eq_df = pd.read_csv(os.path.join(BASE_DIR, "equity_acc1_baseline.csv"))
    eq_idx = pd.DatetimeIndex(pd.to_datetime(eq_df["Date"]).dt.normalize())
    eq_dates_arr = eq_idx.to_numpy(dtype="datetime64[ns]")
    eq_vals = eq_df["Portfolio"].to_numpy(dtype=float)

    symbols = trades_df["symbol"].dropna().unique().tolist()
    sym_dfs = build_symbol_daily_dfs(symbols, CACHE_5Y)
    sym_close_aligned = {
        sym: df["Close"].reindex(eq_idx).ffill().bfill().to_numpy(dtype=float)
        for sym, df in sym_dfs.items()
    }
    matched_df = trades_df[trades_df["symbol"].isin(sym_dfs)].copy()
    trades_records = matched_df.to_dict("records")
    print(f"Loaded {len(sym_dfs)} symbols | Matched trades: {len(trades_records)} / {len(trades_df)}")

    # Compute exact Baseline stats for comparison
    ba = matched_df["net_pnl"].to_numpy(dtype=float)
    br = matched_df["net_return_pct"].to_numpy(dtype=float)
    b_pf = float(ba[ba > 0].sum() / abs(ba[ba < 0].sum()))
    b_cum = np.cumsum(ba)
    b_tdd = float(np.max(np.maximum.accumulate(np.insert(b_cum, 0, 0.0))[1:] - b_cum))
    sv, ev = float(eq_vals[0]), float(eq_vals[-1])
    b_dr = pd.Series(eq_vals).pct_change().dropna()
    b_sharpe = ((b_dr.mean() * 252.0) - 0.065) / (b_dr.std() * np.sqrt(252.0))
    b_cm = np.maximum.accumulate(eq_vals)
    b_mdd = abs(float(np.min((eq_vals - b_cm) / b_cm))) * 100.0

    print(
        f"Baseline Reference -> Trades: {len(ba)} | Trade Net PnL: ₹{ba.sum():+,.2f} | "
        f"End Cap: ₹{ev:,.2f} | CAGR: {((ev/sv)**(252/len(eq_vals))-1)*100:.2f}% | "
        f"Sharpe: {b_sharpe:.2f} | Max DD: {b_mdd:.2f}% | PF: {b_pf:.3f}"
    )

    # Focused hyperparameter sweep on main thread
    alphas = [0.05, 0.10, 0.25]
    weights = [0.0, 0.10, 0.25, 0.50, 0.75]
    max_days_list = [5, 7]  # 5 calendar days (default) vs 7 calendar days (~5 trading days)

    tasks = []
    for alpha in alphas:
        for w in weights:
            for md in max_days_list:
                tasks.append((alpha, w, md, 600, sym_dfs, sym_close_aligned, trades_records, eq_dates_arr, eq_vals, 42))

    print(f"Running {len(tasks)} exit configs sequentially on main thread...")
    results = []
    for idx, task in enumerate(tasks, 1):
        results.append(_eval_exit_config(task))
        if idx % 5 == 0 or idx == len(tasks):
            print(f"  Completed {idx}/{len(tasks)} configs...")

    res_df = pd.DataFrame(results).sort_values("End_Cap", ascending=False).reset_index(drop=True)
    res_df.to_csv(os.path.join(BASE_DIR, "mc_exit_sweep_account_1.csv"), index=False)

    t_cols = ["ALPHA", "W", "MaxCalDays", "Trades", "Total_Net_PnL", "Win_Rate_%", "Avg_Win_%", "Avg_Loss_%", "PF", "Avg_Hold_d", "Early_Exit_%"]
    p_cols = ["ALPHA", "W", "MaxCalDays", "End_Cap", "Net_Profit", "Return_%", "CAGR_%", "Sharpe", "Max_DD_%", "PF"]

    print("\n" + "=" * 115)
    print("REPORT 1: TOP 10 EXIT CONFIGS (TRADE-LEVEL) — ACCOUNT 1 (FULL 3.5 YEARS)")
    print("=" * 115)
    print(res_df[t_cols].head(10).to_string(index=False))

    print("\n" + "=" * 115)
    print("REPORT 2: TOP 10 EXIT CONFIGS (PORTFOLIO-LEVEL) — ACCOUNT 1 (FULL 3.5 YEARS)")
    print("=" * 115)
    print(res_df[p_cols].head(10).to_string(index=False))

    print("\n" + "=" * 115)
    print("DEFAULT CONFIG (ALPHA=0.10, W=0.50) — ACCOUNT 1")
    print("=" * 115)
    d_df = res_df[(res_df["ALPHA"] == 0.10) & (res_df["W"] == 0.50)]
    print(d_df[p_cols].to_string(index=False))
