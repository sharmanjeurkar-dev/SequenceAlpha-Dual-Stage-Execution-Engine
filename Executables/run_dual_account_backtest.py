"""
Dual-Account Backtesting Execution Suite for SequenceAlpha.
Runs event-driven Backtrader simulations for:
- Account 1: 5-Year Champion Model (Return Predictions) + Best Gating Strategy (Option A: NIFTY 50 + NASDAQ 100 Gate)
- Account 2: 10-Year National Model (Calibrated Ranks) + Best Gating Strategy (Top-Decile Conviction Hurdle p50 >= 0.035)

Generates:
- Backtrader_Portfolio_Summary_account_1_5y.csv & Backtrader_Portfolio_Summary_account_2_10y.csv
- backtest_equity_curve_account_1_5y.csv & backtest_equity_curve_account_2_10y.csv
- backtest_trades_log_account_1_5y.csv & backtest_trades_log_account_2_10y.csv
- backtest_orders_log_account_1_5y.csv & backtest_orders_log_account_2_10y.csv
- dual_account_backtest_summary.csv (Comprehensive statistical comparison table)
- dual_account_equity_comparison.png (Side-by-side equity curves vs NIFTY 50 benchmark)
"""

import os
import sys
import shutil
import pandas as pd
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, BASE_DIR)

from utility.backtest.engine import run_backtest

CACHE_5Y = os.path.join(BASE_DIR, "Data", "cache", "tft_oos_predictions_production_champion.parquet")
CACHE_10Y = os.path.join(BASE_DIR, "Data", "cache", "tft_oos_predictions_10y_common_period.parquet")
BENCHMARK_PATH = os.path.join(BASE_DIR, "Data", "historical_data", "data", "NSE_NIFTY50-INDEX.parquet")


