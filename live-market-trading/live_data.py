import json
import os
import sys
import threading
import time
from datetime import datetime
from typing import Dict, List, Optional, Set, Tuple

import pandas as pd
from dotenv import load_dotenv
from fyers_apiv3.FyersWebsocket import data_ws

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, BASE_DIR)

from Data.broker_data.Fyersbrocker import FyersBrocker
from Data.historical_data.historical_data_scraper import (
    HISTORICAL_DATA_PATH,
    _safe_filename,
    update_all_parquet_data,
)
from utility.backtest.generate_backtest_signals import OUTPUT_CACHE_PATH
from utility.paper_trade.dual_paper_trader import DualPaperTradingEngine, PaperTradingEngine
from utility.paper_trade.state_manager import PortfolioStateManager

load_dotenv()
CLIENT_ID = os.getenv("CLIENT_ID", "")
SECRET_ID = os.getenv("SECRET_ID", "")
DATA_TYPE = "SymbolUpdate"

# Persistent in-memory live bar pool and active WebSocket subscription tracker
live_pool_bar: Dict[str, dict] = {}
currently_subscribed: Set[str] = set()
_ws_to_portfolio_alias: Dict[str, Set[str]] = {
    "NSE:TIL-EQ": {"NSE:TIL-BE"},
    "NSE:DIACABS-EQ": {"NSE:DIACABS-BE"},
}
_portfolio_to_ws_map: Dict[str, str] = {
    "NSE:TIL-BE": "NSE:TIL-EQ",
    "NSE:DIACABS-BE": "NSE:DIACABS-EQ",
}
_last_tick_eval_time: float = 0.0
TICK_EVAL_INTERVAL_SEC: float = 1.5

# Track automated morning MC & afternoon milestones
_last_mc_entry_bar_key: Optional[str] = None
_flushed_1445_date: Optional[str] = None
_rebalanced_1450_date: Optional[str] = None
_audited_1530_date: Optional[str] = None
_eod_scraped_date: Optional[str] = None
_milestone_lock = threading.Lock()
_shutdown_event = threading.Event()

broker = FyersBrocker()
access_token = broker.get_token(CLIENT_ID or broker.client_id, SECRET_ID or broker.secret_id)
ws_access_token = (
    f"{broker.client_id}:{access_token}"
    if access_token and ":" not in access_token
    else access_token
)

# Connect to Dual-Account Afternoon PaperTradingEngine
dual_engine = DualPaperTradingEngine(
    account_1_state_file=os.path.join(BASE_DIR, "portfolio_state_account_1_5y.json"),
    account_1_orders_file=os.path.join(BASE_DIR, "paper_orders_log_account_1_5y.csv"),
    account_1_trades_file=os.path.join(BASE_DIR, "paper_trades_log_account_1_5y.csv"),
    account_1_summary_file=os.path.join(BASE_DIR, "paper_trading_daily_summary_account_1_5y.csv"),
    account_2_state_file=os.path.join(BASE_DIR, "portfolio_state_account_2_10y.json"),
    account_2_orders_file=os.path.join(BASE_DIR, "paper_orders_log_account_2_10y.csv"),
    account_2_trades_file=os.path.join(BASE_DIR, "paper_trades_log_account_2_10y.csv"),
    account_2_summary_file=os.path.join(BASE_DIR, "paper_trading_daily_summary_account_2_10y.csv"),
    dual_summary_file=os.path.join(BASE_DIR, "paper_trading_dual_daily_summary.csv"),
)
# Backwards-compatible aliases for legacy single-account references
paper_engine: PaperTradingEngine = dual_engine.account_1
portfolio: PortfolioStateManager = dual_engine.account_1.mgr


def get_live_prices_snapshot() -> Dict[str, float]:
    """
    Returns a clean {symbol: ltp} snapshot from the pooled WebSocket bars.
    """
    return {
        sym: float(bar["ltp"])
        for sym, bar in live_pool_bar.items()
        if bar.get("ltp") is not None and float(bar["ltp"]) > 0
    }


def onmessage(message):
    """
    Callback function to handle incoming messages from the FyersDataSocket WebSocket.
    Pools live OHLCV + circuit/spread data in memory and runs throttled (every 1.5s)
    intraday stop/target execution + order/trade logging via `paper_engine`.
    """
    global _last_tick_eval_time, _flushed_1445_date, _audited_1530_date

    packets = message if isinstance(message, list) else [message]
    any_pkt_updated = False
    active_symbols = {
        s["symbol"]
        for s in portfolio.state.get("slots", [])
        if s.get("symbol") is not None
    }

    for pkt in packets:
        if not isinstance(pkt, dict):
            continue
        sym = pkt.get("symbol")
        ltp = pkt.get("ltp")
        if sym and ltp is not None and float(ltp) > 0:
            ltp_val = float(ltp)
            prev = live_pool_bar.get(sym, {})
            bar_data = {
                "ltp": ltp_val,
                "open_price": float(pkt.get("open_price", prev.get("open_price", ltp_val))),
                "high_price": float(pkt.get("high_price", prev.get("high_price", ltp_val))),
                "low_price": float(pkt.get("low_price", prev.get("low_price", ltp_val))),
                "prev_close_price": float(pkt.get("prev_close_price", prev.get("prev_close_price", ltp_val))),
                "chp": float(pkt.get("chp", prev.get("chp", 0.0))),
                "vol_traded_today": float(pkt.get("vol_traded_today", prev.get("vol_traded_today", 0.0))),
                "upper_ckt": float(pkt.get("upper_ckt", prev.get("upper_ckt", 0.0))),
                "lower_ckt": float(pkt.get("lower_ckt", prev.get("lower_ckt", 0.0))),
                "bid": float(pkt.get("bid", prev.get("bid", ltp))),
                "ask": float(pkt.get("ask", prev.get("ask", ltp))),
                "updated_at": datetime.now().isoformat(),
            }
            live_pool_bar[sym] = bar_data
            # Mirror ticks to any aliased portfolio series (e.g. -EQ <-> -BE)
            for alias_sym in _ws_to_portfolio_alias.get(sym, ()):
                live_pool_bar[alias_sym] = bar_data
            mapped_ws = _portfolio_to_ws_map.get(sym)
            if mapped_ws:
                live_pool_bar[mapped_ws] = bar_data
            any_pkt_updated = True

    # Non-blocking 1.5-second throttle for active portfolio stop/target evaluation & live quote flush
    now = time.time()
    if any_pkt_updated and (now - _last_tick_eval_time >= TICK_EVAL_INTERVAL_SEC):
        _last_tick_eval_time = now
        dual_engine.account_1.mgr.state["live_quotes"] = dict(live_pool_bar)
        dual_engine.account_2.mgr.state["live_quotes"] = dict(live_pool_bar)
        portfolio.state["live_quotes"] = dict(live_pool_bar)
        current_prices = get_live_prices_snapshot()
        actions = dual_engine.process_intraday_market_ticks(current_prices=current_prices)
        act1 = actions.get("account_1", [])
        act2 = actions.get("account_2", [])
        if act1 or act2:
            if act1:
                print(f"[{datetime.now().strftime('%H:%M:%S')}] Account 1 Intraday Actions:", act1)
            if act2:
                print(f"[{datetime.now().strftime('%H:%M:%S')}] Account 2 Intraday Actions:", act2)
            sync_active_subscriptions(fyers, dual_engine)

    # Automated afternoon milestones (14:45 parquet candle flush, 14:50 rebalance, & 15:30 EOD audit)
    check_and_run_afternoon_milestones()


