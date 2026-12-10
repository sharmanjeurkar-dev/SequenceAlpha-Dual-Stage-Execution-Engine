import os
import threading
from datetime import datetime

import pandas as pd

from Data.broker_data import download_symbols
from Data.broker_data.Fyersbrocker import FyersBrocker
from Data.historical_data.paths import (
    HISTORICAL_DATA_PATH,
    HISTORICAL_INTRADAY_DATA_PATH,
)
from Data.liquidity_screener import stocks_screener

broker = FyersBrocker()


def _safe_filename(symbol: str) -> str:
    return symbol.replace(":", "_") + ".parquet"


def save_histortrical_data(
    resolution: str,
    DAYS: int,
    total_chunks: int,
    end_date: datetime | None = None,
    historical_data_path: str = HISTORICAL_DATA_PATH,
):
    failed_symbols = []
    os.makedirs(historical_data_path, exist_ok=True)
    today = datetime.strftime(datetime.now(), "%Y-%m-%d")
    if end_date is None:
        end_date = datetime.now()

    symbol_records = download_symbols.get_symbols()
    if not symbol_records:
        print("No symbols found")
        return
    symbol_list = [s["symbol"] for s in symbol_records]

    snapshot, _ = stocks_screener.screener(
        symbols=symbol_list,
        as_of_date=today,
        lookback_days=90,
        min_avg_daily_value=210000000,
    )

    valid_symbols = snapshot["symbol"]

    for vs in valid_symbols:
        last_date = check_existing_data(vs, historical_data_path=historical_data_path)
        if last_date is not None:
            if last_date.date() == end_date.date():
                print(f"{vs} already up to date")
                continue
            else:
                filepath = os.path.join(historical_data_path, _safe_filename(vs))
                existing_df = pd.read_parquet(filepath)
                success = increment_data(
                    vs, last_date, end_date, existing_df, historical_data_path=historical_data_path
                )
                if not success:
                    failed_symbols.append(vs)
        else:
            success = bootstarp_symbol_history(
                vs,
                resolution=resolution,
                DAYS=DAYS,
                total_chunks=total_chunks,
                end_date=end_date,
                historical_data_path=historical_data_path,
            )
            if not success:
                failed_symbols.append(vs)

    if failed_symbols:
        print(f"{len(failed_symbols)} symbols failed: {failed_symbols}")
    return failed_symbols


def check_existing_data(symbol: str, historical_data_path: str = HISTORICAL_DATA_PATH):
    filepath = os.path.join(historical_data_path, _safe_filename(symbol))

    if not os.path.exists(filepath):
        return None

    try:
        df = pd.read_parquet(filepath, columns=["Close"])
        if len(df) == 0:
            return None
        return df.index.max()
    except Exception:
        try:
            df = pd.read_parquet(filepath)
            if len(df) == 0:
                return None
            return df.index.max()
        except Exception:
            return None


def bootstarp_symbol_history(
    symbol: str,
    resolution: str,
    DAYS: int,
    total_chunks: int,
    end_date: datetime | None = None,
    historical_data_path: str = HISTORICAL_DATA_PATH,
):
    os.makedirs(historical_data_path, exist_ok=True)
    filepath = os.path.join(historical_data_path, _safe_filename(symbol))

    if end_date is None:
        end_date = datetime.now()

    try:
        df = broker.scrape_data(
            symbol=symbol,
            resolution=resolution,
            end_date=end_date,
            DAYS=DAYS,
            total_chunks=total_chunks,
        )
    except Exception as e:
        print(f"Bootstrap failed for {symbol}: {e}")
        df = None
    if df is not None and df.attrs.get("missing_ranges"):
        df = None

    if df is None or df.empty:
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
                    DAYS=DAYS,
                    total_chunks=total_chunks,
                )
            except Exception as e:
                print(f"Bootstrap alternate symbol {alt_sym} failed: {e}")
                alt_df = None
            if alt_df is not None and alt_df.attrs.get("missing_ranges"):
                alt_df = None
            if alt_df is not None and not alt_df.empty:
                df = alt_df.copy()
                df["symbol"] = symbol

    if df is None or df.empty:
        print(f"Bootstrap returned no data for {symbol}")
        return False

    df.to_parquet(filepath, index=True)
    print(f"Bootstrapped {symbol}: {len(df)} rows saved to {filepath}")
    return True


