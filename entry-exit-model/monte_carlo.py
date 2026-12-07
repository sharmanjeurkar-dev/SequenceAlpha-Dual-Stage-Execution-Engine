from datetime import time

import numpy as np
import pandas as pd


def day_slice_index_df(
    feat_df: pd.DataFrame,
    date: str,
    end_time: time = time(10, 15),
) -> pd.DataFrame | None:
    """
    slice the df for p[articular date and index them for the available timing s for montecarlo + minmax entry point
    """
    target_date = pd.to_datetime(date).date()
    out = feat_df[feat_df.index.date == target_date].copy()
    if out.empty:
        return None
    if end_time is not None:
        out = out[out.index.time <= end_time]
        if out.empty:
            return None
    out["t"] = range(len(out))
    return out


def simulate_trade_entry(
    day_df: pd.DataFrame,
    N=10000,
    ALPHA=0.10,  # 10% upside price path selection
    W=0.50,  # Weights for selection of paths amongst montecarlo and cvar
) -> tuple[str, float, float]:
    T = len(day_df)
    K = max(1, int(ALPHA * N))  # Number of paths
    SIGNAL = "BUY_NOW"

    Close = day_df["Close"].to_numpy()
    blended_drift_5m = day_df["blended_drift_5m"].to_numpy()
    vol_5m = day_df["vol_5m"].to_numpy()

    DAY_OPEN = day_df["Open"].iloc[0]
    vwap = day_df["vwap"].to_numpy()
    vol_ratio = day_df["vol_surge_ratio"].to_numpy()
    streak = 0
    slippage: float = 0.0005

    for t in range(T):
        m = (
            T - 1
        ) - t  # m = 0 at 10:45 hard stop at buy at whatever price at that time
        P_t = Close[t]
        mu_t = blended_drift_5m[t]
        sigma_t = max(vol_5m[t], 0.0005)

        if m == 0:
            P_fill = P_t * (1.0 + slippage)
            is_bps = ((P_fill - DAY_OPEN) / DAY_OPEN) * 10000.0
            return f"{SIGNAL}: deadline hit", P_fill, is_bps
        else:
            f_mean, P_wait, cwar = simulate_wait_price(
                N=N, P_t=P_t, m=m, W=W, K=K, mu_t=mu_t, sigma_t=sigma_t
            )
            if P_t <= P_wait:
                streak += 1
            else:
                streak = 0

            cond_streak = streak >= 2
            cond_momentum = P_t <= P_wait and P_t > vwap[t] and vol_ratio[t] >= 1.5

            if cond_streak:
                P_fill = P_t * (1.0 + slippage)
                is_bps = ((P_fill - DAY_OPEN) / DAY_OPEN) * 10000.0
                return f"{SIGNAL}: streak confirmation", P_fill, is_bps
            elif cond_momentum:
                P_fill = P_t * (1.0 + slippage)
                is_bps = ((P_fill - DAY_OPEN) / DAY_OPEN) * 10000.0
                return f"{SIGNAL}: momentum confirmation", P_fill, is_bps
            else:
                continue


def simulate_wait_price(
    N: int, P_t: float, m: int, W: float, K: int, mu_t: float, sigma_t: float
) -> tuple[float, float, float]:
    f = np.empty(N)
    for i in range(N):
        price = P_t
        min_price = np.inf

        for s in range(m):
            z = np.random.normal()
            r = mu_t + sigma_t * z
            price = price * np.exp(r)
            min_price = min(price, min_price)
        f[i] = min_price

    f_mean = f.mean()
    cwar = np.sort(f)[::-1][:K].mean()  # Minimax Worst-Case Tail

    P_wait = (
        (1 - W) * f_mean + W * cwar
    )  # Mean of ((mean Prices of all paths in monetecarlo) and (mean of prices with best possible chance of downside paths))
    return f_mean, P_wait, cwar


if __name__ == "__main__":
    import os
    import sys

    _THIS_DIR = os.path.dirname(os.path.abspath(__file__))
    _ROOT_DIR = os.path.abspath(os.path.join(_THIS_DIR, ".."))
    for _p in (_THIS_DIR, _ROOT_DIR):
        if _p not in sys.path:
            sys.path.insert(0, _p)

    from live_market_intraday_features import build_live_intraday_features
    from premarket_intraday_features import load_data

    # 1. Pick a symbol and grab up to 5 real entry dates from Account 1 baseline trades
    trades_path = os.path.join(_ROOT_DIR, "trades_acc1_baseline.csv")
    trades_df = pd.read_csv(trades_path)

    symbol = "NSE:PCJEWELLER-EQ"
    safe_symbol = symbol.replace(":", "_")
    sample_dates = (
        trades_df.loc[trades_df["symbol"] == symbol, "entry_date"]
        .drop_duplicates()
        .tail(5)
        .tolist()
    )

    # 2. Load 5-min data and build Chunk 1-3 features (sample tft_p50 = +4%)
    raw_df = load_data(safe_symbol)
    if raw_df is None:
        raise FileNotFoundError(f"Intraday parquet not found for {safe_symbol}")

    feat_df = build_live_intraday_features(raw_df, tft_p50=0.04)

    # 3. Replay each trade date through Chunk 4 + Chunk 5
    print(f"Testing {symbol} across {len(sample_dates)} trade dates:")
    print("-" * 65)
    for d in sample_dates:
        day_df = day_slice_index_df(feat_df, d)
        if day_df is None or len(day_df) < 2:
            print(f"{d} | Skipped (no intraday bars)")
            continue

        day_open = day_df["Open"].iloc[0]
        signal, p_fill, is_bps = simulate_trade_entry(day_df)
        print(
            f"{d} | {signal} | 9:15 Open: ₹{day_open:.2f} | "
            f"Fill: ₹{p_fill:.2f} | IS: {is_bps:+.2f} bps"
        )