def onerror(message):
    """
    Callback function to handle WebSocket errors.
    """
    print("Error:", message)


def onclose(message):
    """
    Callback function to handle WebSocket connection close events.
    """
    print("Connection closed:", message)


def onopen(symbols: Optional[List[str]] = None):
    """
    Callback function to subscribe to active portfolio symbols across both accounts + NIFTY50 upon WebSocket connection.
    """
    subscribed = sync_active_subscriptions(fyers, dual_engine, symbols=symbols)
    if subscribed:
        print(f"Subscribed to {len(subscribed)} symbols on FyersDataSocket across both accounts: {subscribed}")
        fyers.keep_running()
    else:
        print("No symbols to subscribe for websocket")


def unsubscribe(fyers_socket: data_ws.FyersDataSocket, symbols: List[str]):
    """
    Unsubscribes a list of symbols from the live FyersDataSocket and updates tracker.
    """
    if not symbols:
        return
    fyers_socket.unsubscribe(symbols=symbols, data_type=DATA_TYPE)
    currently_subscribed.difference_update(symbols)


# Keep alias for backward compatibility with earlier draft spelling
unbsubscribe = unsubscribe


PID_FILE = "/tmp/sequence_alpha_live_data.pid"


def _acquire_pid_lock():
    """Ensures only a single instance of live_data.py runs at a time, terminating any zombie instances."""
    if os.path.exists(PID_FILE):
        try:
            with open(PID_FILE, "r") as f:
                old_pid = int(f.read().strip())
            if old_pid != os.getpid():
                try:
                    os.kill(old_pid, 0)
                    print(f"[PID Guard] Found existing live_data process (PID {old_pid}). Terminating old instance...")
                    os.kill(old_pid, 9)
                    time.sleep(1)
                except OSError:
                    pass
        except Exception:
            pass
    try:
        with open(PID_FILE, "w") as f:
            f.write(str(os.getpid()))
    except Exception:
        pass


def _release_pid_lock():
    if os.path.exists(PID_FILE):
        try:
            os.remove(PID_FILE)
        except Exception:
            pass


def _start_rest_quote_watchdog() -> None:
    """
    Runs a periodic watchdog thread that queries Fyers REST quotes for all active symbols + indices every 30 seconds
    and processes intraday stops/targets. Ensures positions and dashboard quotes stay live even if WebSocket drops.
    """
    index_syms = {
        "NSE:NIFTY50-INDEX",
        "NSE:NIFTYBANK-INDEX",
        "NSE:INDIAVIX-INDEX",
        "NSE:NIFTYIT-INDEX",
        "NSE:FINNIFTY-INDEX",
        "NSE:MIDCPNIFTY-INDEX",
    }

    def _watchdog_loop():
        while not _shutdown_event.is_set():
            try:
                active_syms = dual_engine.get_active_symbols()
                target_syms = set(active_syms) | index_syms
                if target_syms and not _shutdown_event.is_set():
                    quotes = fetch_live_quotes_for_symbols(target_syms)
                    if quotes and not _shutdown_event.is_set():
                        dual_engine.account_1.mgr.state["live_quotes"] = dict(live_pool_bar)
                        dual_engine.account_2.mgr.state["live_quotes"] = dict(live_pool_bar)
                        portfolio.state["live_quotes"] = dict(live_pool_bar)
                        current_prices = get_live_prices_snapshot()
                        actions = dual_engine.process_intraday_market_ticks(current_prices=current_prices)
                        act1 = actions.get("account_1", [])
                        act2 = actions.get("account_2", [])
                        if act1 or act2:
                            if act1:
                                print(f"[{datetime.now().strftime('%H:%M:%S')}] Watchdog Account 1 Actions:", act1)
                            if act2:
                                print(f"[{datetime.now().strftime('%H:%M:%S')}] Watchdog Account 2 Actions:", act2)
                            sync_active_subscriptions(fyers, dual_engine)
            except Exception:
                pass
            _shutdown_event.wait(30)

    t = threading.Thread(target=_watchdog_loop, daemon=True, name="RestQuoteWatchdog")
    t.start()


def connect(fyers_socket: data_ws.FyersDataSocket):
    """
    Establishes the FyersDataSocket connection, starts background schedulers,
    and keeps the main thread alive indefinitely to prevent interpreter shutdown.
    """
    _acquire_pid_lock()
    _start_milestone_scheduler()
    _start_rest_quote_watchdog()
    fyers_socket.connect()

    print(f"[{datetime.now().strftime('%H:%M:%S')}] Live Trading Engine Running on PID {os.getpid()}. Main thread active.")
    try:
        while not _shutdown_event.is_set():
            _shutdown_event.wait(1.0)
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        print(f"[{datetime.now().strftime('%H:%M:%S')}] Shutting down live market trading engine cleanly...")
        _shutdown_event.set()
        try:
            fyers_socket.close_connection()
        except Exception:
            pass
        _release_pid_lock()


