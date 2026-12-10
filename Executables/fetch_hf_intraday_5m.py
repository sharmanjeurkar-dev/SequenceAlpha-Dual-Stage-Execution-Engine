"""
Streams 1-minute NSE equity data from Hugging Face
(xxparthparekhxx/indian-stock-market-minute-data) using HTTP range-read
row-group pruning (downloading only row groups containing our 401 Account 1
symbols), resamples 1-min -> 5-min OHLCV, and saves per-symbol parquets to
`Data/historical_data/intraday_data_hf/`.
"""

import os
import sys
from concurrent.futures import ThreadPoolExecutor
import fsspec
import pandas as pd
import pyarrow.parquet as pq

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, BASE_DIR)

from Data.historical_data.historical_data_scraper import _safe_filename

HF_BASE = "https://huggingface.co/datasets/xxparthparekhxx/indian-stock-market-minute-data/resolve/main/minute"
OUT_DIR = os.path.join(BASE_DIR, "Data", "historical_data", "intraday_data_hf")
os.makedirs(OUT_DIR, exist_ok=True)


def get_acc1_symbol_map() -> dict[str, list[str]]:
    """Maps raw HF symbol (e.g. 'PCJEWELLER') -> list of full NSE symbols (e.g. ['NSE:PCJEWELLER-EQ'])."""
    trades = pd.read_csv(os.path.join(BASE_DIR, "trades_acc1_baseline.csv"))
    sym_map: dict[str, list[str]] = {}
    for full_sym in trades["symbol"].dropna().unique():
        raw = full_sym.replace("NSE:", "").replace("-EQ", "").replace("-BE", "").strip().upper()
        sym_map.setdefault(raw, []).append(full_sym)
    return sym_map


def resample_1m_to_5m(df: pd.DataFrame, full_sym: str) -> pd.DataFrame:
    df = df.set_index("timestamp").sort_index()
    # Convert to naive UTC ms index matching Fyers parquet convention
    if df.index.tz is not None:
        df.index = df.index.tz_convert("UTC").tz_localize(None)
    ohlc = df.resample("5min", label="left", closed="left").agg(
        Open=("open", "first"),
        High=("high", "max"),
        Low=("low", "min"),
        Close=("close", "last"),
        Volume=("volume", "sum"),
    ).dropna(subset=["Open", "Close"])
    ohlc["symbol"] = full_sym
    ohlc.index.name = "Datetime"
    return ohlc


def process_shard(shard_idx: int, sym_map: dict[str, list[str]]) -> int:
    url = f"{HF_BASE}/train-{shard_idx:05d}.parquet"
    target_syms = set(sym_map.keys())
    cols = ["symbol", "timestamp", "open", "high", "low", "close", "volume"]
    min_ts = pd.Timestamp("2022-12-01", tz="UTC")

    # Skip symbols already saved on disk
    pending_syms = {
        raw for raw, fulls in sym_map.items()
        if any(not os.path.exists(os.path.join(OUT_DIR, _safe_filename(fs))) for fs in fulls)
    }
    if not pending_syms:
        return 0

    saved_count = 0
    sym_buffers: dict[str, list[pd.DataFrame]] = {}

    with fsspec.open(url, "rb") as f:
        pf = pq.ParquetFile(f)
        # Find row groups whose [min_sym, max_sym] range can contain any pending symbol
        matching_rgs = []
        for rg_idx in range(pf.num_row_groups):
            st = pf.metadata.row_group(rg_idx).column(0).statistics
            if st is None:
                matching_rgs.append(rg_idx)
                continue
            s_min, s_max = str(st.min).upper(), str(st.max).upper()
            if any(s_min <= s <= s_max for s in pending_syms):
                matching_rgs.append(rg_idx)

        print(f"  [Shard {shard_idx}] {len(matching_rgs)}/{pf.num_row_groups} row groups match pending symbols")

        for rg_idx in matching_rgs:
            tbl = pf.read_row_group(rg_idx, columns=cols)
            pdf = tbl.to_pandas()
            pdf["symbol"] = pdf["symbol"].astype(str).str.upper()
            pdf = pdf[pdf["symbol"].isin(pending_syms) & (pdf["timestamp"] >= min_ts)]
            if pdf.empty:
                continue
            for raw_sym, grp in pdf.groupby("symbol"):
                sym_buffers.setdefault(raw_sym, []).append(grp)

    # Resample and save each symbol found in this shard (merge if already exists from adjacent shard)
    for raw_sym, parts in sym_buffers.items():
        combined = pd.concat(parts, ignore_index=True)
        for full_sym in sym_map[raw_sym]:
            out_fp = os.path.join(OUT_DIR, _safe_filename(full_sym))
            df_5m = resample_1m_to_5m(combined, full_sym)
            if os.path.exists(out_fp):
                old_df = pd.read_parquet(out_fp)
                df_5m = pd.concat([old_df, df_5m])
                df_5m = df_5m[~df_5m.index.duplicated(keep="last")].sort_index()
            df_5m.to_parquet(out_fp, index=True)
            saved_count += 1

    print(f"  [Shard {shard_idx}] Saved/updated {saved_count} symbols")
    return saved_count


if __name__ == "__main__":
    sym_map = get_acc1_symbol_map()
    print(f"Target Account 1 symbols: {len(sym_map)} | Output: {OUT_DIR}")

    with ThreadPoolExecutor(max_workers=5) as ex:
        counts = list(ex.map(lambda i: process_shard(i, sym_map), range(10)))

    total_files = len([f for f in os.listdir(OUT_DIR) if f.endswith(".parquet")])
    print(f"\n✓ Done! Total 5-min HF parquets saved in {OUT_DIR}: {total_files}")
