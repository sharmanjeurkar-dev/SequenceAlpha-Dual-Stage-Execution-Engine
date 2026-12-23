"""
Single-Account Live Paper Trading Engine for SequenceAlpha (Champion Strategy).
Executes the Afternoon EOD Continuous Entry (14:50 IST) strategy with:
- Upside/Downside Skew Filter: p90 / |p10| >= 1.25
- Positive Conviction Gate: p50 > 0.0
- Flat -4.5% Initial Stop + Target 1 (+6.0% book 50%) + Break-Even Ratchet (+1.0%) + Dynamic Trailing Stop
- Realistic NSE Delivery statutory transaction costs, 5 bps slippage, and automated daily auditing.
"""

import json
import os
import shutil
import sys
from datetime import date, datetime
from typing import Dict, List, Optional, Set, Tuple

import numpy as np
import pandas as pd

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, BASE_DIR)

from utility.paper_trade.state_manager import PortfolioStateManager


class PaperTradingEngine:
    def __init__(
        self,
        state_file: str = "portfolio_state.json",
        initial_capital: float = 1_000_000.0,
        orders_log_file: str = "paper_orders_log.csv",
        trades_log_file: str = "paper_trades_log.csv",
        summary_file: str = "paper_trading_daily_summary.csv",
        slippage_perc: float = 0.0005,  # 5 bps execution slippage
        min_score: float = 0.0,
        min_upside_skew: float = 1.25,
        account_name: str = "Account 1",
        **mgr_kwargs,
    ):
        self.state_file = state_file if os.path.isabs(state_file) else os.path.join(BASE_DIR, state_file)
        self.initial_capital = initial_capital
        self.orders_log_file = orders_log_file if os.path.isabs(orders_log_file) else os.path.join(BASE_DIR, orders_log_file)
        self.trades_log_file = trades_log_file if os.path.isabs(trades_log_file) else os.path.join(BASE_DIR, trades_log_file)
        self.summary_file = summary_file if os.path.isabs(summary_file) else os.path.join(BASE_DIR, summary_file)
        self.slippage_perc = slippage_perc
        self.min_score = min_score
        self.min_upside_skew = min_upside_skew
        self.account_name = account_name

        # Initialize the state manager
        self.mgr = PortfolioStateManager(
            state_file=self.state_file,
            min_score=min_score,
            min_upside_skew=min_upside_skew,
            **mgr_kwargs,
        )

        # Ensure order, trade, and daily summary CSV log files exist with headers
        self._init_csv_logs()

    def _init_csv_logs(self):
        if not os.path.exists(self.orders_log_file):
            df = pd.DataFrame(columns=[
                "order_id", "timestamp", "symbol", "action",
                "shares", "price", "turnover", "commission", "slippage", "reason",
                "pnl", "pnl_pct"
            ])
            df.to_csv(self.orders_log_file, index=False)

        if not os.path.exists(self.trades_log_file):
            df = pd.DataFrame(columns=[
                "trade_id", "symbol", "entry_date", "exit_date",
                "holding_days", "shares", "entry_price", "exit_price",
                "cost_basis", "exit_value", "gross_pnl", "total_commission",
                "net_pnl", "net_return_pct", "outcome", "exit_reason"
            ])
            df.to_csv(self.trades_log_file, index=False)

        if not os.path.exists(self.summary_file):
            df = pd.DataFrame(columns=[
                "date", "portfolio_value", "cash_balance", "invested_value",
                "pnl_day", "cum_return_pct", "active_slots",
                "win_rate_pct", "total_trades"
            ])
            df.to_csv(self.summary_file, index=False)

    def calculate_statutory_costs(self, turnover: float, is_buy: bool) -> float:
        """
        Calculates realistic NSE delivery commissions, STT, turnover charges, and GST.
        """
        stt = turnover * 0.001  # 0.1% STT on both buy and sell
        brokerage = min(20.0, turnover * 0.0003)  # 0.03% capped at ₹20
        exch_turnover = turnover * 0.0000345
        sebi_turnover = turnover * 0.000001
        gst = (brokerage + exch_turnover) * 0.18
        stamp = (turnover * 0.00015) if is_buy else 0.0
        return round(stt + brokerage + exch_turnover + sebi_turnover + gst + stamp, 2)

    def log_order(
        self,
        action: str,
        symbol: str,
        shares: int,
        price: float,
        reason: str = "",
        sim_date: Optional[str] = None,
        pnl: Optional[float] = None,
        pnl_pct: Optional[float] = None,
    ):
        """Logs simulated order execution with slippage, realistic fees, and realized PnL on exits."""
        slip_mult = (1.0 + self.slippage_perc) if "BUY" in action else (1.0 - self.slippage_perc)
        exec_price = round(price * slip_mult, 2)
        turnover = round(shares * exec_price, 2)
        comm = self.calculate_statutory_costs(turnover, is_buy="BUY" in action)

        ts_str = f"{sim_date}T14:50:00" if sim_date else datetime.now().isoformat()
        order_df = pd.DataFrame([{
            "order_id": int(datetime.now().timestamp() * 1000),
            "timestamp": ts_str,
            "symbol": symbol,
            "action": action,
            "shares": shares,
            "price": exec_price,
            "turnover": turnover,
            "commission": comm,
            "slippage": round(abs(exec_price - price) * shares, 2),
            "reason": reason,
            "pnl": pnl if pnl is not None else "",
            "pnl_pct": pnl_pct if pnl_pct is not None else "",
        }])
        order_df.to_csv(self.orders_log_file, mode="a", header=False, index=False)
        return exec_price, comm

    def log_closed_trade(
        self,
        symbol: str,
        entry_date: str,
        entry_price: float,
        exit_price: float,
        shares: int,
        reason: str,
        exit_date: Optional[str] = None,
    ):
        """Logs closed trade metrics to trades CSV."""
        dt_exit = exit_date or date.today().isoformat()
        try:
            h_days = max(0, (date.fromisoformat(dt_exit) - date.fromisoformat(entry_date)).days)
        except Exception:
            h_days = 5

        cost_basis = round(shares * entry_price, 2)
        exit_val = round(shares * exit_price, 2)
        entry_comm = self.calculate_statutory_costs(cost_basis, is_buy=True)
        exit_comm = self.calculate_statutory_costs(exit_val, is_buy=False)
        total_comm = round(entry_comm + exit_comm, 2)

        gross_pnl = round(exit_val - cost_basis, 2)
        net_pnl = round(gross_pnl - total_comm, 2)
        ret_pct = round((net_pnl / cost_basis) * 100, 2) if cost_basis > 0 else 0.0

        trade_df = pd.DataFrame([{
            "trade_id": int(datetime.now().timestamp() * 1000),
            "symbol": symbol,
            "entry_date": entry_date,
            "exit_date": dt_exit,
            "holding_days": h_days,
            "shares": shares,
            "entry_price": round(entry_price, 2),
            "exit_price": exit_price,
            "cost_basis": cost_basis,
            "exit_value": exit_val,
            "gross_pnl": gross_pnl,
            "total_commission": total_comm,
            "net_pnl": net_pnl,
            "net_return_pct": ret_pct,
            "outcome": "WIN" if net_pnl > 0 else "LOSS",
            "exit_reason": reason,
        }])
        trade_df.to_csv(self.trades_log_file, mode="a", header=False, index=False)

    def process_intraday_market_ticks(
        self,
        current_prices: Dict[str, float],
        sim_date: Optional[str] = None,
    ) -> List[dict]:
        """
        Executes real-time tick monitoring for the afternoon entry portfolio:
        - Target 1 (+6.0%): Books 50% shares and ratchets stop to +1.0% Break-Even floor
        - Dynamic Trailing Stop: Sells remaining 50% shares
        - Emergency Cut (-4.5%): Sells 100% shares and adds to quarantine
        """
        actions = self.mgr.process_intraday_ticks(current_prices)
        for act in actions:
            entry_px = act.get("entry_price", act["price"])
            cost_basis = round(act["shares"] * entry_px, 2)
            slip_mult = 1.0 - self.slippage_perc
            exec_px_est = round(act["price"] * slip_mult, 2)
            exit_val = round(act["shares"] * exec_px_est, 2)
            entry_comm = self.calculate_statutory_costs(cost_basis, is_buy=True)
            exit_comm = self.calculate_statutory_costs(exit_val, is_buy=False)
            total_comm = round(entry_comm + exit_comm, 2)
            gross_pnl = round(exit_val - cost_basis, 2)
            net_pnl = round(gross_pnl - total_comm, 2)
            ret_pct = round((net_pnl / cost_basis) * 100, 2) if cost_basis > 0 else 0.0

            exec_px, comm = self.log_order(
                action=act["action"],
                symbol=act["symbol"],
                shares=act["shares"],
                price=act["price"],
                reason=act["reason"],
                sim_date=sim_date,
                pnl=net_pnl,
                pnl_pct=ret_pct,
            )
            self.log_closed_trade(
                symbol=act["symbol"],
                entry_date=act.get("entry_date", sim_date or date.today().isoformat()),
                entry_price=entry_px,
                exit_price=exec_px,
                shares=act["shares"],
                reason=act["reason"],
                exit_date=sim_date,
            )
        return actions

    def execute_afternoon_rebalance(
        self,
        candidates: List[Tuple],
        liquid_cash: Optional[float] = None,
        current_prices: Dict[str, float] = None,
        volatilities: Dict[str, float] = None,
        upside_skews: Dict[str, float] = None,
        is_bear_regime: Optional[bool] = None,
        sim_date: Optional[str] = None,
        defer_entries_to_mc: bool = False,
    ) -> List[dict]:
        """
        Executes the afternoon EOD rebalance at 14:50 IST.
        When `defer_entries_to_mc=True`, Day-5 exits run immediately while newly shortlisted
        candidates are queued in `pending_mc_entries` for next morning's 09:15-10:45 MC entry.
        """
        if liquid_cash is None:
            liquid_cash = self.mgr.state.get("cash_balance", self.initial_capital)
        if current_prices is None:
            current_prices = {}
        if volatilities is None:
            volatilities = {}

        exits, buys = self.mgr.plan_eod_rebalance(
            candidates=candidates,
            liquid_cash=liquid_cash,
            current_prices=current_prices,
            volatilities=volatilities,
            upside_skews=upside_skews,
            is_bear_regime=is_bear_regime,
            defer_entries_to_mc=defer_entries_to_mc,
        )

        # Override entry_date on newly opened slots when running historical date simulation
        if sim_date is not None:
            bought_slot_ids = {b["slot_id"] for b in buys}
            for s in self.mgr.state["slots"]:
                if s["slot_id"] in bought_slot_ids:
                    s["entry_date"] = sim_date
            self.mgr.save_state()

        for ex in exits:
            entry_px = ex.get("entry_price", ex["price"])
            cost_basis = round(ex["shares"] * entry_px, 2)
            slip_mult = 1.0 - self.slippage_perc
            exec_px_est = round(ex["price"] * slip_mult, 2)
            exit_val = round(ex["shares"] * exec_px_est, 2)
            entry_comm = self.calculate_statutory_costs(cost_basis, is_buy=True)
            exit_comm = self.calculate_statutory_costs(exit_val, is_buy=False)
            total_comm = round(entry_comm + exit_comm, 2)
            gross_pnl = round(exit_val - cost_basis, 2)
            net_pnl = round(gross_pnl - total_comm, 2)
            ret_pct = round((net_pnl / cost_basis) * 100, 2) if cost_basis > 0 else 0.0

            exec_px, comm = self.log_order(
                action=ex["action"],
                symbol=ex["symbol"],
                shares=ex["shares"],
                price=ex["price"],
                reason=ex["reason"],
                sim_date=sim_date,
                pnl=net_pnl,
                pnl_pct=ret_pct,
            )
            self.log_closed_trade(
                symbol=ex["symbol"],
                entry_date=ex.get("entry_date", sim_date or date.today().isoformat()),
                entry_price=entry_px,
                exit_price=exec_px,
                shares=ex["shares"],
                reason=ex["reason"],
                exit_date=sim_date,
            )

        for b in buys:
            self.log_order(
                action=b["action"],
                symbol=b["symbol"],
                shares=b["shares"],
                price=b["price"],
                reason=f"EOD 14:50 Continuous Entry cash=₹{b['cash_allocated']}",
                sim_date=sim_date,
            )
        return buys

    def execute_morning_mc_entries(
        self,
        current_prices: Dict[str, float],
        now_dt: Optional[datetime] = None,
        live_5m_bars: Optional[Dict[str, pd.DataFrame]] = None,
        sim_date: Optional[str] = None,
    ) -> List[dict]:
        """
        Evaluates all shortlisted candidates in `pending_mc_entries` using Stage-1 Monte Carlo
        (09:15-10:45 IST, 5-min bars) and fills slots strictly at the morning MC fill price.
        """
        self.mgr.sync_state_from_disk()
        pending = self.mgr.state.get("pending_mc_entries", [])
        if not pending:
            return []

        from utility.paper_trade.live_mc_engine import evaluate_pending_entries_step

        def _on_fill(pend_item: dict, fill_px: float, reason: str, _is_bps: float) -> Optional[dict]:
            order = self.mgr.execute_pending_mc_entry(
                symbol=pend_item["symbol"],
                fill_price=fill_px,
                reason=reason,
                entry_date=sim_date or (now_dt.date().isoformat() if now_dt else None),
            )
            if order:
                self.log_order(
                    action=order["action"],
                    symbol=order["symbol"],
                    shares=order["shares"],
                    price=order["price"],
                    reason=order["reason"],
                    sim_date=sim_date,
                )
            return order

        executed = evaluate_pending_entries_step(
            pending_entries=pending,
            current_prices=current_prices,
            now_dt=now_dt,
            live_5m_bars=live_5m_bars,
            on_trigger_fill=_on_fill,
        )
        # Persist updated streak / last_p_wait / last_signal on remaining pending items
        self.mgr.save_state()
        return executed

    def execute_afternoon_mc_exits(
        self,
        current_prices: Dict[str, float],
        tft_quantiles: Dict[str, Dict[str, float]],
        sim_date: Optional[str] = None,
    ) -> List[dict]:
        """
        Evaluates Stage-2 Exit Monte Carlo on held positions and books early profit
        whenever LTP >= P_wait continuation value.
        """
        self.mgr.sync_state_from_disk()
        from utility.paper_trade.live_mc_engine import evaluate_mc_exits_for_slots

        # Refresh holding_bar for all active positions before evaluating Exit MC
        eval_dt = (
            pd.to_datetime(sim_date).date()
            if sim_date
            else datetime.now().date()
        )
        for s in self.mgr.state.get("slots", []):
            if s.get("symbol") and int(s.get("current_shares") or 0) > 0 and s.get("entry_date"):
                try:
                    entry_dt = pd.to_datetime(s["entry_date"]).date()
                    if eval_dt > entry_dt:
                        bdays = max(1, int(np.busday_count(entry_dt, eval_dt)))
                        s["holding_bar"] = max(int(s.get("holding_bar") or 0), bdays)
                except Exception:
                    pass

        recs = evaluate_mc_exits_for_slots(
            slots=self.mgr.state.get("slots", []),
            current_prices=current_prices,
            tft_quantiles=tft_quantiles,
        )
        executed: List[dict] = []
        for rec in recs:
            ex = self.mgr.execute_mc_exit(
                slot_id=rec["slot_id"],
                symbol=rec["symbol"],
                exit_price=rec["price"],
                reason=rec["reason"],
            )
            if not ex:
                continue
            entry_px = ex.get("entry_price", ex["price"])
            cost_basis = round(ex["shares"] * entry_px, 2)
            exec_px_est = round(ex["price"] * (1.0 - self.slippage_perc), 2)
            exit_val = round(ex["shares"] * exec_px_est, 2)
            total_comm = round(
                self.calculate_statutory_costs(cost_basis, is_buy=True)
                + self.calculate_statutory_costs(exit_val, is_buy=False),
                2,
            )
            net_pnl = round((exit_val - cost_basis) - total_comm, 2)
            ret_pct = round((net_pnl / cost_basis) * 100, 2) if cost_basis > 0 else 0.0

            exec_px, _ = self.log_order(
                action=ex["action"],
                symbol=ex["symbol"],
                shares=ex["shares"],
                price=ex["price"],
                reason=ex["reason"],
                sim_date=sim_date,
                pnl=net_pnl,
                pnl_pct=ret_pct,
            )
            self.log_closed_trade(
                symbol=ex["symbol"],
                entry_date=ex.get("entry_date", sim_date or date.today().isoformat()),
                entry_price=entry_px,
                exit_price=exec_px,
                shares=ex["shares"],
                reason=ex["reason"],
                exit_date=sim_date,
            )
            executed.append(ex)
        return executed

    def audit_daily_summary(
        self,
        current_prices: Dict[str, float],
        sim_date: Optional[str] = None,
    ) -> dict:
        """
        Computes EOD portfolio valuation, daily PnL, cumulative return,
        and logs metrics into paper_trading_daily_summary.csv.
        """
        today_str = sim_date or date.today().isoformat()
        prev_val = self.mgr.state.get("portfolio_value", self.initial_capital)

        cash_bal = self.mgr.state.get("cash_balance", 0.0)
        invested_val = 0.0
        active_slots = 0
        for s in self.mgr.state["slots"]:
            if s["symbol"]:
                active_slots += 1
                invested_val += s["current_shares"] * current_prices.get(s["symbol"], s["entry_price"] or 100.0)

        total_val = cash_bal + invested_val

        trades_df = pd.read_csv(self.trades_log_file) if os.path.exists(self.trades_log_file) else pd.DataFrame()
        if not trades_df.empty:
            full_pos = trades_df.groupby(["symbol", "entry_date"], as_index=False)["net_pnl"].sum()
            win_rate = (full_pos["net_pnl"] > 0).mean() * 100
            total_trades = len(full_pos)
        else:
            win_rate = 0.0
            total_trades = 0

        cum_ret = ((total_val / self.initial_capital) - 1.0) * 100
        pnl_day = total_val - prev_val

        summary_row = {
            "date": today_str,
            "portfolio_value": round(total_val, 2),
            "cash_balance": round(cash_bal, 2),
            "invested_value": round(invested_val, 2),
            "pnl_day": round(pnl_day, 2),
            "cum_return_pct": round(cum_ret, 2),
            "active_slots": active_slots,
            "win_rate_pct": round(win_rate, 2),
            "total_trades": total_trades,
        }

        self.mgr.state["portfolio_value"] = round(total_val, 2)
        self.mgr.save_state()

        sum_df = pd.DataFrame([summary_row])
        sum_df.to_csv(self.summary_file, mode="a", header=False, index=False)

        return summary_row


