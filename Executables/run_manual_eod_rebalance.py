"""
Manual After-Market EOD Rebalance & Audit Runner.
Executes the 14:50 continuous cohort rebalance and 15:35 daily audit for today (or a specific date)
when the live trading loop was not started during continuous market hours.

Usage:
    ./venv/bin/python Executables/run_manual_eod_rebalance.py
"""

import os
import sys
from datetime import datetime

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, BASE_DIR)

# Import live_data components
import importlib.util

spec = importlib.util.spec_from_file_location(
    "live_data_mod", os.path.join(BASE_DIR, "live-market-trading", "live_data.py")
)
live_data = importlib.util.module_from_spec(spec)
sys.modules["live_data_mod"] = live_data
spec.loader.exec_module(live_data)

if __name__ == "__main__":
    today_str = datetime.now().strftime("%Y-%m-%d")
    print("=" * 75)
    print(f"EXECUTING AFTER-MARKET EOD REBALANCE & AUDIT FOR: {today_str}")
    print("=" * 75)

    # 1. Execute 14:50 Rebalance
    print(f"[{datetime.now().strftime('%H:%M:%S')}] Running 14:50 Rebalance...")
    rebalance_res = live_data.load_candidates_and_run_1450_rebalance()

    # 2. Execute 15:35 Daily Audit
    print(f"\n[{datetime.now().strftime('%H:%M:%S')}] Running 15:35 Daily Summary Audit...")
    audit_summary = live_data.run_live_1535_daily_audit()

    print("\n" + "=" * 75)
    print("REBALANCE & AUDIT EXECUTION SUMMARY")
    print("=" * 75)
    print(f"Account 1 (5Y Champion) Buys       : {len(rebalance_res.get('account_1', []))} orders")
    for b in rebalance_res.get("account_1", []):
        print(f"   -> Bought {b['shares']} shares of {b['symbol']} @ ₹{b['price']:.2f} (Turnover: ₹{b['shares']*b['price']:.2f})")

    print(f"\nAccount 2 (10Y National Model) Buys: {len(rebalance_res.get('account_2', []))} orders")
    for b in rebalance_res.get("account_2", []):
        print(f"   -> Bought {b['shares']} shares of {b['symbol']} @ ₹{b['price']:.2f} (Turnover: ₹{b['shares']*b['price']:.2f})")

    print("\n" + "-" * 75)
    print("DAILY PORTFOLIO SUMMARY:")
    for acc_key in ["account_1", "account_2"]:
        s = audit_summary.get(acc_key, {})
        acc_name = "Account 1 (5Y Champion)" if acc_key == "account_1" else "Account 2 (10Y National Model)"
        print(f"\n[{acc_name}]")
        print(f"   Portfolio Value: ₹{s.get('portfolio_value', 0):,.2f}")
        print(f"   Cash Balance   : ₹{s.get('cash_balance', 0):,.2f}")
        print(f"   Invested Value : ₹{s.get('invested_value', 0):,.2f}")
        print(f"   Day PnL        : ₹{s.get('pnl_day', 0):,.2f}")
        print(f"   Cum Return     : {s.get('cum_return_pct', 0):+.2f}%")
        print(f"   Active Slots   : {s.get('active_slots', 0)}")
        print(f"   Total Trades   : {s.get('total_trades', 0)}")
    print("=" * 75)