def execute_dual_account_backtest():
    print("=" * 75)
    print("SEQUENCE ALPHA: DUAL-ACCOUNT EVENT-DRIVEN BACKTEST SUITE")
    print("=" * 75)
    print(f"Account 1 Cache (5Y Model) : {CACHE_5Y}")
    print(f"Account 2 Cache (10Y Model): {CACHE_10Y}")
    print("=" * 75)

    # -------------------------------------------------------------------------
    # 1. RUN ACCOUNT 1: 5-Year Champion Model (Option A Macro Regime Gate)
    # -------------------------------------------------------------------------
    print("\n" + "#" * 75)
    print(">>> [ACCOUNT 1] RUNNING 5-YEAR CHAMPION MODEL + OPTION A (NASDAQ + NIFTY GATE)")
    print("#" * 75)
    run_backtest(
        predictions_path=CACHE_5Y,
        initial_cash=1_000_000.0,
        enable_regime_gate=True,
        include_nasdaq_regime=True,
        require_positive_score=True,
        min_score=0.0,
        min_upside_skew=1.25,
        enforce_strict_horizon=True,
        enable_realistic_gap_fill=True,
    )

    shutil.copy("Backtrader_Portfolio_Summary.csv", "Backtrader_Portfolio_Summary_account_1_5y.csv")
    shutil.copy("backtest_equity_curve.csv", "backtest_equity_curve_account_1_5y.csv")
    shutil.copy("backtest_trades_log.csv", "backtest_trades_log_account_1_5y.csv")
    shutil.copy("backtest_orders_log.csv", "backtest_orders_log_account_1_5y.csv")
    if os.path.exists("backtest_equity_curve.png"):
        shutil.copy("backtest_equity_curve.png", "backtest_equity_curve_account_1_5y.png")
    print("✓ [ACCOUNT 1] Archived outputs to account_1_5y files.")

    # -------------------------------------------------------------------------
    # 2. RUN ACCOUNT 2: 10-Year National Model (High-Conviction Decile Hurdle)
    # -------------------------------------------------------------------------
    print("\n" + "#" * 75)
    print(">>> [ACCOUNT 2] RUNNING 10-YEAR NATIONAL MODEL + DECILE HURDLE (p50 >= 0.035)")
    print("#" * 75)
    run_backtest(
        predictions_path=CACHE_10Y,
        initial_cash=1_000_000.0,
        enable_regime_gate=True,
        include_nasdaq_regime=True,
        require_positive_score=True,
        min_score=0.035,
        min_upside_skew=0.0,
        enforce_strict_horizon=True,
        enable_realistic_gap_fill=True,
    )

    shutil.copy("Backtrader_Portfolio_Summary.csv", "Backtrader_Portfolio_Summary_account_2_10y.csv")
    shutil.copy("backtest_equity_curve.csv", "backtest_equity_curve_account_2_10y.csv")
    shutil.copy("backtest_trades_log.csv", "backtest_trades_log_account_2_10y.csv")
    shutil.copy("backtest_orders_log.csv", "backtest_orders_log_account_2_10y.csv")
    if os.path.exists("backtest_equity_curve.png"):
        shutil.copy("backtest_equity_curve.png", "backtest_equity_curve_account_2_10y.png")
    print("✓ [ACCOUNT 2] Archived outputs to account_2_10y files.")

    # -------------------------------------------------------------------------
    # 3. BUILD COMBINED DUAL-ACCOUNT COMPARISON METRICS
    # -------------------------------------------------------------------------
    s1 = pd.read_csv("Backtrader_Portfolio_Summary_account_1_5y.csv")
    s2 = pd.read_csv("Backtrader_Portfolio_Summary_account_2_10y.csv")
    d1 = dict(zip(s1["Metric"], s1["Value"]))
    d2 = dict(zip(s2["Metric"], s2["Value"]))

    t1 = pd.read_csv("backtest_trades_log_account_1_5y.csv")
    t2 = pd.read_csv("backtest_trades_log_account_2_10y.csv")

    avg_win1 = t1[t1["net_pnl"] > 0]["net_return_pct"].mean() if len(t1[t1["net_pnl"] > 0]) > 0 else 0
    avg_loss1 = t1[t1["net_pnl"] < 0]["net_return_pct"].mean() if len(t1[t1["net_pnl"] < 0]) > 0 else 0

    avg_win2 = t2[t2["net_pnl"] > 0]["net_return_pct"].mean() if len(t2[t2["net_pnl"] > 0]) > 0 else 0
    avg_loss2 = t2[t2["net_pnl"] < 0]["net_return_pct"].mean() if len(t2[t2["net_pnl"] < 0]) > 0 else 0

    summary_df = pd.DataFrame([
        {
            "Metric": "Model Horizon & Architecture",
            "Account 1 (5Y Champion)": "5-Year (May 2020 - Oct 2025, 15 Folds)",
            "Account 2 (10Y National)": "10-Year National (Aug 2017 - Oct 2026, 38 Folds)",
        },
        {
            "Metric": "Target Formulation",
            "Account 1 (5Y Champion)": "Raw 5-Day Forward Return (%)",
            "Account 2 (10Y National)": "Calibrated Cross-Sectional Rank [-1, 1]",
        },
        {
            "Metric": "Gating & Selection Logic",
            "Account 1 (5Y Champion)": "Option A (Nifty + Nasdaq Gate) + Skew >= 1.25 + p50 > 0",
            "Account 2 (10Y National)": "Domestic Nifty Gate + High-Conviction Decile (p50 >= 0.035)",
        },
        {
            "Metric": "Starting Capital",
            "Account 1 (5Y Champion)": d1.get("Starting Capital"),
            "Account 2 (10Y National)": d2.get("Starting Capital"),
        },
        {
            "Metric": "Ending Portfolio Value",
            "Account 1 (5Y Champion)": d1.get("Ending Capital"),
            "Account 2 (10Y National)": d2.get("Ending Capital"),
        },
        {
            "Metric": "Net Profit (₹)",
            "Account 1 (5Y Champion)": d1.get("Net Profit"),
            "Account 2 (10Y National)": d2.get("Net Profit"),
        },
        {
            "Metric": "Total Return %",
            "Account 1 (5Y Champion)": d1.get("Total Return %"),
            "Account 2 (10Y National)": d2.get("Total Return %"),
        },
        {
            "Metric": "CAGR % (Annualized Return)",
            "Account 1 (5Y Champion)": d1.get("CAGR %"),
            "Account 2 (10Y National)": d2.get("CAGR %"),
        },
        {
            "Metric": "Annualized Sharpe (Rf=6.5%)",
            "Account 1 (5Y Champion)": d1.get("Sharpe Ratio"),
            "Account 2 (10Y National)": d2.get("Sharpe Ratio"),
        },
        {
            "Metric": "Maximum Drawdown %",
            "Account 1 (5Y Champion)": d1.get("Max Drawdown %"),
            "Account 2 (10Y National)": d2.get("Max Drawdown %"),
        },
        {
            "Metric": "Max Drawdown Duration",
            "Account 1 (5Y Champion)": f"{d1.get('Max Drawdown Bars')} bars",
            "Account 2 (10Y National)": f"{d2.get('Max Drawdown Bars')} bars",
        },
        {
            "Metric": "Profit Factor",
            "Account 1 (5Y Champion)": d1.get("Profit Factor"),
            "Account 2 (10Y National)": d2.get("Profit Factor"),
        },
        {
            "Metric": "Total Closed Positions",
            "Account 1 (5Y Champion)": d1.get("Total Trades"),
            "Account 2 (10Y National)": d2.get("Total Trades"),
        },
        {
            "Metric": "Trade Win Rate %",
            "Account 1 (5Y Champion)": d1.get("Trade Win Rate %"),
            "Account 2 (10Y National)": d2.get("Trade Win Rate %"),
        },
        {
            "Metric": "Average Win Size",
            "Account 1 (5Y Champion)": f"+{avg_win1:.2f}%",
            "Account 2 (10Y National)": f"+{avg_win2:.2f}%",
        },
        {
            "Metric": "Average Loss Size",
            "Account 1 (5Y Champion)": f"{avg_loss1:.2f}%",
            "Account 2 (10Y National)": f"{avg_loss2:.2f}%",
        },
    ])

    summary_df.to_csv("dual_account_backtest_summary.csv", index=False)
    print("✓ Saved dual_account_backtest_summary.csv")

    # -------------------------------------------------------------------------
    # 4. GENERATE DUAL-ACCOUNT EQUITY CURVE COMPARISON CHART
    # -------------------------------------------------------------------------
    eq1 = pd.read_csv("backtest_equity_curve_account_1_5y.csv").set_index("Date")
    eq2 = pd.read_csv("backtest_equity_curve_account_2_10y.csv").set_index("Date")
    eq1.index = pd.to_datetime(eq1.index)
    eq2.index = pd.to_datetime(eq2.index)

    if os.path.exists(BENCHMARK_PATH):
        bench_df = pd.read_parquet(BENCHMARK_PATH)
        bench_df.index = pd.to_datetime(bench_df.index)
        if bench_df.index.tz is not None:
            bench_df.index = bench_df.index.tz_localize(None)

        common_idx = eq1.index.intersection(eq2.index).intersection(bench_df.index)
        sub_eq1 = eq1.loc[common_idx]
        sub_eq2 = eq2.loc[common_idx]
        sub_bench = bench_df.loc[common_idx]

        bench_norm = (sub_bench["Close"] / sub_bench["Close"].iloc[0]) * 100
        eq1_norm = (sub_eq1["Portfolio"] / sub_eq1["Portfolio"].iloc[0]) * 100
        eq2_norm = (sub_eq2["Portfolio"] / sub_eq2["Portfolio"].iloc[0]) * 100

        plt.style.use("dark_background")
        fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(14, 9), gridspec_kw={"height_ratios": [3, 1]}, sharex=True)

        ax1.plot(common_idx, eq1_norm, label=f"Account 1: 5Y Champion + Option A Gate ({d1.get('Total Return %')} | {d1.get('Sharpe Ratio')} Sharpe | {d1.get('Max Drawdown %')} DD)", color="#00e5ff", lw=2.2)
        ax1.plot(common_idx, eq2_norm, label=f"Account 2: 10Y National + Decile Hurdle ({d2.get('Total Return %')} | {d2.get('Sharpe Ratio')} Sharpe | {d2.get('Max Drawdown %')} DD)", color="#00ff66", lw=2.2)
        ax1.plot(common_idx, bench_norm, label=f"Nifty 50 Index Benchmark (+{((sub_bench['Close'].iloc[-1]/sub_bench['Close'].iloc[0])-1)*100:.2f}%)", color="#ff9900", lw=1.5, ls="--")

        ax1.set_title("Dual Account Backtest Comparison: 5Y Champion vs 10Y National Model\nStrict Day-5 Overlapping Rolling Cohorts (Common Period: Dec 2022 - Sep 2026)", fontsize=13, fontweight="bold", pad=12, color="white")
        ax1.set_ylabel("Portfolio Growth (Base = 100)", fontsize=11, color="#cfd8dc")
        ax1.grid(True, linestyle=":", alpha=0.3, color="#455a64")
        ax1.legend(loc="upper left", framealpha=0.85, facecolor="#111722", edgecolor="#263238", fontsize=10)

        dd1 = ((sub_eq1["Portfolio"] - sub_eq1["Portfolio"].cummax()) / sub_eq1["Portfolio"].cummax()) * 100
        dd2 = ((sub_eq2["Portfolio"] - sub_eq2["Portfolio"].cummax()) / sub_eq2["Portfolio"].cummax()) * 100

        ax2.plot(common_idx, dd1, label=f"Account 1 Drawdown (Max: -{d1.get('Max Drawdown %')})", color="#00e5ff", lw=1.2, alpha=0.8)
        ax2.plot(common_idx, dd2, label=f"Account 2 Drawdown (Max: -{d2.get('Max Drawdown %')})", color="#00ff66", lw=1.2, alpha=0.8)
        ax2.fill_between(common_idx, dd2, 0, color="#00ff66", alpha=0.15)
        ax2.axhline(-20.0, color="#ff3366", ls=":", lw=1.0, label="20% Risk Floor")
        ax2.set_ylabel("Drawdown (%)", fontsize=10, color="#cfd8dc")
        ax2.set_xlabel("Date", fontsize=11, color="#cfd8dc")
        ax2.grid(True, linestyle=":", alpha=0.3, color="#455a64")
        ax2.legend(loc="lower left", framealpha=0.85, facecolor="#111722", edgecolor="#263238", fontsize=9)

        plt.tight_layout()
        plt.savefig("dual_account_equity_comparison.png", dpi=200, bbox_inches="tight")
        plt.close()
        print("✓ Generated dual_account_equity_comparison.png")

    print("\n" + "=" * 75)
    print("DUAL ACCOUNT BACKTEST COMPLETE!")
    print("=" * 75)


if __name__ == "__main__":
    execute_dual_account_backtest()