def increment_data(
    symbol: str,
    last_date,
    end_date: datetime,
    df: pd.DataFrame,
    historical_data_path: str = HISTORICAL_DATA_PATH,
):
    os.makedirs(historical_data_path, exist_ok=True)
    filepath = os.path.join(historical_data_path, _safe_filename(symbol))

    diff = (end_date.date() - last_date.date()).days
    if diff <= 0:
        return True

    lookback_days = max(diff + 3, 5)
    try:
        new_df = broker.get_recent_history(
            symbol=symbol,
            as_of_date=end_date.strftime("%Y-%m-%d"),
            lookback_days=lookback_days,
        )
    except Exception:
        new_df = None

    if new_df is None or new_df.empty:
        alt_sym = None
        if symbol.endswith("-EQ"):
            alt_sym = symbol[:-3] + "-BE"
        elif symbol.endswith("-BE"):
            alt_sym = symbol[:-3] + "-EQ"

        if alt_sym:
            try:
                alt_df = broker.get_recent_history(
                    symbol=alt_sym,
                    as_of_date=end_date.strftime("%Y-%m-%d"),
                    lookback_days=lookback_days,
                )
            except Exception:
                alt_df = None
            if alt_df is not None and not alt_df.empty:
                new_df = alt_df.copy()
                new_df["symbol"] = symbol

    if new_df is None or new_df.empty:
        try:
            import requests
            raw_ticker = symbol.replace("NSE:", "").replace("-EQ", "").replace("-BE", "")
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{raw_ticker}.NS?interval=1d&range=7d"
            headers = {"User-Agent": "Mozilla/5.0"}
            resp = requests.get(url, headers=headers, timeout=4)
            if resp.status_code == 200:
                data = resp.json().get("chart", {}).get("result", [{}])[0]
                timestamps = data.get("timestamp", [])
                quotes = data.get("indicators", {}).get("quote", [{}])[0]
                if timestamps and quotes.get("close"):
                    yf_df = pd.DataFrame(
                        {
                            "Open": quotes.get("open"),
                            "High": quotes.get("high"),
                            "Low": quotes.get("low"),
                            "Close": quotes.get("close"),
                            "Volume": quotes.get("volume"),
                            "symbol": symbol,
                        },
                        index=pd.to_datetime(timestamps, unit="s").normalize(),
                    ).dropna(subset=["Close"])
                    if not yf_df.empty:
                        new_df = yf_df
        except Exception:
            pass

    if new_df is not None and not new_df.empty:
        final_df = pd.concat((df, new_df), axis=0)
        final_df = final_df[~final_df.index.duplicated(keep="last")]
        final_df = final_df.sort_index()
        final_df.to_parquet(filepath)
        return True
    else:
        return False


BENCHMARK_SYMBOL = "NSE:NIFTY50-INDEX"


def update_nasdaq_benchmark(
    end_date: datetime = None, historical_data_path: str = HISTORICAL_DATA_PATH
) -> bool:
    """
    Updates NASDAQ_NDX-INDEX.parquet using Yahoo Finance daily chart API.
    Ensures NASDAQ 100 historical data is kept up-to-date alongside NIFTY 50.
    """
    import requests

    if end_date is None:
        end_date = datetime.now()

    filepath = os.path.join(historical_data_path, "NASDAQ_NDX-INDEX.parquet")
    existing_df = pd.DataFrame()
    if os.path.exists(filepath):
        try:
            existing_df = pd.read_parquet(filepath)
        except Exception:
            pass

    try:
        url = "https://query1.finance.yahoo.com/v8/finance/chart/%5ENDX?interval=1d&range=1mo"
        headers = {"User-Agent": "Mozilla/5.0"}
        resp = requests.get(url, headers=headers, timeout=5)
        if resp.status_code == 200:
            data = resp.json().get("chart", {}).get("result", [{}])[0]
            timestamps = data.get("timestamp", [])
            quotes = data.get("indicators", {}).get("quote", [{}])[0]
            if timestamps and quotes.get("close"):
                new_df = pd.DataFrame(
                    {
                        "Open": quotes.get("open"),
                        "High": quotes.get("high"),
                        "Low": quotes.get("low"),
                        "Close": quotes.get("close"),
                        "Volume": quotes.get("volume"),
                        "symbol": "NASDAQ:NDX-INDEX",
                    },
                    index=pd.to_datetime(timestamps, unit="s").normalize(),
                )
                new_df = new_df.dropna(subset=["Close"])
                if not existing_df.empty:
                    final_df = pd.concat([existing_df, new_df], axis=0)
                    final_df = final_df[~final_df.index.duplicated(keep="last")]
                    final_df = final_df.sort_index()
                else:
                    final_df = new_df
                final_df.to_parquet(filepath)
                print(f"NASDAQ_NDX-INDEX updated up to {final_df.index.max().date()}")
                return True
    except Exception as e:
        print(f"Failed to update NASDAQ index: {e}")
    return False