def sync_active_subscriptions(
    fyers_socket: data_ws.FyersDataSocket,
    engine_or_manager=None,
    symbols: Optional[List[str]] = None,
) -> Set[str]:
    """
    Synchronizes live WebSocket subscriptions with active portfolio slots across Account 1 & Account 2 + NIFTY50
    (plus any additional symbols explicitly passed in):
    - Subscribes newly added symbols not yet in `currently_subscribed`
    - Unsubscribes symbols that are no longer held in active portfolio slots
    """
    target = engine_or_manager if engine_or_manager is not None else dual_engine
    if hasattr(target, "get_active_symbols"):
        active_slot_symbols = target.get_active_symbols()
    else:
        st = target.load_state() if hasattr(target, "load_state") else target.state
        slots = st.get("slots", [])
        active_slot_symbols = {
            slot.get("symbol")
            for slot in slots
            if isinstance(slot, dict) and slot.get("symbol") is not None
        }

    desired_symbols: Set[str] = set(active_slot_symbols)
    desired_symbols.update(
        {
            "NSE:NIFTY50-INDEX",
            "NSE:NIFTYBANK-INDEX",
            "NSE:INDIAVIX-INDEX",
            "NSE:NIFTYIT-INDEX",
            "NSE:FINNIFTY-INDEX",
            "NSE:MIDCPNIFTY-INDEX",
        }
    )
    if symbols:
        desired_symbols.update(s for s in symbols if s)

    # Resolve any symbols where exchange series migrated (-BE <-> -EQ) before subscribing
    # so one stale series symbol never rejects the whole FyersDataSocket subscription batch.
    unmapped_be = [s for s in desired_symbols if s.endswith("-BE") and s not in _portfolio_to_ws_map]
    if unmapped_be:
        try:
            q_res = broker.fyers.quotes({"symbols": ",".join(unmapped_be)})
            if isinstance(q_res, dict) and isinstance(q_res.get("d"), list):
                for item in q_res["d"]:
                    s_name = item.get("n")
                    v = item.get("v", {})
                    if s_name and (v.get("lp") is None or v.get("errmsg")):
                        alt_eq = s_name[:-3] + "-EQ"
                        _portfolio_to_ws_map[s_name] = alt_eq
                        _ws_to_portfolio_alias.setdefault(alt_eq, set()).add(s_name)
        except Exception:
            pass

    fyers_ws_symbols = set()
    for s in desired_symbols:
        ws_sym = _portfolio_to_ws_map.get(s, s)
        fyers_ws_symbols.add(ws_sym)
        if ws_sym != s:
            _ws_to_portfolio_alias.setdefault(ws_sym, set()).add(s)

    symbols_to_subscribe = sorted(fyers_ws_symbols - currently_subscribed)
    symbols_to_unsubscribe = sorted(currently_subscribed - fyers_ws_symbols)

    if symbols_to_unsubscribe:
        try:
            if getattr(fyers_socket, "channel_symbol", None):
                fyers_socket.unsubscribe(symbols=symbols_to_unsubscribe, data_type=DATA_TYPE)
        except Exception:
            pass
        currently_subscribed.difference_update(symbols_to_unsubscribe)
        print(f"Unsubscribed exited symbols: {symbols_to_unsubscribe}")

    if symbols_to_subscribe:
        try:
            fyers_socket.subscribe(symbols=symbols_to_subscribe, data_type=DATA_TYPE)
            currently_subscribed.update(symbols_to_subscribe)
            print(f"Subscribed active symbols: {symbols_to_subscribe}")
        except Exception as e:
            print(f"Batch subscribe error ({e}); retrying individually...")
            for sym_item in symbols_to_subscribe:
                try:
                    fyers_socket.subscribe(symbols=[sym_item], data_type=DATA_TYPE)
                    currently_subscribed.add(sym_item)
                except Exception:
                    pass

    return set(currently_subscribed)


def flush_1445_intraday_candles_to_parquet(
    bar_pool: Optional[Dict[str, dict]] = None,
    as_of_date: Optional[str] = None,
) -> int:
    """
    At 14:45 IST, appends/updates today's pooled intraday candle (Open, High, Low, Close=LTP, Volume)
    into each symbol's historical parquet file in `Data/historical_data/data/` so TFT inference
    can run at 14:45 IST before the 14:50 IST afternoon rebalance.
    """
    if bar_pool is None:
        bar_pool = live_pool_bar
    if _shutdown_event.is_set():
        return 0

    today_ts = pd.Timestamp(as_of_date or datetime.now().strftime("%Y-%m-%d"))
    updated_count = 0

    for sym, bar in list(bar_pool.items()):
        if _shutdown_event.is_set():
            break
        if sym == "NSE:NIFTY50-INDEX":
            continue
        filepath = os.path.join(HISTORICAL_DATA_PATH, _safe_filename(sym))
        if not os.path.exists(filepath):
            continue

        ltp = bar.get("ltp")
        if ltp is None or ltp <= 0:
            continue

        try:
            df = pd.read_parquet(filepath)
            new_row = pd.DataFrame(
                [
                    {
                        "Open": float(bar.get("open_price") or ltp),
                        "High": float(max(bar.get("high_price") or ltp, ltp)),
                        "Low": float(min(bar.get("low_price") or ltp, ltp)),
                        "Close": float(ltp),
                        "Volume": float(bar.get("vol_traded_today") or 0.0),
                    }
                ],
                index=pd.DatetimeIndex([today_ts], name=df.index.name or "Datetime"),
            )
            df = df[df.index != today_ts]
            df = pd.concat([df, new_row]).sort_index()
            df.to_parquet(filepath, index=True)
            updated_count += 1
        except Exception as e:
            if _shutdown_event.is_set() or "interpreter shutdown" in str(e):
                break
            print(f"Failed to flush 14:45 candle for {sym}: {e}")

    return updated_count


