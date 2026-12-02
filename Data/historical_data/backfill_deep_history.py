"""
Automated Historical Deep-Backfill Pipeline for SequenceAlpha.
Extends historical daily price data back to 2016-01-01 (10+ years of macro & market cycles)
and increments up to yesterday's close (2026-10-13).
Includes rate-limit (HTTP 429) exponential backoff and retry handling.
"""

import os
import sys
import time
import glob
from datetime import datetime, timedelta
import pandas as pd

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from Data.broker_data.Fyersbrocker import FyersBrocker

DATA_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "data"))
TARGET_START = datetime(2016, 1, 1)
TARGET_END = datetime(2026, 10, 13)


def fetch_history_chunk_with_retry(broker: FyersBrocker, sym: str, range_from: str, range_to: str, max_retries: int = 4):
    data = {
        "symbol": sym,
        "resolution": "1D",
        "date_format": "1",
        "range_from": range_from,
        "range_to": range_to,
        "cont_flag": "1",
    }
    backoff = 2.0
    for attempt in range(max_retries):
        try:
            res = broker.fyers.history(data=data)
            if "candles" in res and res["candles"]:
                return res["candles"], "ok"

            # Check for Rate Limit 429
            err_msg = str(res).lower()
            if res.get("code") == 429 or "request limit" in err_msg:
                time.sleep(backoff)
                backoff *= 2.0
                continue

            # If response is ok but no candles, or no data found -> genuine IPO / boundary
            if res.get("s") == "ok" and not res.get("candles"):
                return None, "empty"
            if "no data" in err_msg:
                return None, "no_data"

            # Unknown error, brief retry
            time.sleep(1.0)
        except Exception:
            time.sleep(1.0)

    return None, "failed"


def backfill_symbol(broker: FyersBrocker, sym: str, target_start=TARGET_START, target_end=TARGET_END) -> dict:
    safe_name = sym.replace(":", "_") + ".parquet"
    filepath = os.path.join(DATA_DIR, safe_name)

    existing_df = pd.DataFrame()
    if os.path.exists(filepath):
        try:
            existing_df = pd.read_parquet(filepath)
        except Exception as e:
            print(f"Error reading existing {sym}: {e}")

    curr_min = existing_df.index.min().to_pydatetime() if not existing_df.empty else target_end
    curr_max = existing_df.index.max().to_pydatetime() if not existing_df.empty else target_start

    chunks = []
    # 1. Backfill backward from curr_min to target_start
    curr_end = curr_min - timedelta(days=1)
    while curr_end > target_start:
        curr_start = max(target_start, curr_end - timedelta(days=365))
        candles, status = fetch_history_chunk_with_retry(
            broker, sym, curr_start.strftime("%Y-%m-%d"), curr_end.strftime("%Y-%m-%d")
        )
        if candles:
            df_c = pd.DataFrame(
                candles,
                columns=["Datetime", "Open", "High", "Low", "Close", "Volume"],
            )
            chunks.append(df_c)
        elif status in ("empty", "no_data"):
            # Genuine IPO or earliest listing date
            break

        curr_end = curr_start - timedelta(days=1)
        time.sleep(0.30)

    # 2. Forward increment from curr_max to target_end
    if curr_max < target_end:
        forward_start = curr_max + timedelta(days=1)
        candles, _ = fetch_history_chunk_with_retry(
            broker, sym, forward_start.strftime("%Y-%m-%d"), target_end.strftime("%Y-%m-%d")
        )
        if candles:
            df_f = pd.DataFrame(
                candles,
                columns=["Datetime", "Open", "High", "Low", "Close", "Volume"],
            )
            chunks.append(df_f)
        time.sleep(0.30)

    if chunks:
        new_data = pd.concat(chunks, ignore_index=True)
        new_data["Datetime"] = pd.to_datetime(new_data["Datetime"], unit="s")
        new_data["symbol"] = sym
        new_data.set_index("Datetime", inplace=True)

        if not existing_df.empty:
            combined = pd.concat([new_data, existing_df])
        else:
            combined = new_data

        combined = combined[~combined.index.duplicated(keep="first")].sort_index()
        combined.to_parquet(filepath)
        return {
            "symbol": sym,
            "status": "updated",
            "rows": len(combined),
            "start": combined.index.min().strftime("%Y-%m-%d"),
            "end": combined.index.max().strftime("%Y-%m-%d"),
        }
    else:
        return {
            "symbol": sym,
            "status": "up_to_date",
            "rows": len(existing_df),
            "start": existing_df.index.min().strftime("%Y-%m-%d") if not existing_df.empty else "N/A",
            "end": existing_df.index.max().strftime("%Y-%m-%d") if not existing_df.empty else "N/A",
        }


def main():
    print("=" * 65)
    print("SEQUENCE ALPHA: HISTORICAL DATA DEEP-BACKFILL (RESILIENT RETRY)")
    print("=" * 65)

    broker = FyersBrocker()
    files = sorted(glob.glob(os.path.join(DATA_DIR, "*.parquet")))
    all_syms = [os.path.basename(f).replace(".parquet", "").replace("_", ":") for f in files]

    # Benchmark first
    if "NSE:NIFTY50-INDEX" in all_syms:
        all_syms.remove("NSE:NIFTY50-INDEX")
    all_syms.insert(0, "NSE:NIFTY50-INDEX")

    # Filter to prioritize symbols that need backfilling (min date > 2016-01-15 or max date < 2026-10-13)
    pending_syms = []
    already_done = 0
    for sym in all_syms:
        safe_name = sym.replace(":", "_") + ".parquet"
        f = os.path.join(DATA_DIR, safe_name)
        try:
            df = pd.read_parquet(f, columns=[])
            if not df.empty and df.index.min().year <= 2016 and df.index.max() >= datetime(2026, 10, 12):
                already_done += 1
                continue
        except Exception:
            pass
        pending_syms.append(sym)

    total = len(pending_syms)
    print(f"Found {already_done} symbols already complete to 2016 & 2026.")
    print(f"Targeting remaining {total} symbols for backfill/increment...")

    updated_count = 0
    start_time = time.time()

    for idx, sym in enumerate(pending_syms, 1):
        try:
            info = backfill_symbol(broker, sym)
            if info["status"] == "updated":
                updated_count += 1
            if idx % 15 == 0 or idx == total or idx <= 5:
                elapsed = time.time() - start_time
                rate = idx / max(elapsed, 0.1)
                remaining = (total - idx) / max(rate, 0.01)
                print(
                    f"[{idx}/{total}] ({idx*100/total:.1f}%) {sym}: {info['rows']} rows "
                    f"({info['start']} to {info['end']}) | Elapsed: {elapsed/60:.1f}m, Est. Remaining: {remaining/60:.1f}m"
                )
        except Exception as e:
            print(f"[{idx}/{total}] Error updating {sym}: {e}")

    total_time = time.time() - start_time
    print("=" * 65)
    print(f"✓ Backfill Complete! Processed {total} symbols ({updated_count} expanded) in {total_time/60:.1f} minutes.")
    print("=" * 65)


if __name__ == "__main__":
    main()