_eod_update_lock = threading.Lock()
_is_eod_updating = False


def update_all_parquet_data(
    end_date: datetime | None = None,
    verbose: bool = True,
    rate_limit_delay: float = 0.0,
    max_workers: int = 6,
    historical_data_path: str = HISTORICAL_DATA_PATH,
) -> dict:
    """
    Automated EOD After-Market Parquet Updater:
    1. Updates NIFTY 50 and NASDAQ 100 benchmarks to current date.
    2. Scans all symbol parquet files in Data/historical_data/data/daily/*.parquet.
    3. Fetches missing daily candles in parallel via `increment_data()`.
    """
    global _is_eod_updating
    import glob
    import time
    from concurrent.futures import ThreadPoolExecutor

    with _eod_update_lock:
        if _is_eod_updating:
            if verbose:
                print("[EOD Parquet Updater] An update job is already in progress. Skipping duplicate request.")
            return {"status": "in_progress"}
        _is_eod_updating = True

    try:
        if end_date is None:
            end_date = datetime.now()

        today_date = end_date.date()
        os.makedirs(historical_data_path, exist_ok=True)

        # 0. Pre-flight check: Verify broker authentication
        if not broker.is_authenticated():
            err_msg = (
                "❌ [EOD Parquet Update Aborted] Fyers API authentication failed. "
                "The session token in access_token.env is expired or invalid. "
                "Please run 'python auth/auth.py' to authenticate."
            )
            if verbose:
                print(f"[{datetime.now().strftime('%H:%M:%S')}] {err_msg}")
            return {
                "status": "auth_failed",
                "error": err_msg,
                "as_of_date": str(today_date),
                "total_symbols": 0,
                "updated": 0,
                "already_up_to_date": 0,
                "failed": 0,
                "failed_symbols": [],
            }

        # 1. Update benchmarks
        if verbose:
            print(f"[{datetime.now().strftime('%H:%M:%S')}] Updating benchmarks (NIFTY 50 & NASDAQ 100)...")
        nifty_ok = bool(
            save_benchmark_data(
                resolution="1D",
                DAYS=365,
                total_chunks=15,
                end_date=end_date,
                historical_data_path=historical_data_path,
            )
        )
        nasdaq_ok = bool(
            update_nasdaq_benchmark(
                end_date=end_date, historical_data_path=historical_data_path
            )
        )

        # 2. Find all symbol parquet files
        files = glob.glob(os.path.join(historical_data_path, "*.parquet"))
        benchmarks = {"NSE_NIFTY50-INDEX.parquet", "NASDAQ_NDX-INDEX.parquet"}
        symbol_files = [f for f in files if os.path.basename(f) not in benchmarks]

        total_files = len(symbol_files)
        updated_count = 0
        already_up_to_date = 0
        failed_symbols = []
        if not nifty_ok:
            failed_symbols.append(BENCHMARK_SYMBOL)
            if verbose:
                print(f"⚠️ Benchmark update failed for {BENCHMARK_SYMBOL}")
        if not nasdaq_ok:
            failed_symbols.append("NASDAQ:NDX-INDEX")
            if verbose:
                print("⚠️ Benchmark update failed for NASDAQ:NDX-INDEX")

        if verbose:
            print(f"[{datetime.now().strftime('%H:%M:%S')}] Found {total_files} stock parquet files to check as of {today_date} (using {max_workers} parallel workers).")

        def _update_single_file(fp):
            fname = os.path.basename(fp)
            sym = fname.replace(".parquet", "").replace("_", ":")
            try:
                df = pd.read_parquet(fp)
                if df.empty or len(df) == 0:
                    return (sym, "empty", None)
                last_date = df.index.max()
                if last_date.date() >= today_date:
                    return (sym, "already_up_to_date", last_date.date())

                if rate_limit_delay > 0:
                    time.sleep(rate_limit_delay)
                success = increment_data(
                    sym, last_date, end_date, df, historical_data_path=historical_data_path
                )
                if success:
                    return (sym, "updated", last_date.date())
                else:
                    return (sym, "failed", "no_data")
            except PermissionError as pe:
                return (sym, "auth_error", str(pe))
            except Exception as e:
                return (sym, "failed", str(e))

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            results = list(executor.map(_update_single_file, symbol_files))

        for res in results:
            sym, status, info = res
            if status == "updated":
                updated_count += 1
                if verbose and (updated_count % 50 == 0 or updated_count <= 5):
                    print(f"[{datetime.now().strftime('%H:%M:%S')}] ({updated_count} updated) {sym} advanced from {info} -> {today_date}")
            elif status == "already_up_to_date":
                already_up_to_date += 1
            elif status == "failed":
                failed_symbols.append(sym)
                if verbose and len(failed_symbols) <= 5:
                    print(f"Could not update {sym}: {info}")
            elif status == "auth_error":
                err_msg = f"❌ [EOD Parquet Update Aborted] Authentication error during update: {info}"
                if verbose:
                    print(f"[{datetime.now().strftime('%H:%M:%S')}] {err_msg}")
                return {
                    "status": "auth_failed",
                    "error": str(info),
                    "as_of_date": str(today_date),
                    "total_symbols": total_files,
                    "updated": updated_count,
                    "already_up_to_date": already_up_to_date,
                    "failed": len(failed_symbols) + 1,
                    "failed_symbols": failed_symbols + [sym],
                }

        summary = {
            "as_of_date": str(today_date),
            "benchmarks": {"nifty": nifty_ok, "nasdaq": nasdaq_ok},
            "total_symbols": total_files,
            "updated": updated_count,
            "already_up_to_date": already_up_to_date,
            "failed": len(failed_symbols),
            "failed_symbols": failed_symbols[:20],
        }
        if verbose:
            print(
                f"[{datetime.now().strftime('%H:%M:%S')}] Parquet EOD Update Complete: "
                f"{updated_count} updated, {already_up_to_date} up to date, {len(failed_symbols)} failed."
            )
    finally:
        with _eod_update_lock:
            _is_eod_updating = False

    return summary


