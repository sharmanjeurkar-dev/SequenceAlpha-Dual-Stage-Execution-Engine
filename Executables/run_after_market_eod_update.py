"""
Standalone After-Market EOD Parquet Update Runner.
Updates all historical stock parquets, NIFTY 50, and NASDAQ 100 up to today's date.
Usage:
    ./venv/bin/python Executables/run_after_market_eod_update.py
"""

import os
import sys

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, BASE_DIR)

from Data.historical_data.historical_data_scraper import update_all_parquet_data

if __name__ == "__main__":
    print("=" * 70)
    print("STARTING AFTER-MARKET EOD PARQUET UPDATE")
    print("=" * 70)
    summary = update_all_parquet_data(verbose=True)
    print("=" * 70)
    print("EOD UPDATE FINISHED")
    print(f"Total Symbols Checked: {summary['total_symbols']}")
    print(f"Parquet Files Updated: {summary['updated']}")
    print(f"Already Up-To-Date   : {summary['already_up_to_date']}")
    print(f"Failed Updates       : {summary['failed']}")
    if summary['failed_symbols']:
        print(f"Failed Symbols (first 20): {summary['failed_symbols']}")
    print("=" * 70)