class DualPaperTradingEngine:
    """
    Dual-Account Live Paper Trading Engine for SequenceAlpha.
    Manages two independent trading accounts side-by-side:
    - Account 1 (5Y Champion Model):
        * Raw return predictions
        * Option A Macro Gate (NIFTY 50 + NASDAQ 100 200D Trend)
        * Conviction Gate: p50 > 0.0
        * Skew Filter: p90 / |p10| >= 1.25
    - Account 2 (10Y National Champion Model):
        * Calibrated cross-sectional rank predictions [-1, 1]
        * Option A Macro Gate (NIFTY 50 + NASDAQ 100 200D Trend)
        * High-Conviction Decile Hurdle: p50 >= 0.035
        * Skew Filter: min_upside_skew = 0.0 (unrestricted)
    """

    def __init__(
        self,
        account_1_state_file: str = "portfolio_state_account_1_5y.json",
        account_1_orders_file: str = "paper_orders_log_account_1_5y.csv",
        account_1_trades_file: str = "paper_trades_log_account_1_5y.csv",
        account_1_summary_file: str = "paper_trading_daily_summary_account_1_5y.csv",
        account_2_state_file: str = "portfolio_state_account_2_10y.json",
        account_2_orders_file: str = "paper_orders_log_account_2_10y.csv",
        account_2_trades_file: str = "paper_trades_log_account_2_10y.csv",
        account_2_summary_file: str = "paper_trading_daily_summary_account_2_10y.csv",
        dual_summary_file: str = "paper_trading_dual_daily_summary.csv",
        initial_capital: float = 1_000_000.0,
        slippage_perc: float = 0.0005,
    ):
        self.account_1 = PaperTradingEngine(
            state_file=account_1_state_file,
            initial_capital=initial_capital,
            orders_log_file=account_1_orders_file,
            trades_log_file=account_1_trades_file,
            summary_file=account_1_summary_file,
            slippage_perc=slippage_perc,
            min_score=0.0,
            min_upside_skew=1.25,
            account_name="Account 1 (5Y Champion)",
        )
        self.account_2 = PaperTradingEngine(
            state_file=account_2_state_file,
            initial_capital=initial_capital,
            orders_log_file=account_2_orders_file,
            trades_log_file=account_2_trades_file,
            summary_file=account_2_summary_file,
            slippage_perc=slippage_perc,
            min_score=0.035,
            min_upside_skew=0.0,
            account_name="Account 2 (10Y National Champion)",
        )
        self.dual_summary_file = dual_summary_file if os.path.isabs(dual_summary_file) else os.path.join(BASE_DIR, dual_summary_file)
        self._init_dual_summary_log()

    def _init_dual_summary_log(self):
        if not os.path.exists(self.dual_summary_file):
            df = pd.DataFrame(columns=[
                "date",
                "acc1_pv", "acc1_cash", "acc1_day_pnl", "acc1_cum_ret", "acc1_slots", "acc1_win_rate",
                "acc2_pv", "acc2_cash", "acc2_day_pnl", "acc2_cum_ret", "acc2_slots", "acc2_win_rate",
                "alpha_spread_pct", "macro_regime"
            ])
            df.to_csv(self.dual_summary_file, index=False)

    def get_active_symbols(self) -> Set[str]:
        """Returns union of all active slot symbols and pending MC entries across both accounts."""
        syms: Set[str] = set()
        for acc in (self.account_1, self.account_2):
            for s in acc.mgr.state.get("slots", []):
                if isinstance(s, dict) and s.get("symbol"):
                    syms.add(s["symbol"])
            for p in acc.mgr.state.get("pending_mc_entries", []):
                if isinstance(p, dict) and p.get("symbol"):
                    syms.add(p["symbol"])
        return syms

    def process_intraday_market_ticks(
        self,
        current_prices: Dict[str, float],
        sim_date: Optional[str] = None,
    ) -> Dict[str, List[dict]]:
        """Evaluates intraday ticks independently on both accounts."""
        actions_1 = self.account_1.process_intraday_market_ticks(current_prices, sim_date=sim_date)
        actions_2 = self.account_2.process_intraday_market_ticks(current_prices, sim_date=sim_date)

        # Mirror Account 1 state to legacy portfolio_state.json for backwards compatibility
        try:
            shutil.copy(self.account_1.state_file, "portfolio_state.json")
        except Exception:
            pass

        return {"account_1": actions_1, "account_2": actions_2}

    def execute_afternoon_rebalance(
        self,
        candidates_5y: List[Tuple],
        candidates_10y: List[Tuple],
        current_prices: Dict[str, float],
        volatilities: Optional[Dict[str, float]] = None,
        upside_skews_5y: Optional[Dict[str, float]] = None,
        is_bear_regime: Optional[bool] = None,
        sim_date: Optional[str] = None,
        defer_entries_to_mc: bool = False,
    ) -> Dict[str, List[dict]]:
        """Executes 14:50 IST rebalance on both accounts independently (optionally deferring entries to morning MC)."""
        buys_1 = self.account_1.execute_afternoon_rebalance(
            candidates=candidates_5y,
            current_prices=current_prices,
            volatilities=volatilities,
            upside_skews=upside_skews_5y,
            is_bear_regime=is_bear_regime,
            sim_date=sim_date,
            defer_entries_to_mc=defer_entries_to_mc,
        )
        buys_2 = self.account_2.execute_afternoon_rebalance(
            candidates=candidates_10y,
            current_prices=current_prices,
            volatilities=volatilities,
            upside_skews=None,  # Account 2 does not use skew filter
            is_bear_regime=is_bear_regime,
            sim_date=sim_date,
            defer_entries_to_mc=defer_entries_to_mc,
        )

        try:
            shutil.copy(self.account_1.state_file, "portfolio_state.json")
        except Exception:
            pass

        return {"account_1": buys_1, "account_2": buys_2}

    def execute_morning_mc_entries(
        self,
        current_prices: Dict[str, float],
        now_dt: Optional[datetime] = None,
        live_5m_bars: Optional[Dict[str, pd.DataFrame]] = None,
        sim_date: Optional[str] = None,
    ) -> Dict[str, List[dict]]:
        """Evaluates Stage-1 morning MC entries across both accounts."""
        fills_1 = self.account_1.execute_morning_mc_entries(
            current_prices=current_prices,
            now_dt=now_dt,
            live_5m_bars=live_5m_bars,
            sim_date=sim_date,
        )
        fills_2 = self.account_2.execute_morning_mc_entries(
            current_prices=current_prices,
            now_dt=now_dt,
            live_5m_bars=live_5m_bars,
            sim_date=sim_date,
        )
        try:
            shutil.copy(self.account_1.state_file, "portfolio_state.json")
        except Exception:
            pass
        return {"account_1": fills_1, "account_2": fills_2}

    def execute_afternoon_mc_exits(
        self,
        current_prices: Dict[str, float],
        tft_quantiles_5y: Dict[str, Dict[str, float]],
        tft_quantiles_10y: Dict[str, Dict[str, float]],
        sim_date: Optional[str] = None,
    ) -> Dict[str, List[dict]]:
        """Evaluates Stage-2 Exit MC on held positions across both accounts."""
        exits_1 = self.account_1.execute_afternoon_mc_exits(
            current_prices=current_prices,
            tft_quantiles=tft_quantiles_5y,
            sim_date=sim_date,
        )
        exits_2 = self.account_2.execute_afternoon_mc_exits(
            current_prices=current_prices,
            tft_quantiles=tft_quantiles_10y,
            sim_date=sim_date,
        )
        try:
            shutil.copy(self.account_1.state_file, "portfolio_state.json")
        except Exception:
            pass
        return {"account_1": exits_1, "account_2": exits_2}

    def audit_daily_summary(
        self,
        current_prices: Dict[str, float],
        sim_date: Optional[str] = None,
    ) -> Dict[str, dict]:
        """Audits both accounts and persists daily comparison metric ledger."""
        sum_1 = self.account_1.audit_daily_summary(current_prices, sim_date=sim_date)
        sum_2 = self.account_2.audit_daily_summary(current_prices, sim_date=sim_date)

        try:
            shutil.copy(self.account_1.summary_file, "paper_trading_daily_summary.csv")
            shutil.copy(self.account_1.state_file, "portfolio_state.json")
        except Exception:
            pass

        d_str = sim_date or date.today().isoformat()
        spread = sum_2.get("cum_return_pct", 0.0) - sum_1.get("cum_return_pct", 0.0)
        macro_str = self.account_1.mgr.state.get("macro_regime", {}).get("regime_status", "NORMAL")
        row = [{
            "date": d_str,
            "acc1_pv": sum_1.get("portfolio_value", 0.0),
            "acc1_cash": sum_1.get("cash_balance", 0.0),
            "acc1_day_pnl": sum_1.get("pnl_day", 0.0),
            "acc1_cum_ret": sum_1.get("cum_return_pct", 0.0),
            "acc1_slots": sum_1.get("active_slots", 0),
            "acc1_win_rate": sum_1.get("win_rate_pct", 0.0),
            "acc2_pv": sum_2.get("portfolio_value", 0.0),
            "acc2_cash": sum_2.get("cash_balance", 0.0),
            "acc2_day_pnl": sum_2.get("pnl_day", 0.0),
            "acc2_cum_ret": sum_2.get("cum_return_pct", 0.0),
            "acc2_slots": sum_2.get("active_slots", 0),
            "acc2_win_rate": sum_2.get("win_rate_pct", 0.0),
            "alpha_spread_pct": round(spread, 2),
            "macro_regime": macro_str,
        }]
        pd.DataFrame(row).to_csv(self.dual_summary_file, mode="a", header=False, index=False)
        return {"account_1": sum_1, "account_2": sum_2}