def save_benchmark_data(
    resolution: str,
    DAYS: int,
    total_chunks: int,
    end_date: datetime = None,
    historical_data_path: str = HISTORICAL_DATA_PATH,
):
    """
    Fetches/updates the market benchmark (Nifty 50) using the exact same
    bootstrap-or-increment logic as every regular stock, so it stays in
    sync with the rest of the historical data store. Called separately
    from save_historical_data since the benchmark isn't part of the
    screened universe and shouldn't go through liquidity screening.
    """
    if end_date is None:
        end_date = datetime.now()

    last_date = check_existing_data(BENCHMARK_SYMBOL, historical_data_path=historical_data_path)

    if last_date is not None:
        if last_date.date() == end_date.date():
            print(f"{BENCHMARK_SYMBOL} already up to date")
            return True
        filepath = os.path.join(historical_data_path, _safe_filename(BENCHMARK_SYMBOL))
        existing_df = pd.read_parquet(filepath)
        success = increment_data(
            BENCHMARK_SYMBOL,
            last_date,
            end_date,
            existing_df,
            historical_data_path=historical_data_path,
        )
        if not success:
            try:
                import requests
                url = "https://query1.finance.yahoo.com/v8/finance/chart/%5ENSEI?interval=1d&range=1mo"
                headers = {"User-Agent": "Mozilla/5.0"}
                resp = requests.get(url, headers=headers, timeout=5)
                if resp.status_code == 200:
                    data = resp.json().get("chart", {}).get("result", [{}])[0]
                    timestamps = data.get("timestamp", [])
                    quotes = data.get("indicators", {}).get("quote", [{}])[0]
                    if timestamps and quotes.get("close"):
                        new_df = pd.DataFrame(
                            {
                                "Open": quotes.get("open"),
                                "High": quotes.get("high"),
                                "Low": quotes.get("low"),
                                "Close": quotes.get("close"),
                                "Volume": quotes.get("volume"),
                                "symbol": BENCHMARK_SYMBOL,
                            },
                            index=pd.to_datetime(timestamps, unit="s").normalize(),
                        ).dropna(subset=["Close"])
                        final_df = pd.concat([existing_df, new_df], axis=0)
                        final_df = final_df[~final_df.index.duplicated(keep="last")].sort_index()
                        final_df.to_parquet(filepath)
                        print(f"NIFTY 50 updated via Yahoo fallback up to {final_df.index.max().date()}")
                        return True
            except Exception as ye:
                print(f"Yahoo fallback failed for NIFTY: {ye}")
        return success
    else:
        return bootstarp_symbol_history(
            BENCHMARK_SYMBOL,
            resolution=resolution,
            DAYS=DAYS,
            total_chunks=total_chunks,
            end_date=end_date,
            historical_data_path=historical_data_path,
        )


if __name__ == "__main__":
    import sys
    if "--benchmark-only" in sys.argv:
        result = save_benchmark_data(resolution="1D", DAYS=365, total_chunks=15)
        print("Benchmark update result:", result)
    else:
        summary = update_all_parquet_data()
        print("Summary:", summary)
