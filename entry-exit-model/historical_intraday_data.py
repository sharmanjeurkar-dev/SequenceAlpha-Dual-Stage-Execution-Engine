import math
import os
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

IST = ZoneInfo("Asia/Kolkata")


def _minutes_since_last(last_date, end_date: datetime) -> float:
    """Compare stored parquet timestamp (UTC) and target end_date in Asia/Kolkata."""
    last_ts = pd.Timestamp(last_date)
    if last_ts.tzinfo is None:
        last_ts = last_ts.tz_localize("UTC").tz_convert(IST)
    else:
        last_ts = last_ts.tz_convert(IST)

    end_ts = pd.Timestamp(end_date)
    if end_ts.tzinfo is None:
        end_ts = end_ts.tz_localize(IST)
    else:
        end_ts = end_ts.tz_convert(IST)

    return (end_ts - last_ts).total_seconds() / 60.0

from Data.broker_data.Fyersbrocker import FyersBrocker
from Data.historical_data.historical_data_scraper import (
    HISTORICAL_INTRADAY_DATA_PATH,
    _safe_filename,
    bootstarp_symbol_history,
    check_existing_data,
)

broker = FyersBrocker()


def collect_symbols(file_name_path: str) -> list | None:
    file = Path(file_name_path)
    try:
        if not file.is_file():
            raise FileNotFoundError
        df = pd.read_csv(file)
        symbols = [s for s in df["symbol"].dropna().unique()]
        return symbols
    except FileNotFoundError:
        print("File not found at given path\n")
        return None


def increment_data(
    symbol: str,
    last_date,
    end_date: datetime,
    df: pd.DataFrame,
    resolution: str = "5",
    historical_data_path: str = HISTORICAL_INTRADAY_DATA_PATH,
):
    os.makedirs(historical_data_path, exist_ok=True)
    filepath = os.path.join(historical_data_path, _safe_filename(symbol))

    diff_minutes = _minutes_since_last(last_date, end_date)
    if diff_minutes < 5:
        return True

    gap_days = max(int(diff_minutes // 1440) + 2, 2)
    if gap_days <= 95:
        chunk_days = gap_days
        chunks = 1
    else:
        chunk_days = 90
        chunks = math.ceil(gap_days / chunk_days)

    try:
        new_df = broker.scrape_data(
            symbol=symbol,
            resolution=resolution,
            end_date=end_date,
            DAYS=chunk_days,
            total_chunks=chunks,
        )
    except Exception:
        new_df = None
    if new_df is not None and new_df.attrs.get("missing_ranges"):
        new_df = None

    if new_df is None or new_df.empty:
        alt_sym = None
        if symbol.endswith("-EQ"):
            alt_sym = symbol[:-3] + "-BE"
        elif symbol.endswith("-BE"):
            alt_sym = symbol[:-3] + "-EQ"

        if alt_sym:
            try:
                alt_df = broker.scrape_data(
                    symbol=alt_sym,
                    resolution=resolution,
                    end_date=end_date,
                    DAYS=chunk_days,
                    total_chunks=chunks,
                )
            except Exception:
                alt_df = None
            if alt_df is not None and alt_df.attrs.get("missing_ranges"):
                alt_df = None
            if alt_df is not None and not alt_df.empty:
                new_df = alt_df.copy()
                new_df["symbol"] = symbol

    if new_df is None or new_df.empty:
        print(f"Incremental intraday fetch returned no data for {symbol}")
        return False

    missing_ranges = new_df.attrs.get("missing_ranges")
    if missing_ranges:
        print(f"Incremental intraday fetch incomplete for {symbol}: {missing_ranges}")
        return False

    combined = pd.concat([df, new_df])
    combined = combined[~combined.index.duplicated(keep="last")].sort_index()
    combined.to_parquet(filepath, index=True)
    print(f"Updated {symbol}: +{len(combined) - len(df)} rows (total {len(combined)})")
    return True


def intraday_data(
    resolution: str,
    DAYS: int,
    total_chunks: int,
    end_date: datetime | None,
    historical_data_path=HISTORICAL_INTRADAY_DATA_PATH,
):
    failed_symbols = []
    os.makedirs(historical_data_path, exist_ok=True)
    if end_date is None:
        end_date = datetime.now(IST)

    symbols_list = collect_symbols(
        "/Users/sharmanjeurkar/Projects/SequenceAlpha/trades_acc1_baseline.csv"
    )
    if symbols_list:
        for s in symbols_list:
            last_date = check_existing_data(
                s, historical_data_path=historical_data_path
            )
            if last_date is not None:
                if _minutes_since_last(last_date, end_date) < 5:
                    print(f"{s} already up to date")
                    continue
                else:
                    filepath = os.path.join(historical_data_path, _safe_filename(s))
                    existing_df = pd.read_parquet(filepath)
                    success = increment_data(
                        s,
                        last_date,
                        end_date,
                        existing_df,
                        resolution=resolution,
                        historical_data_path=historical_data_path,
                    )
                    if not success:
                        failed_symbols.append(s)
                    time.sleep(3.0)
            else:
                success = bootstarp_symbol_history(
                    s,
                    resolution=resolution,
                    DAYS=DAYS,
                    total_chunks=total_chunks,
                    end_date=end_date,
                    historical_data_path=historical_data_path,
                )
                if not success:
                    failed_symbols.append(s)
                time.sleep(3.0)

        if failed_symbols:
            print("Failed symbols:", failed_symbols)
    else:
        print("Symbols list is empty")


if __name__ == "__main__":
    # symbols = collect_symbols(
    #     "/Users/sharmanjeurkar/Projects/SequenceAlpha/trades_acc1_baseline.csv"
    # )
    # if symbols:
    #     print(symbols[-1])

    intraday_data(resolution="5", DAYS=90, total_chunks=4, end_date=datetime.now(IST))