if __name__ == "__main__":
    import argparse
    import sys

    sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
    from Data.historical_data.historical_data_scraper import HISTORICAL_DATA_PATH, _safe_filename
    from utility.backtest.generate_backtest_signals import OUTPUT_CACHE_PATH

    parser = argparse.ArgumentParser(description="Replay Single-Account 14:50 EOD Champion Paper Trading")
    parser.add_argument("--days", type=int, default=6, help="Number of recent OOS trading days to simulate")
    parser.add_argument("--reset", action="store_true", help="Reset state and CSV logs before replaying")
    args = parser.parse_args()

    if args.reset:
        for f in ["portfolio_state.json", "paper_orders_log.csv", "paper_trades_log.csv", "paper_trading_daily_summary.csv"]:
            if os.path.exists(f):
                os.remove(f)

    if not os.path.exists(OUTPUT_CACHE_PATH):
        raise FileNotFoundError(f"OOS predictions cache not found at {OUTPUT_CACHE_PATH}. Run `python utility/backtest/engine.py` first.")

    preds_df = pd.read_parquet(OUTPUT_CACHE_PATH)
    preds_df["date_str"] = pd.to_datetime(preds_df["date"]).dt.strftime("%Y-%m-%d")
    sim_dates = sorted(preds_df["date_str"].unique())[-args.days :]

    print(f"Simulating {len(sim_dates)} trading days ({sim_dates[0]} -> {sim_dates[-1]}) on 14:50 EOD Champion Account...")
    engine = PaperTradingEngine()

    # Cache OHLCV DataFrames for symbols in sim_dates
    symbols = preds_df[preds_df["date_str"].isin(sim_dates)]["symbol"].unique()
    price_cache = {}
    for sym in symbols:
        fp = os.path.join(HISTORICAL_DATA_PATH, _safe_filename(sym))
        if os.path.isfile(fp):
            df_p = pd.read_parquet(fp)
            df_p.index = pd.to_datetime(df_p.index).tz_localize(None)
            df_p["vol_20d"] = df_p["Close"].pct_change().rolling(20).std().fillna(0.025)
            price_cache[sym] = df_p

    for d_str in sim_dates:
        dt_obj = pd.Timestamp(d_str)
        # 1. Intraday tick simulation (Low for stops, High for Target 1, Close for EOD)
        low_prices, high_prices, close_prices, vols = {}, {}, {}, {}
        for sym, df_p in price_cache.items():
            if dt_obj in df_p.index:
                row = df_p.loc[dt_obj]
                if isinstance(row, pd.DataFrame):
                    row = row.iloc[-1]
                low_prices[sym] = float(row["Low"])
                high_prices[sym] = float(row["High"])
                close_prices[sym] = float(row["Close"])
                vols[sym] = float(row["vol_20d"])

        engine.process_intraday_market_ticks(low_prices, sim_date=d_str)
        engine.process_intraday_market_ticks(high_prices, sim_date=d_str)

        # 2. Build 14:50 EOD candidates ranked by Quantile Sharpe
        day_preds = preds_df[preds_df["date_str"] == d_str]
        candidates = []
        upside_skews = {}
        for _, r in day_preds.iterrows():
            sym = r["symbol"]
            if sym not in close_prices:
                continue
            p10 = float(r["p10"])
            p50 = float(r["p50_returns_predicted"])
            p90 = float(r["p90"])
            skew = p90 / max(abs(p10), 1e-4)
            upside_skews[sym] = skew
            candidates.append((sym, p50, skew))

        candidates.sort(key=lambda x: x[1], reverse=True)
        engine.execute_afternoon_rebalance(
            candidates=candidates,
            current_prices=close_prices,
            volatilities=vols,
            upside_skews=upside_skews,
            sim_date=d_str,
        )
        summary = engine.audit_daily_summary(close_prices, sim_date=d_str)
        print(
            f"  [{d_str}] Equity: ₹{summary['portfolio_value']:,.2f} | "
            f"Day PnL: ₹{summary['pnl_day']:+,.2f} ({summary['cum_return_pct']:+.2f}%) | "
            f"Slots: {summary['active_slots']}/15 | Win Rate: {summary['win_rate_pct']:.1f}%"
        )

