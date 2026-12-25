"""
Production Portfolio State Manager for AlphaHarvest-Trailing Strategy.
Manages the 15-slot tranche lifecycle, state persistence, intraday stop ratcheting,
and uncapped cash-aware daily cohort rebalancing.
"""

import json
import os
import threading
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple


BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def calculate_statutory_costs(turnover: float, is_buy: bool) -> float:
    """
    Shared NSE delivery statutory cost model (STT, brokerage, exchange, SEBI, GST, stamp duty).
    Used identically by PortfolioStateManager and PaperTradingEngine.
    """
    stt = turnover * 0.001
    brokerage = min(20.0, turnover * 0.0003)
    exch_turnover = turnover * 0.0000345
    sebi_turnover = turnover * 0.000001
    gst = (brokerage + exch_turnover) * 0.18
    stamp = (turnover * 0.00015) if is_buy else 0.0
    return round(stt + brokerage + exch_turnover + sebi_turnover + gst + stamp, 2)


class PortfolioStateManager:
    def __init__(
        self,
        state_file: str = "portfolio_state.json",
        total_positions: int = 15,
        holding_bars: int = 5,
        daily_cohort_size: int = 3,
        cash_buffer: float = 0.05,
        target_profit_threshold: float = 0.06,  # Target 1 = +6.0%
        partial_exit_ratio: float = 0.50,       # Book 50%
        break_even_buffer: float = 0.010,       # +1.0% net floor
        stop_loss_threshold: float = 0.045,     # -4.5% flat stop (Champion: 46.79% CAGR / 1.70 Sharpe)
        use_vol_adaptive_stop: bool = False,    # Optional Clamped Volatility-Adaptive Stop: clip(1.8 * vol_20d, 4.0%, 5.5%)
        vol_stop_min: float = 0.040,            # 4.0% minimum stop floor
        vol_stop_max: float = 0.055,            # 5.5% maximum stop cap
        vol_stop_mult: float = 1.8,             # 1.8x daily volatility multiplier
        rem_trail_min: float = 0.05,            # 5.0% trail cushion
        trailing_vol_mult: float = 1.8,         # 1.8 * sigma
        quarantine_bars: int = 5,
        min_score: float = 0.0,                 # Conviction gate: require positive p50 > 0.0
        min_upside_skew: float = 1.25,          # Upside/Downside skew filter: p90 / |p10| >= 1.25
        bear_cohort_size: int = 1,              # Reduced daily cohort size during bear/risk-off regime (Option A)
        bear_cash_buffer: float = 0.30,         # Elevated cash buffer during bear/risk-off regime (30% per Option A)
    ):
        self.state_file = state_file if os.path.isabs(state_file) else os.path.join(BASE_DIR, state_file)
        self.total_positions = total_positions
        self.holding_bars = holding_bars
        self.daily_cohort_size = daily_cohort_size
        self.cash_buffer = cash_buffer
        self.target_profit_threshold = target_profit_threshold
        self.partial_exit_ratio = partial_exit_ratio
        self.break_even_buffer = break_even_buffer
        self.stop_loss_threshold = stop_loss_threshold
        self.use_vol_adaptive_stop = use_vol_adaptive_stop
        self.vol_stop_min = vol_stop_min
        self.vol_stop_max = vol_stop_max
        self.vol_stop_mult = vol_stop_mult
        self.rem_trail_min = rem_trail_min
        self.trailing_vol_mult = trailing_vol_mult
        self.quarantine_bars = quarantine_bars
        self.min_score = min_score
        self.min_upside_skew = min_upside_skew
        self.bear_cohort_size = bear_cohort_size
        self.bear_cash_buffer = bear_cash_buffer

        self.state = self.load_state()

    def _default_state(self) -> dict:
        return {
            "last_updated": datetime.now().isoformat(),
            "cash_balance": 1_000_000.0,
            "portfolio_value": 1_000_000.0,
            "slots": [
                {
                    "slot_id": i,
                    "symbol": None,
                    "entry_date": None,
                    "entry_price": None,
                    "current_shares": 0,
                    "original_shares": 0,
                    "peak_price": None,
                    "peak_gain": 0.0,
                    "target_hit": False,
                    "stop_price": None,
                    "holding_bar": 0,
                    "expiry_bar": 0,
                    "volatility_20d": 0.025,
                }
                for i in range(self.total_positions)
            ],
            "quarantine": {},  # symbol -> remaining_bars
            "pending_mc_entries": [],  # shortlisted candidates awaiting morning MC entry
            "capital_alerts": [],  # INSUFFICIENT_CAPITAL / PARTIALLY_INSUFFICIENT / BEAR_RESERVE_ACTIVE alerts
            "include_smallcaps": False,  # False = Nifty LargeMidcap 250 only; True = Full 691 Universe
        }

    def load_state(self) -> dict:
        if os.path.exists(self.state_file):
            try:
                self._last_loaded_mtime = os.path.getmtime(self.state_file)
                with open(self.state_file, "r") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict) and "pending_mc_entries" not in loaded:
                    loaded["pending_mc_entries"] = []
                return loaded
            except Exception:
                pass
        self._last_loaded_mtime = 0.0
        return self._default_state()

    def sync_state_from_disk(self) -> bool:
        """Reloads self.state from disk if the state file was modified externally."""
        if os.path.exists(self.state_file):
            try:
                mtime = os.path.getmtime(self.state_file)
                if mtime > getattr(self, "_last_loaded_mtime", 0.0):
                    with open(self.state_file, "r") as f:
                        new_state = json.load(f)
                    if isinstance(new_state, dict) and "pending_mc_entries" not in new_state:
                        new_state["pending_mc_entries"] = []
                    if "live_quotes" in getattr(self, "state", {}) and "live_quotes" not in new_state:
                        new_state["live_quotes"] = self.state["live_quotes"]
                    self.state = new_state
                    self._last_loaded_mtime = mtime
                    return True
            except Exception:
                pass
        return False

    def _get_lock(self) -> threading.RLock:
        lock = getattr(self, "_state_lock", None)
        if lock is None:
            lock = threading.RLock()
            self._state_lock = lock
        return lock

    def save_state(self):
        with self._get_lock():
            self.state["last_updated"] = datetime.now().isoformat()
            temp_file = f"{self.state_file}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}.tmp"
            with open(temp_file, "w") as f:
                json.dump(self.state, f, indent=2)
            os.replace(temp_file, self.state_file)
            try:
                self._last_loaded_mtime = os.path.getmtime(self.state_file)
            except Exception:
                pass

    def process_intraday_ticks(self, current_prices: Dict[str, float]) -> List[dict]:
        """
        Processes real-time ticks/prices across all active positions.
        Generates immediate execution signals:
        - Target 1: Book 50% shares + ratchet stop to Break-Even floor (+1.0%)
        - Emergency Cut: Drop 100% shares if loss >= -4.5%
        - Dynamic Trailing: Exit remaining 50% shares if trailing stop breached
        """
        self.sync_state_from_disk()
        actions = []
        for s in self.state["slots"]:
            sym = s["symbol"]
            if sym is None or sym not in current_prices:
                continue

            price = float(current_prices[sym])
            s["ltp"] = round(price, 2)
            if s["entry_price"] is None:
                continue
            s["pnl_pct"] = round(((price - float(s["entry_price"])) / float(s["entry_price"])) * 100.0, 2)

            # Update peak price and gain
            if s["peak_price"] is None:
                s["peak_price"] = max(price, s["entry_price"])
            elif price > s["peak_price"]:
                s["peak_price"] = price
            peak_gain = (s["peak_price"] / s["entry_price"]) - 1.0
            s["peak_gain"] = max(s["peak_gain"], peak_gain)

            # Stage 1: Before Target 1 is hit
            if not s["target_hit"]:
                # Check Emergency Stop Loss (Clamped Volatility-Adaptive or Flat Fallback)
                if s.get("stop_price") is not None:
                    effective_stop = s["stop_price"]
                else:
                    vol = s.get("volatility_20d", 0.025)
                    stop_dist = (
                        min(self.vol_stop_max, max(self.vol_stop_min, self.vol_stop_mult * vol))
                        if self.use_vol_adaptive_stop
                        else self.stop_loss_threshold
                    )
                    effective_stop = s["entry_price"] * (1.0 - stop_dist)

                if price <= effective_stop:
                    loss_pct = (1.0 - (price / s["entry_price"])) * 100
                    actions.append({
                        "action": "EMERGENCY_CUT_100_PERCENT",
                        "slot_id": s["slot_id"],
                        "symbol": sym,
                        "shares": s["current_shares"],
                        "price": price,
                        "entry_price": s["entry_price"],
                        "entry_date": s.get("entry_date"),
                        "reason": f"Emergency vol-stop cut at -{loss_pct:.2f}% (stop={effective_stop:.2f})",
                    })
                    self.state["cash_balance"] = self.state.get("cash_balance", 0.0) + (s["current_shares"] * price)
                    self.state["quarantine"][sym] = self.quarantine_bars
                    self._clear_slot(s)
                    continue

                # Check Target 1 (+6.0% Peak Gain)
                if peak_gain >= self.target_profit_threshold:
                    shares_to_book = int(s["original_shares"] * self.partial_exit_ratio)
                    if shares_to_book > 0:
                        actions.append({
                            "action": "TARGET_1_BOOK_50_PERCENT",
                            "slot_id": s["slot_id"],
                            "symbol": sym,
                            "shares": shares_to_book,
                            "price": price,
                            "entry_price": s["entry_price"],
                            "entry_date": s.get("entry_date"),
                            "reason": f"Target 1 booked 50% at peak +{peak_gain*100:.2f}%",
                        })
                        self.state["cash_balance"] = self.state.get("cash_balance", 0.0) + (shares_to_book * price)
                        s["current_shares"] -= shares_to_book
                    s["target_hit"] = True
                    be_floor = s["entry_price"] * (1.0 + self.break_even_buffer)
                    s["stop_price"] = max(s["stop_price"] or 0.0, be_floor)

            # Stage 2: After Target 1 is hit (Dynamic Trailing Stop)
            else:
                be_floor = s["entry_price"] * (1.0 + self.break_even_buffer)
                trail_cushion = max(self.rem_trail_min, self.trailing_vol_mult * s["volatility_20d"])
                dynamic_stop = s["peak_price"] * (1.0 - trail_cushion)
                s["stop_price"] = max(s["stop_price"] or 0.0, dynamic_stop, be_floor)

                if price <= s["stop_price"]:
                    actions.append({
                        "action": "TRAILING_STOP_EXIT_REMAINING",
                        "slot_id": s["slot_id"],
                        "symbol": sym,
                        "shares": s["current_shares"],
                        "price": price,
                        "entry_price": s["entry_price"],
                        "entry_date": s.get("entry_date"),
                        "reason": f"Dynamic trailing stop hit at {price:.2f} (stop={s['stop_price']:.2f})",
                    })
                    self.state["cash_balance"] = self.state.get("cash_balance", 0.0) + (s["current_shares"] * price)
                    self._clear_slot(s)

        # Update live mark-to-market portfolio_value on every tick pass
        invested_val = sum(
            s["current_shares"] * float(s.get("ltp") or s.get("entry_price") or 0.0)
            for s in self.state["slots"]
            if s.get("symbol") is not None
        )
        self.state["portfolio_value"] = round(self.state.get("cash_balance", 0.0) + invested_val, 2)
        self.save_state()
        return actions

    def _compute_trading_days_held(self, entry_date_str: Optional[str], as_of_date_str: str) -> int:
        """
        Computes the number of actual market trading days elapsed between entry_date and as_of_date.
        Guarantees idempotent, calendar-accurate holding bar calculation (never prematurely exits).
        """
        if not entry_date_str:
            return 0
        if not hasattr(self, "_trading_calendar") or not getattr(self, "_trading_calendar", None):
            try:
                import pandas as pd
                from Data.feature_engineering import BENCHMARK_DATA_PATH
                if os.path.exists(BENCHMARK_DATA_PATH):
                    b_df = pd.read_parquet(BENCHMARK_DATA_PATH)
                    self._trading_calendar = sorted(b_df.index.strftime("%Y-%m-%d").unique())
                else:
                    self._trading_calendar = []
            except Exception:
                self._trading_calendar = []

        if getattr(self, "_trading_calendar", None):
            days = [d for d in self._trading_calendar if entry_date_str < d <= as_of_date_str]
            return len(days)

        import pandas as pd
        b_days = len(pd.bdate_range(start=entry_date_str, end=as_of_date_str)) - 1
        return max(0, b_days)

    def plan_eod_rebalance(
        self,
        candidates: List[Tuple[str, float]],
        liquid_cash: Optional[float] = None,
        current_prices: Dict[str, float] = None,
        volatilities: Dict[str, float] = None,
        upside_skews: Dict[str, float] = None,
        is_bear_regime: Optional[bool] = None,
        macro_regime_info: Optional[Dict[str, Any]] = None,
        defer_entries_to_mc: bool = False,
    ) -> Tuple[List[dict], List[dict]]:
        """
        Executes Day-5 cohort rollover, liquidates expiring/losing slots,
        and deploys available capital into top candidates without arbitrary caps.
        Returns: (exit_orders, buy_orders)
        """
        self.sync_state_from_disk()
        if is_bear_regime is None or macro_regime_info is None:
            try:
                from utility.paper_trade.macro_regime import evaluate_live_macro_regime
                resolved_regime = evaluate_live_macro_regime()
                if is_bear_regime is None:
                    is_bear_regime = resolved_regime.get("is_bear_regime", False)
                if macro_regime_info is None:
                    macro_regime_info = resolved_regime
            except Exception:
                if is_bear_regime is None:
                    is_bear_regime = False

        if macro_regime_info is not None:
            self.state["macro_regime"] = macro_regime_info

        if liquid_cash is None:
            liquid_cash = self.state.get("cash_balance", 1_000_000.0)
        if current_prices is None:
            current_prices = {}
        if volatilities is None:
            volatilities = {}

        exit_orders = []
        buy_orders = []

        # 1. Update holding bars idempotently based on calendar trading days elapsed
        today_iso = datetime.now().date().isoformat()
        expiring_slots = []
        for s in self.state["slots"]:
            if s["symbol"] is not None:
                s["holding_bar"] = self._compute_trading_days_held(s.get("entry_date"), today_iso)
                if s["holding_bar"] >= self.holding_bars:
                    expiring_slots.append(s)
            else:
                expiring_slots.append(s)

        # 2. Liquidate expiring positions
        expected_sales_proceeds = 0.0
        for s in expiring_slots:
            sym = s["symbol"]
            if sym is not None and s["current_shares"] > 0:
                price = current_prices.get(sym, float(s.get("entry_price") or s.get("ltp") or 0.0))
                exit_orders.append({
                    "action": "DAY_5_EXPIRY_EXIT",
                    "slot_id": s["slot_id"],
                    "symbol": sym,
                    "shares": s["current_shares"],
                    "price": price,
                    "entry_price": s["entry_price"],
                    "entry_date": s.get("entry_date"),
                    "reason": "Day-5 tranche expiry",
                })
                proceeds = s["current_shares"] * price
                expected_sales_proceeds += proceeds
                self.state["cash_balance"] = self.state.get("cash_balance", 0.0) + proceeds
                ret = (price / s["entry_price"]) - 1.0 if s["entry_price"] else 0.0
                if ret < 0:
                    self.state["quarantine"][sym] = self.quarantine_bars
            self._clear_slot(s)

        # 3. Decrement quarantine counters
        quarantine_to_delete = []
        for sym, bars in self.state["quarantine"].items():
            if bars <= 1:
                quarantine_to_delete.append(sym)
            else:
                self.state["quarantine"][sym] -= 1
        for sym in quarantine_to_delete:
            del self.state["quarantine"][sym]

        # 4. Filter top candidate picks (with conviction gate, upside skew filter, and macro regime throttle)
        active_symbols = {s["symbol"] for s in self.state["slots"] if s["symbol"] is not None}
        quarantined_symbols = set(self.state["quarantine"].keys())

        target_cohort_size = self.bear_cohort_size if is_bear_regime else self.daily_cohort_size
        slots_to_fill = expiring_slots[:target_cohort_size]
        num_needed = len(slots_to_fill)
        chosen_picks = []
        chosen_meta: Dict[str, Tuple[float, float]] = {}
        # Prune stale or zero-budget pending entries before candidate selection
        self.state["pending_mc_entries"] = [
            p for p in self.state.get("pending_mc_entries", [])
            if isinstance(p, dict)
            and str(p.get("shortlisted_date") or "") >= today_iso
            and float(p.get("allocated_cash") or 0.0) > 0
        ]
        pending_syms = {
            p.get("symbol")
            for p in self.state["pending_mc_entries"]
            if p.get("symbol")
        }
        for item in candidates:
            if len(chosen_picks) >= num_needed:
                break
            sym, score = item[0], item[1]
            if score <= self.min_score:
                continue
            skew_val = 0.0
            if len(item) >= 3:
                skew_val = float(item[2])
                if skew_val < self.min_upside_skew:
                    continue
            elif upside_skews is not None and sym in upside_skews:
                skew_val = float(upside_skews[sym])
                if skew_val < self.min_upside_skew:
                    continue
            if (
                sym not in active_symbols
                and sym not in quarantined_symbols
                and sym not in pending_syms
                and sym not in chosen_picks
            ):
                chosen_picks.append(sym)
                chosen_meta[sym] = (float(score), skew_val)

        if not chosen_picks:
            self.save_state()
            return exit_orders, buy_orders

        # 5. Calculate spendable liquid cash
        total_portfolio_value = liquid_cash + expected_sales_proceeds
        for s in self.state["slots"]:
            if s["symbol"] is not None:
                px = current_prices.get(s["symbol"], float(s.get("entry_price") or s.get("ltp") or 0.0))
                total_portfolio_value += s["current_shares"] * px

        effective_cash_buffer = max(self.cash_buffer, self.bear_cash_buffer) if is_bear_regime else self.cash_buffer
        cash_reserve = total_portfolio_value * effective_cash_buffer
        total_available = liquid_cash + expected_sales_proceeds
        net_investable_cash = max(0.0, total_available - cash_reserve) * 0.995

        # Phased vs Steady-state budget:
        currently_held = len(active_symbols)
        if currently_held < (self.total_positions - self.daily_cohort_size):
            cohort_budget = min(net_investable_cash, (total_portfolio_value / self.holding_bars) * 0.995)
        else:
            cohort_budget = net_investable_cash

        # 6. Inverse-volatility weighting across chosen picks
        inv_vols = [1.0 / max(volatilities.get(sym, 0.025), 0.005) for sym in chosen_picks]
        tot_inv = sum(inv_vols)
        weights = [iv / tot_inv for iv in inv_vols]

        if defer_entries_to_mc:
            # Prune stale or zero-budget pending entries from prior sessions
            pending_queue = [
                p for p in self.state.get("pending_mc_entries", [])
                if isinstance(p, dict)
                and str(p.get("shortlisted_date") or "") >= today_iso
                and float(p.get("allocated_cash") or 0.0) > 0
            ]
            alerts = self.state.setdefault("capital_alerts", [])
            for i, s in enumerate(slots_to_fill):
                if i < len(chosen_picks):
                    sym = chosen_picks[i]
                    price = current_prices.get(sym)
                    if price is None or price <= 0:
                        continue
                    vol = volatilities.get(sym, 0.025)
                    stock_cash = cohort_budget * weights[i]
                    unit_cost = float(price) * 1.003
                    if stock_cash < unit_cost:
                        is_bear_block = bool(is_bear_regime and total_available < cash_reserve)
                        status_code = "BEAR_RESERVE_ACTIVE" if is_bear_block else "INSUFFICIENT_CAPITAL"
                        reserve_pct = int(round(effective_cash_buffer * 100))
                        reason_txt = (
                            f"Bear Regime ({reserve_pct}% Cash Reserve): skipped {sym} "
                            f"(Cash ₹{total_available:,.0f} < Reserve ₹{cash_reserve:,.0f})"
                            if is_bear_block
                            else f"Insufficient capital to queue {sym} (need ₹{unit_cost:,.2f}, budget ₹{stock_cash:,.2f})"
                        )
                        alerts.append({
                            "status": status_code,
                            "symbol": sym,
                            "target_shares": 1,
                            "affordable_shares": 0,
                            "needed_cash": round(unit_cost, 2),
                            "available_cash": round(float(stock_cash), 2),
                            "reason": reason_txt,
                            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        })
                        continue
                    score_v, skew_v = chosen_meta.get(sym, (0.0, 0.0))
                    pending_item = {
                        "symbol": sym,
                        "slot_id": s["slot_id"],
                        "shortlisted_date": today_iso,
                        "shortlist_price": round(float(price), 2),
                        "allocated_cash": round(float(stock_cash), 2),
                        "volatility_20d": float(vol),
                        "tft_p50": round(score_v, 4),
                        "upside_skew": round(skew_v, 3),
                        "streak": 0,
                        "last_signal": "PENDING_MORNING_MC",
                        "last_p_wait": None,
                        "last_eval_time": None,
                        "status": "PENDING",
                    }
                    pending_queue.append(pending_item)
            self.state["capital_alerts"] = alerts[-20:]
            self.state["pending_mc_entries"] = pending_queue
            self.save_state()
            return exit_orders, buy_orders

        for i, s in enumerate(slots_to_fill):
            if i < len(chosen_picks):
                sym = chosen_picks[i]
                price = current_prices.get(sym)
                if price is None or price <= 0:
                    print(f"[StateManager] Skipping {sym}: No valid verified market price in current_prices")
                    continue
                vol = volatilities.get(sym, 0.025)
                stock_cash = cohort_budget * weights[i]
                shares = int(stock_cash / (price * 1.003))

                if shares > 0:
                    stop_dist = (
                        min(self.vol_stop_max, max(self.vol_stop_min, self.vol_stop_mult * vol))
                        if self.use_vol_adaptive_stop
                        else self.stop_loss_threshold
                    )
                    stop_px = round(price * (1.0 - stop_dist), 2)
                    buy_orders.append({
                        "action": "BUY_NEW_COHORT",
                        "slot_id": s["slot_id"],
                        "symbol": sym,
                        "shares": shares,
                        "price": price,
                        "stop_price": stop_px,
                        "cash_allocated": round(stock_cash, 2),
                    })
                    s["symbol"] = sym
                    s["entry_date"] = datetime.now().date().isoformat()
                    s["entry_price"] = price
                    s["ltp"] = price
                    s["current_shares"] = shares
                    s["original_shares"] = shares
                    s["peak_price"] = price
                    s["peak_gain"] = 0.0
                    s["target_hit"] = False
                    s["volatility_20d"] = vol
                    s["stop_price"] = stop_px
                    s["holding_bar"] = 0
                    s["expiry_bar"] = self.holding_bars
        total_spent = sum(b["shares"] * b["price"] * 1.003 for b in buy_orders)
        self.state["cash_balance"] = max(0.0, total_available - total_spent)

        self.save_state()
        return exit_orders, buy_orders

    def execute_pending_mc_entry(
        self,
        symbol: str,
        fill_price: float,
        reason: str = "Morning MC Entry",
        entry_date: Optional[str] = None,
    ) -> Optional[dict]:
        """
        Converts a shortlisted candidate in `pending_mc_entries` into an active portfolio slot
        strictly at the morning Monte Carlo fill price. P&L begins from `fill_price`.
        """
        self.sync_state_from_disk()
        pending_list = list(self.state.get("pending_mc_entries", []))
        target_idx = next(
            (idx for idx, p in enumerate(pending_list) if p.get("symbol") == symbol),
            None,
        )
        if target_idx is None or fill_price <= 0:
            return None

        pending = pending_list[target_idx]
        # Skip if already held in an active slot
        if any(s.get("symbol") == symbol for s in self.state["slots"]):
            pending_list.pop(target_idx)
            self.state["pending_mc_entries"] = pending_list
            self.save_state()
            return None

        # Choose reserved empty slot, or first available empty slot
        preferred_id = pending.get("slot_id")
        target_slot = next(
            (s for s in self.state["slots"] if s["slot_id"] == preferred_id and s["symbol"] is None),
            None,
        )
        if target_slot is None:
            target_slot = next((s for s in self.state["slots"] if s["symbol"] is None), None)
        if target_slot is None:
            return None

        with self._get_lock():
            cash_bal = float(self.state.get("cash_balance", 0.0))
            allocated = float(pending.get("allocated_cash") or 0.0)
            # Preserve explicit zero allocation (never substitute discretionary spending)
            if allocated <= 0:
                alerts = self.state.setdefault("capital_alerts", [])
                alerts.append({
                    "status": "INSUFFICIENT_CAPITAL",
                    "symbol": symbol,
                    "target_shares": 0,
                    "affordable_shares": 0,
                    "needed_cash": round(fill_price * 1.003, 2),
                    "available_cash": round(cash_bal, 2),
                    "reason": "Zero cash allocated after reserve buffer",
                    "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                })
                self.state["capital_alerts"] = alerts[-20:]
                if "deadline" in str(reason).lower():
                    pending_list.pop(target_idx)
                    self.state["pending_mc_entries"] = pending_list
                self.save_state()
                return None

            unit_cost = fill_price * 1.003
            target_shares = int(allocated / unit_cost)
            spendable = min(allocated, cash_bal * 0.995)
            shares = int(spendable / unit_cost)
            if shares <= 0:
                alerts = self.state.setdefault("capital_alerts", [])
                alerts.append({
                    "status": "INSUFFICIENT_CAPITAL",
                    "symbol": symbol,
                    "target_shares": max(1, target_shares),
                    "affordable_shares": 0,
                    "needed_cash": round(unit_cost, 2),
                    "available_cash": round(spendable, 2),
                    "reason": f"Insufficient capital for 1 share of {symbol} (need ₹{unit_cost:.2f}, avail ₹{spendable:.2f})",
                    "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                })
                self.state["capital_alerts"] = alerts[-20:]
                # Expire unfillable entry at deadline so it never blocks the symbol permanently
                if "deadline" in str(reason).lower():
                    pending_list.pop(target_idx)
                    self.state["pending_mc_entries"] = pending_list
                self.save_state()
                return None

            if target_shares > 0 and shares < target_shares:
                alerts = self.state.setdefault("capital_alerts", [])
                alerts.append({
                    "status": "PARTIALLY_INSUFFICIENT",
                    "symbol": symbol,
                    "target_shares": target_shares,
                    "affordable_shares": shares,
                    "needed_cash": round(target_shares * unit_cost, 2),
                    "available_cash": round(spendable, 2),
                    "reason": f"Partial fill for {symbol}: {shares}/{target_shares} shares due to available capital",
                    "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                })
                self.state["capital_alerts"] = alerts[-20:]

            vol = float(pending.get("volatility_20d") or 0.025)
            stop_dist = (
                min(self.vol_stop_max, max(self.vol_stop_min, self.vol_stop_mult * vol))
                if self.use_vol_adaptive_stop
                else self.stop_loss_threshold
            )
            stop_px = round(fill_price * (1.0 - stop_dist), 2)
            entry_dt = entry_date or datetime.now().date().isoformat()

            exec_px = round(fill_price * 1.0005, 2)
            gross_val = shares * exec_px
            buy_comm = calculate_statutory_costs(gross_val, is_buy=True)
            target_slot["symbol"] = symbol
            target_slot["entry_date"] = entry_dt
            target_slot["entry_price"] = exec_px
            target_slot["ltp"] = round(fill_price, 2)
            target_slot["current_shares"] = shares
            target_slot["original_shares"] = shares
            target_slot["peak_price"] = exec_px
            target_slot["peak_gain"] = 0.0
            target_slot["target_hit"] = False
            target_slot["volatility_20d"] = vol
            target_slot["stop_price"] = stop_px
            target_slot["holding_bar"] = 0
            target_slot["expiry_bar"] = self.holding_bars

            spent = gross_val + buy_comm
            self.state["cash_balance"] = max(0.0, cash_bal - spent)
            pending_list.pop(target_idx)
            self.state["pending_mc_entries"] = pending_list
            self.save_state()

            return {
                "action": "BUY_MC_ENTRY",
                "slot_id": target_slot["slot_id"],
                "symbol": symbol,
                "shares": shares,
                "price": round(fill_price, 2),
                "stop_price": stop_px,
                "cash_allocated": round(spendable, 2),
                "reason": reason,
            }

    def execute_mc_exit(
        self,
        slot_id: int,
        symbol: str,
        exit_price: float,
        reason: str = "MC Early Profit Exit",
    ) -> Optional[dict]:
        """Liquidates an active slot triggered by Stage-2 Exit Monte Carlo."""
        self.sync_state_from_disk()
        target_slot = next(
            (s for s in self.state["slots"] if s["slot_id"] == slot_id and s.get("symbol") == symbol),
            None,
        )
        if target_slot is None or int(target_slot.get("current_shares") or 0) <= 0 or exit_price <= 0:
            return None

        shares = int(target_slot["current_shares"])
        entry_px = float(target_slot.get("entry_price") or exit_price)
        entry_dt = target_slot.get("entry_date")
        exec_exit_px = round(exit_price * 0.9995, 2)
        gross_proceeds = shares * exec_exit_px
        sell_comm = calculate_statutory_costs(gross_proceeds, is_buy=False)
        proceeds = max(0.0, gross_proceeds - sell_comm)
        self.state["cash_balance"] = float(self.state.get("cash_balance", 0.0)) + proceeds

        ret = (exit_price / entry_px) - 1.0 if entry_px > 0 else 0.0
        if ret < 0:
            self.state["quarantine"][symbol] = self.quarantine_bars

        self._clear_slot(target_slot)
        self.save_state()

        return {
            "action": "MC_EARLY_EXIT",
            "slot_id": slot_id,
            "symbol": symbol,
            "shares": shares,
            "price": round(exit_price, 2),
            "entry_price": entry_px,
            "entry_date": entry_dt,
            "reason": reason,
        }

    def _clear_slot(self, slot: dict):
        slot["symbol"] = None
        slot["entry_date"] = None
        slot["entry_price"] = None
        slot["ltp"] = None
        slot["current_shares"] = 0
        slot["original_shares"] = 0
        slot["peak_price"] = None
        slot["peak_gain"] = 0.0
        slot["target_hit"] = False
        slot["stop_price"] = None
        slot["holding_bar"] = 0
        slot["expiry_bar"] = 0
        slot["volatility_20d"] = 0.025
        slot["pnl_pct"] = 0.0
        slot["day_change_pct"] = 0.0