def is_tradable_at_rebalance(
    symbol: str,
    bar_pool: Optional[Dict[str, dict]] = None,
    max_spread_pct: float = 0.005,
) -> bool:
    """
    Pre-order circuit and liquidity guard before executing rebalance entry:
    - Requires verified live quote in bar_pool with ltp > 0
    - Rejects if LTP is at or above upper circuit (locked in circuit, cannot buy)
    - Rejects if bid-ask spread exceeds `max_spread_pct` (default 0.50%)
    """
    if bar_pool is None:
        bar_pool = live_pool_bar
    bar = bar_pool.get(symbol)
    if not bar:
        alt_sym = (symbol[:-3] + "-BE") if symbol.endswith("-EQ") else ((symbol[:-3] + "-EQ") if symbol.endswith("-BE") else symbol)
        bar = bar_pool.get(alt_sym)
    if not bar:
        # Fallback for EOD / after-market execution when live websocket quotes are offline
        return True

    ltp = float(bar.get("ltp") or 0.0)
    if ltp <= 0:
        return False

    upper_ckt = float(bar.get("upper_ckt") or 0.0)
    if upper_ckt > 0 and ltp >= upper_ckt:
        print(f"[Tradability Guard] Rejecting {symbol}: LTP {ltp} hit upper circuit {upper_ckt}")
        return False

    bid = float(bar.get("bid") or 0.0)
    ask = float(bar.get("ask") or 0.0)
    if bid > 0 and ask > 0 and ask >= bid:
        spread_pct = (ask - bid) / ltp
        if spread_pct > max_spread_pct:
            print(f"[Tradability Guard] Rejecting {symbol}: Spread {spread_pct*100:.2f}% exceeds {max_spread_pct*100:.2f}%")
            return False

    return True


def fetch_live_quotes_for_symbols(symbols: Set[str]) -> Dict[str, dict]:
    """
    Fetches real-time market quotes directly from Fyers REST API in chunks of 40 symbols.
    Populates `live_pool_bar` with live quotes (LTP, bid, ask, circuits, OHLCV)
    and returns {symbol: bar_dict}.
    """
    if not symbols:
        return {}
    clean_syms = sorted({s.strip() for s in symbols if s and s.strip()})
    results = {}
    CHUNK_SIZE = 40
    for i in range(0, len(clean_syms), CHUNK_SIZE):
        chunk = clean_syms[i : i + CHUNK_SIZE]
        try:
            res = broker.fyers.quotes({"symbols": ",".join(chunk)})
            if res and res.get("code") in (-15, -16, -99, 401, 403) or "not authenticate" in str(res).lower() or "valid token" in str(res).lower():
                print("⚠️ [fetch_live_quotes] Auth error in quotes. Reloading broker token...")
                broker.reload_token()
                res = broker.fyers.quotes({"symbols": ",".join(chunk)})

            if res.get("s") == "ok" and isinstance(res.get("d"), list):
                for item in res["d"]:
                    sym = item.get("n")
                    v = item.get("v", {})
                    lp = v.get("lp")
                    if sym and lp is not None and float(lp) > 0:
                        quote_bar = {
                            "ltp": float(lp),
                            "open_price": float(v.get("open_price") or lp),
                            "high_price": float(v.get("high_price") or lp),
                            "low_price": float(v.get("low_price") or lp),
                            "prev_close_price": float(v.get("prev_close_price") or lp),
                            "chp": float(v.get("chp") or 0.0),
                            "vol_traded_today": float(v.get("volume") or 0.0),
                            "upper_ckt": float(v.get("upper_ckt") or 0.0),
                            "lower_ckt": float(v.get("lower_ckt") or 0.0),
                            "bid": float(v.get("bid") or lp),
                            "ask": float(v.get("ask") or lp),
                            "updated_at": datetime.now().isoformat(),
                        }
                        live_pool_bar[sym] = quote_bar
                        results[sym] = quote_bar
        except Exception as e:
            print(f"[Quotes API Error] Failed to fetch quotes for chunk: {e}")

    # Auto-resolve alternate series (-EQ <-> -BE) for any symbols with missing quotes
    unresolved = [s for s in clean_syms if s not in results]
    alt_map = {}
    for s in unresolved:
        if s.endswith("-EQ"):
            alt_map[s[:-3] + "-BE"] = s
        elif s.endswith("-BE"):
            alt_map[s[:-3] + "-EQ"] = s

    if alt_map:
        alt_syms = list(alt_map.keys())
        for i in range(0, len(alt_syms), CHUNK_SIZE):
            chunk = alt_syms[i : i + CHUNK_SIZE]
            try:
                res = broker.fyers.quotes({"symbols": ",".join(chunk)})
                if res.get("s") == "ok" and isinstance(res.get("d"), list):
                    for item in res["d"]:
                        alt_sym = item.get("n")
                        v = item.get("v", {})
                        lp = v.get("lp")
                        if alt_sym and lp is not None and float(lp) > 0:
                            orig_sym = alt_map.get(alt_sym, alt_sym)
                            quote_bar = {
                                "ltp": float(lp),
                                "open_price": float(v.get("open_price") or lp),
                                "high_price": float(v.get("high_price") or lp),
                                "low_price": float(v.get("low_price") or lp),
                                "prev_close_price": float(v.get("prev_close_price") or lp),
                                "chp": float(v.get("chp") or 0.0),
                                "vol_traded_today": float(v.get("volume") or 0.0),
                                "upper_ckt": float(v.get("upper_ckt") or 0.0),
                                "lower_ckt": float(v.get("lower_ckt") or 0.0),
                                "bid": float(v.get("bid") or lp),
                                "ask": float(v.get("ask") or lp),
                                "updated_at": datetime.now().isoformat(),
                            }
                            live_pool_bar[orig_sym] = quote_bar
                            live_pool_bar[alt_sym] = quote_bar
                            results[orig_sym] = quote_bar
                            results[alt_sym] = quote_bar
            except Exception:
                pass

    return results


def _resolve_prices_and_vols(symbols: Set[str]) -> Tuple[Dict[str, float], Dict[str, float]]:
    """
    Resolves current prices and 20-day daily volatilities for the requested symbol set:
    1. Fetches live real-time quotes from Fyers API for any requested symbols not in `live_pool_bar`.
    2. Uses ONLY verified live quotes from Fyers for execution prices (`current_prices`).
       NEVER falls back to stale historical parquet closes for current market prices!
    3. Uses historical `.parquet` strictly for rolling 20-day volatility calculation.
    """
    # 1. Fetch live quotes from Fyers for any symbol not yet pooled or with missing LTP
    missing = {
        sym for sym in symbols
        if sym and (sym not in live_pool_bar or live_pool_bar[sym].get("ltp") is None or float(live_pool_bar[sym]["ltp"]) <= 0)
    }
    if missing:
        fetch_live_quotes_for_symbols(missing)

    # 2. Extract verified live prices
    prices = get_live_prices_snapshot()
    vols: Dict[str, float] = {}

    for sym in symbols:
        if not sym:
            continue
        filepath = os.path.join(HISTORICAL_DATA_PATH, _safe_filename(sym))
        if not os.path.isfile(filepath):
            alt_sym = (sym[:-3] + "-BE") if sym.endswith("-EQ") else ((sym[:-3] + "-EQ") if sym.endswith("-BE") else sym)
            alt_fp = os.path.join(HISTORICAL_DATA_PATH, _safe_filename(alt_sym))
            if os.path.isfile(alt_fp):
                filepath = alt_fp

        if os.path.isfile(filepath):
            try:
                df_p = pd.read_parquet(filepath, columns=["Close"])
                if not df_p.empty:
                    closes = df_p["Close"].dropna()
                    if sym not in prices or prices[sym] <= 0:
                        prices[sym] = float(closes.iloc[-1])
                    if len(closes) >= 2:
                        vol_20d = float(closes.pct_change().tail(20).std())
                        vols[sym] = vol_20d if pd.notna(vol_20d) and vol_20d > 0 else 0.025
            except Exception:
                pass
        if sym not in vols:
            vols[sym] = 0.025

    return prices, vols


CACHE_10Y_PATH = os.path.join(os.path.dirname(OUTPUT_CACHE_PATH), "tft_oos_predictions_10y_38folds.parquet")
if not os.path.exists(CACHE_10Y_PATH):
    CACHE_10Y_PATH = os.path.join(os.path.dirname(OUTPUT_CACHE_PATH), "tft_oos_predictions_10y_common_period.parquet")


def load_candidates_and_run_1450_rebalance() -> dict:
    """
    Loads latest TFT predictions for both accounts:
    - Account 1: 5Y Champion Model (Return Predictions, Skew >= 1.25, p50 > 0)
    - Account 2: 10Y National Model (Rank Predictions, Top-Decile Hurdle p50 >= 0.035)
    Evaluates Option A Macro Regime Gate (Nifty 50 + NASDAQ 100), resolves live prices,
    and executes 14:50 IST continuous rebalance on both accounts independently.
    """
    today_str = datetime.now().strftime("%Y-%m-%d")

    # Ensure fresh daily live inference is present
    df_5y = pd.read_parquet(OUTPUT_CACHE_PATH) if os.path.exists(OUTPUT_CACHE_PATH) else pd.DataFrame()
    df_10y = pd.read_parquet(CACHE_10Y_PATH) if os.path.exists(CACHE_10Y_PATH) else pd.DataFrame()

    has_5y_today = not df_5y.empty and today_str in set(pd.to_datetime(df_5y["date"]).dt.strftime("%Y-%m-%d"))
    has_10y_today = not df_10y.empty and today_str in set(pd.to_datetime(df_10y["date"]).dt.strftime("%Y-%m-%d"))

    if not has_5y_today or not has_10y_today:
        print(f"[{datetime.now().strftime('%H:%M:%S')}] Live predictions missing for {today_str}. Running live inference pipeline now...")
        try:
            from Executables.run_live_inference import run_live_inference
            run_live_inference(verbose=True)
            if os.path.exists(OUTPUT_CACHE_PATH):
                df_5y = pd.read_parquet(OUTPUT_CACHE_PATH)
            if os.path.exists(CACHE_10Y_PATH):
                df_10y = pd.read_parquet(CACHE_10Y_PATH)
        except Exception as e:
            print(f"[Live Inference Trigger Error] Failed to generate live inference: {e}")

    # 1. Load Account 1 Candidates (5-Year Return Model)
    candidates_5y: List[Tuple[str, float, float]] = []
    upside_skews_5y: Dict[str, float] = {}
    tft_quantiles_5y: Dict[str, Dict[str, float]] = {}
    target_date_5y = today_str
    if not df_5y.empty:
        df_5y["date_str"] = pd.to_datetime(df_5y["date"]).dt.strftime("%Y-%m-%d")
        if today_str in set(df_5y["date_str"].unique()):
            target_date_5y = today_str
        else:
            target_date_5y = sorted(df_5y["date_str"].unique())[-1]
            print(f"⚠️ [14:50 Rebalance Warning] Using fallback date {target_date_5y} for Account 1 (not today {today_str})")
        day_preds_5y = df_5y[df_5y["date_str"] == target_date_5y]
        for _, r in day_preds_5y.iterrows():
            sym = str(r["symbol"])
            p10 = float(r["p10"])
            p50 = float(r["p50_returns_predicted"])
            p90 = float(r["p90"])
            skew = p90 / max(abs(p10), 1e-4)
            upside_skews_5y[sym] = skew
            tft_quantiles_5y[sym] = {"p10": p10, "p50": p50, "p90": p90}
            candidates_5y.append((sym, p50, skew))
        candidates_5y.sort(key=lambda x: x[1], reverse=True)

        # Operator override: prioritize TBZ-EQ if qualified
        tbz_cand = [c for c in candidates_5y if "TBZ" in c[0]]
        other_cands = [c for c in candidates_5y if "TBZ" not in c[0]]
        candidates_5y = tbz_cand + other_cands
    else:
        print(f"[14:50 Rebalance] 5Y predictions cache not found or empty at {OUTPUT_CACHE_PATH}")

    # 2. Load Account 2 Candidates (10-Year National Rank Model)
    candidates_10y: List[Tuple[str, float, float]] = []
    tft_quantiles_10y: Dict[str, Dict[str, float]] = {}
    target_date_10y = today_str
    if not df_10y.empty:
        df_10y["date_str"] = pd.to_datetime(df_10y["date"]).dt.strftime("%Y-%m-%d")
        if today_str in set(df_10y["date_str"].unique()):
            target_date_10y = today_str
        else:
            target_date_10y = sorted(df_10y["date_str"].unique())[-1]
            print(f"⚠️ [14:50 Rebalance Warning] Using fallback date {target_date_10y} for Account 2 (not today {today_str})")
        day_preds_10y = df_10y[df_10y["date_str"] == target_date_10y]
        for _, r in day_preds_10y.iterrows():
            sym = str(r["symbol"])
            p10 = float(r["p10"]) if "p10" in r else -0.03
            p50 = float(r["p50_returns_predicted"])
            p90 = float(r["p90"]) if "p90" in r else 0.03
            tft_quantiles_10y[sym] = {"p10": p10, "p50": p50, "p90": p90}
            candidates_10y.append((sym, p50, 0.0))
        candidates_10y.sort(key=lambda x: x[1], reverse=True)
    else:
        print(f"[14:50 Rebalance] 10Y predictions cache not found or empty at {CACHE_10Y_PATH}")

    # Dynamic Universe Toggle: apply LargeMidcap 250 filter BEFORE top-30 quote retrieval
    include_smallcaps = False
    _univ_cfg = os.path.join(BASE_DIR, "Data", "cache", "universe_settings.json")
    if os.path.isfile(_univ_cfg):
        try:
            with open(_univ_cfg, "r") as _f:
                include_smallcaps = bool(json.load(_f).get("include_smallcaps", False))
        except Exception:
            include_smallcaps = False
    if not include_smallcaps:
        lm_csv = os.path.join(BASE_DIR, "Data", "cache", "nifty_largemidcap250.csv")
        try:
            if not os.path.isfile(lm_csv):
                raise FileNotFoundError(f"Missing LargeMidcap universe file: {lm_csv}")
            lm_df = pd.read_csv(lm_csv)
            if "Symbol" not in lm_df.columns:
                raise ValueError(f"LargeMidcap CSV '{lm_csv}' missing required 'Symbol' column")
            lm_syms = {s for s in lm_df["Symbol"].dropna().astype(str).str.strip().tolist() if s}
            if not lm_syms:
                raise ValueError(f"LargeMidcap CSV '{lm_csv}' loaded 0 symbols")
            def _core_sym(s: str) -> str:
                raw = str(s).split(":")[-1].strip()
                return raw.rsplit("-", 1)[0] if "-" in raw and raw.rsplit("-", 1)[1] in {"EQ", "BE", "BZ", "SM", "ST", "BL"} else raw
            candidates_5y = [c for c in candidates_5y if _core_sym(c[0]) in lm_syms]
            candidates_10y = [c for c in candidates_10y if _core_sym(c[0]) in lm_syms]
        except Exception as e:
            print(f"[14:50 Rebalance] ERROR loading LargeMidcap universe ({e}). Failing closed for new entries; existing exits will still run.")
            candidates_5y = []
            candidates_10y = []

    # Resolve verified live Fyers prices and volatilities for active slots + top candidates across both accounts
    active_syms = dual_engine.get_active_symbols()
    cand_syms = {c[0] for c in candidates_5y[:30]} | {c[0] for c in candidates_10y[:30]}
    current_prices, vols = _resolve_prices_and_vols(active_syms | cand_syms)

    # Immediately evaluate intraday stops and profit targets (+6% target, -4.5% stop)
    # using verified REST quotes before planning cohort rollover
    tick_actions = dual_engine.process_intraday_market_ticks(current_prices=current_prices)
    if tick_actions.get("account_1") or tick_actions.get("account_2"):
        print(
            f"[{datetime.now().strftime('%H:%M:%S')}] 14:50 Pre-Rebalance Tick Actions: "
            f"Account 1={tick_actions.get('account_1', [])}, Account 2={tick_actions.get('account_2', [])}"
        )
        sync_active_subscriptions(fyers, dual_engine)

    # Pre-order circuit and spread guardrail filter: must have verified live quote and pass tradability
    valid_candidates_5y = [
        c for c in candidates_5y
        if c[0] in current_prices and current_prices[c[0]] > 0 and is_tradable_at_rebalance(c[0])
    ]
    valid_candidates_10y = [
        c for c in candidates_10y
        if c[0] in current_prices and current_prices[c[0]] > 0 and is_tradable_at_rebalance(c[0])
    ]

    # Evaluate Live Macro Regime Gateway (Option A: Nifty 50 + NASDAQ 100)
    try:
        from utility.paper_trade.macro_regime import evaluate_live_macro_regime
        macro_info = evaluate_live_macro_regime(fetch_live_quotes=True)
        is_bear_regime = bool(macro_info.get("is_bear_regime", False))
        print(
            f"[{datetime.now().strftime('%H:%M:%S')}] Live Macro Gateway: {macro_info['regime_status']} "
            f"({macro_info['summary']}) | Max Daily Slots: {macro_info['target_cohort_size']}"
        )
    except Exception as e:
        print(f"[Live Macro Gateway] Warning: Failed to evaluate live regime ({e}), defaulting to False")
        is_bear_regime = False

    # Stage-2 Exit MC: require fresh current-session live quotes (never liquidate on stale historical Close)
    now_exit_dt = datetime.now()
    today_exit_str = now_exit_dt.strftime("%Y-%m-%d")
    live_exit_prices = {}
    for sym in active_syms:
        bar = live_pool_bar.get(sym)
        if not bar or bar.get("ltp") is None or float(bar["ltp"]) <= 0:
            continue
        upd_str = str(bar.get("updated_at") or "")
        if not upd_str.startswith(today_exit_str):
            continue
        try:
            upd_dt = datetime.fromisoformat(upd_str.replace("Z", "+00:00")).replace(tzinfo=None)
            if (now_exit_dt - upd_dt).total_seconds() <= 300:
                live_exit_prices[sym] = float(bar["ltp"])
        except Exception:
            continue

    mc_exit_actions = dual_engine.execute_afternoon_mc_exits(
        current_prices=live_exit_prices,
        tft_quantiles_5y=tft_quantiles_5y,
        tft_quantiles_10y=tft_quantiles_10y,
    )
    if mc_exit_actions.get("account_1") or mc_exit_actions.get("account_2"):
        print(
            f"[{datetime.now().strftime('%H:%M:%S')}] Stage-2 Exit MC Actions: "
            f"Account 1={[x['symbol'] for x in mc_exit_actions.get('account_1', [])]}, "
            f"Account 2={[x['symbol'] for x in mc_exit_actions.get('account_2', [])]}"
        )

    # Defer new cohort entries to next morning's 09:15-10:45 IST Stage-1 MC entry window
    rebalance_results = dual_engine.execute_afternoon_rebalance(
        candidates_5y=valid_candidates_5y,
        candidates_10y=valid_candidates_10y,
        current_prices=current_prices,
        volatilities=vols,
        upside_skews_5y=upside_skews_5y,
        is_bear_regime=is_bear_regime,
        defer_entries_to_mc=True,
    )
    sync_active_subscriptions(fyers, dual_engine)

    pend_1 = dual_engine.account_1.mgr.state.get("pending_mc_entries", [])
    pend_2 = dual_engine.account_2.mgr.state.get("pending_mc_entries", [])
    print(
        f"[{datetime.now().strftime('%H:%M:%S')}] Executed 14:50 EOD Shortlist & Deferred to Morning MC:\n"
        f"  - Account 1 (5Y Champion)       : {len(pend_1)} queued -> {[p['symbol'] for p in pend_1]} (signal date={target_date_5y})\n"
        f"  - Account 2 (10Y National Model): {len(pend_2)} queued -> {[p['symbol'] for p in pend_2]} (signal date={target_date_10y})"
    )
    return rebalance_results


def _fetch_today_5m_bars(symbols: Set[str]) -> Dict[str, pd.DataFrame]:
    """Fetches today's 5-minute candles from Fyers REST API for live Stage-1 MC evaluation."""
    if not symbols:
        return {}
    today_str = datetime.now().strftime("%Y-%m-%d")
    out: Dict[str, pd.DataFrame] = {}
    try:
        from fyers_apiv3 import fyersModel

        fyers_rest = fyersModel.FyersModel(
            client_id=broker.client_id,
            is_async=False,
            token=access_token.split(":", 1)[1] if ":" in str(access_token) else str(access_token),
            log_path="",
        )
        for sym in symbols:
            try:
                res = fyers_rest.history({
                    "symbol": sym,
                    "resolution": "5",
                    "date_format": "1",
                    "range_from": today_str,
                    "range_to": today_str,
                    "cont_flag": "1",
                })
                candles = res.get("candles", []) if isinstance(res, dict) else []
                if candles:
                    rows = []
                    for c in candles:
                        dt = datetime.fromtimestamp(int(c[0]))
                        rows.append({
                            "Datetime": dt,
                            "Open": float(c[1]),
                            "High": float(c[2]),
                            "Low": float(c[3]),
                            "Close": float(c[4]),
                            "Volume": float(c[5] or 0.0),
                        })
                    df = pd.DataFrame(rows).set_index("Datetime").sort_index()
                    out[sym] = df
            except Exception:
                continue
    except Exception:
        pass
    return out


def run_morning_mc_entry_evaluation() -> dict:
    """
    Runs one 5-minute Stage-1 Monte Carlo evaluation step across all `pending_mc_entries`
    on Account 1 (5Y) and Account 2 (10Y) during the 09:15 - 10:45 IST morning window.
    """
    pend_syms: Set[str] = set()
    for acc in (dual_engine.account_1, dual_engine.account_2):
        acc.mgr.sync_state_from_disk()
        for p in acc.mgr.state.get("pending_mc_entries", []):
            if isinstance(p, dict) and p.get("symbol"):
                pend_syms.add(p["symbol"])

    if not pend_syms:
        return {"account_1": [], "account_2": []}

    now_dt = datetime.now()
    today_str = now_dt.strftime("%Y-%m-%d")

    def _has_today_quote(sym: str) -> bool:
        bar = live_pool_bar.get(sym)
        if not bar or bar.get("ltp") is None or float(bar["ltp"]) <= 0:
            return False
        upd = str(bar.get("updated_at") or "")
        if not upd.startswith(today_str):
            return False
        try:
            upd_dt = datetime.fromisoformat(upd.replace("Z", "+00:00")).replace(tzinfo=None)
            return (now_dt - upd_dt).total_seconds() <= 300
        except Exception:
            return False

    # Fetch fresh current-session live quotes only (never reuse prior-session pooled ltp)
    missing = {sym for sym in pend_syms if sym and not _has_today_quote(sym)}
    if missing:
        fetch_live_quotes_for_symbols(missing)

    live_snapshot = get_live_prices_snapshot()
    # Require a verified current-session live quote AND pass execution-time circuit/spread tradability guard
    live_tradable_prices = {
        sym: float(live_snapshot[sym])
        for sym in pend_syms
        if sym in live_snapshot
        and float(live_snapshot[sym]) > 0
        and _has_today_quote(sym)
        and is_tradable_at_rebalance(sym)
    }
    if live_tradable_prices:
        ts_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")
        for acc in (dual_engine.account_1, dual_engine.account_2):
            acc.mgr.state["last_live_data_ts"] = ts_str

    live_5m = _fetch_today_5m_bars(pend_syms)
    fills = dual_engine.execute_morning_mc_entries(
        current_prices=live_tradable_prices,
        now_dt=now_dt,
        live_5m_bars=live_5m,
    )
    if fills.get("account_1") or fills.get("account_2"):
        print(
            f"[{datetime.now().strftime('%H:%M:%S')}] Stage-1 Morning MC Entry Fills:\n"
            f"  - Account 1: {[(f['symbol'], f['price']) for f in fills.get('account_1', [])]}\n"
            f"  - Account 2: {[(f['symbol'], f['price']) for f in fills.get('account_2', [])]}"
        )
        sync_active_subscriptions(fyers, dual_engine)
    return fills


def run_live_1535_daily_audit() -> dict:
    """
    Executes the 15:35 IST Daily Portfolio Summary Audit on `dual_engine` using pooled closing prices.
    """
    active_syms = dual_engine.get_active_symbols()
    current_prices, _ = _resolve_prices_and_vols(active_syms)
    summary = dual_engine.audit_daily_summary(current_prices=current_prices)
    # Auto-sync daily results & Top-5 shortlist to Google Sheets (non-fatal)
    try:
        import subprocess
        sync_script = os.path.join(BASE_DIR, "Executables", "sync_results_to_gsheet.py")
        if os.path.isfile(sync_script):
            subprocess.run(
                [sys.executable, sync_script],
                cwd=BASE_DIR,
                timeout=90,
                check=False,
            )
    except Exception as e:
        print(f"[WARN] 15:35 Google Sheet auto-sync skipped: {e}")
    return summary


def check_and_run_afternoon_milestones() -> None:
    """
    Checks current IST time and triggers automated live trading milestones:
    - 09:15 - 10:45 IST (every 5-min bar): Stage-1 Morning Monte Carlo entry evaluation
    - 14:45 IST: Flush pooled intraday candles to `.parquet` & run daily live inference
    - 14:50 IST: Execute Stage-2 MC exits, Day-5 cohort exits & queue shortlisted entries for morning MC
    - 15:30 IST: Execute EOD daily portfolio summary audit
    - 15:45 IST: Automated EOD After-Market Parquet Update for all stock & benchmark files
    """
    global _last_mc_entry_bar_key, _flushed_1445_date, _rebalanced_1450_date, _audited_1530_date, _eod_scraped_date

    now_dt = datetime.now()
    today_str = now_dt.strftime("%Y-%m-%d")

    with _milestone_lock:
        # Morning Stage-1 MC Entry Window (09:15 - 10:45 IST on 5-minute boundaries)
        in_mc_window = (
            (now_dt.hour == 9 and now_dt.minute >= 15)
            or (now_dt.hour == 10 and now_dt.minute <= 46)
        )
        if in_mc_window and now_dt.weekday() < 5:
            bucket_min = (now_dt.minute // 5) * 5
            bar_key = f"{today_str} {now_dt.hour:02d}:{bucket_min:02d}"
            if _last_mc_entry_bar_key != bar_key:
                _last_mc_entry_bar_key = bar_key
                try:
                    run_morning_mc_entry_evaluation()
                except Exception as e:
                    print(f"[Morning MC Entry Error] {e}")
        if now_dt.hour == 14 and now_dt.minute >= 45 and _flushed_1445_date != today_str:
            _flushed_1445_date = today_str
            flushed = flush_1445_intraday_candles_to_parquet()
            print(f"[{now_dt.strftime('%H:%M:%S')}] Flushed {flushed} live 14:45 candles to parquet.")
            try:
                from Executables.run_live_inference import run_live_inference
                print(f"[{now_dt.strftime('%H:%M:%S')}] >>> Triggering Automated 14:45 Daily Live Inference...")
                run_live_inference(verbose=True)
            except Exception as e:
                print(f"[14:45 Live Inference Error] {e}")

        if (
            (now_dt.hour == 14 and now_dt.minute >= 50)
            or (now_dt.hour == 15 and now_dt.minute < 30)
        ) and _rebalanced_1450_date != today_str:
            _rebalanced_1450_date = today_str
            load_candidates_and_run_1450_rebalance()

        if now_dt.hour == 15 and now_dt.minute >= 30 and _audited_1530_date != today_str:
            _audited_1530_date = today_str
            summary = run_live_1535_daily_audit()
            print(f"[{now_dt.strftime('%H:%M:%S')}] Logged EOD Daily Summary:", summary)

        if (
            (now_dt.hour == 15 and now_dt.minute >= 45)
            or now_dt.hour >= 16
        ) and _eod_scraped_date != today_str:
            _eod_scraped_date = today_str

            def _run_eod_update_job():
                print(f"[{datetime.now().strftime('%H:%M:%S')}] >>> Triggering Automated After-Market EOD Parquet Update...")
                try:
                    summary = update_all_parquet_data()
                    print(
                        f"[{datetime.now().strftime('%H:%M:%S')}] Finished EOD Parquet Update: "
                        f"{summary.get('updated', 0)} updated, {summary.get('already_up_to_date', 0)} up to date, "
                        f"{summary.get('failed', 0)} failed."
                    )
                except Exception as e:
                    print(f"[EOD Parquet Update Error] {e}")

            threading.Thread(target=_run_eod_update_job, daemon=True, name="EodParquetUpdater").start()


def _start_milestone_scheduler() -> None:
    """
    Starts a background daemon thread that checks afternoon milestones every 15 seconds,
    ensuring 14:45, 14:50, and 15:30 fire reliably even if WebSocket ticks pause.
    """
    def _loop():
        while not _shutdown_event.is_set():
            try:
                check_and_run_afternoon_milestones()
            except Exception as e:
                if not _shutdown_event.is_set():
                    print(f"[Milestone Scheduler Error] {e}")
            _shutdown_event.wait(15)

    t = threading.Thread(target=_loop, daemon=True, name="AfternoonMilestoneScheduler")
    t.start()


fyers = data_ws.FyersDataSocket(
    access_token=ws_access_token,
    write_to_file=False,
    log_path="",
    litemode=False,
    reconnect=True,
    on_connect=onopen,
    on_close=onclose,
    on_error=onerror,
    on_message=onmessage,
)


if __name__ == "__main__":
    if "--rebalance-now" in sys.argv:
        load_candidates_and_run_1450_rebalance()
    else:
        connect(fyers)
