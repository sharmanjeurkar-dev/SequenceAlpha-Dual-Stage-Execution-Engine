import csv
import json
from datetime import datetime

import pytest

from utility.paper_trade import live_mc_engine
from utility.paper_trade.dual_paper_trader import DualPaperTradingEngine, PaperTradingEngine
from utility.paper_trade.state_manager import PortfolioStateManager


SYMBOL = "NSE:EXAMPLE-EQ"


@pytest.fixture
def manager(tmp_path):
    return PortfolioStateManager(str(tmp_path / "portfolio.json"), total_positions=2)


def test_deferred_shortlist_does_not_open_or_debit_position(manager):
    actions = manager.plan_eod_rebalance(
        [(SYMBOL, 0.03, 1.25), (SYMBOL, 0.02, 2), ("LOW_SKEW", 0.03, 1.24)],
        current_prices={SYMBOL: 95, "LOW_SKEW": 95}, is_bear_regime=False,
        macro_regime_info={}, defer_entries_to_mc=True,
    )

    saved = manager.load_state()
    assert actions == ([], [])
    assert saved["cash_balance"] == 1_000_000
    assert all(slot["symbol"] is None for slot in saved["slots"])
    pending, = saved["pending_mc_entries"]
    assert (pending["symbol"], pending["shortlist_price"], pending["tft_p50"]) == (SYMBOL, 95, 0.03)
    assert pending["allocated_cash"] > 95


def test_shortlist_below_one_share_records_alert_without_queueing(manager):
    manager.state["cash_balance"] = 100
    manager.plan_eod_rebalance(
        [(SYMBOL, 0.03, 2)], current_prices={SYMBOL: 100},
        is_bear_regime=False, macro_regime_info={}, defer_entries_to_mc=True,
    )

    saved = manager.load_state()
    assert saved["pending_mc_entries"] == []
    alert, = saved["capital_alerts"]
    assert (alert["status"], alert["symbol"], alert["affordable_shares"]) == (
        "INSUFFICIENT_CAPITAL", SYMBOL, 0,
    )
    assert saved["cash_balance"] == 100


@pytest.mark.parametrize("allocation", [0, 500])
def test_unaffordable_entry_is_retained_until_deadline(manager, allocation):
    manager.state.update(
        cash_balance=50, pending_mc_entries=[{"symbol": SYMBOL, "allocated_cash": allocation}],
    )

    assert manager.execute_pending_mc_entry(SYMBOL, 100, "streak") is None
    assert len(manager.load_state()["pending_mc_entries"]) == 1
    assert manager.execute_pending_mc_entry(SYMBOL, 100, "MC deadline hit") is None

    saved = manager.load_state()
    assert saved["pending_mc_entries"] == []
    assert saved["cash_balance"] == 50
    assert all(slot["symbol"] is None for slot in saved["slots"])
    assert [a["status"] for a in saved["capital_alerts"]] == ["INSUFFICIENT_CAPITAL"] * 2


def test_mc_fill_can_be_partial_and_uses_morning_cost_basis(manager):
    manager.state.update(cash_balance=250, pending_mc_entries=[{
        "symbol": SYMBOL, "slot_id": 1, "allocated_cash": 500, "shortlist_price": 90,
    }])

    order = manager.execute_pending_mc_entry(SYMBOL, 100, entry_date="2026-08-20")

    assert (order["slot_id"], order["shares"]) == (1, 2)
    saved = manager.load_state()
    slot = saved["slots"][1]
    assert (slot["entry_price"], slot["ltp"], slot["entry_date"]) == (100.05, 100, "2026-08-20")
    assert saved["cash_balance"] == pytest.approx(49.59)
    assert saved["pending_mc_entries"] == []
    alert, = saved["capital_alerts"]
    assert (alert["status"], alert["target_shares"], alert["affordable_shares"]) == (
        "PARTIALLY_INSUFFICIENT", 4, 2,
    )


def test_mc_exit_rejects_wrong_slot_and_books_net_proceeds_once(manager):
    manager.state["cash_balance"] = 100
    manager.state["slots"][0].update(
        symbol=SYMBOL, current_shares=2, entry_price=100.05, entry_date="2026-08-20",
    )

    assert manager.execute_mc_exit(1, SYMBOL, 110) is None
    order = manager.execute_mc_exit(0, SYMBOL, 110)
    assert (order["action"], order["shares"], order["entry_price"]) == ("MC_EARLY_EXIT", 2, 100.05)
    assert manager.execute_mc_exit(0, SYMBOL, 110) is None

    saved = manager.load_state()
    assert saved["cash_balance"] == pytest.approx(319.59)
    assert saved["slots"][0]["symbol"] is None
    assert saved["quarantine"] == {}


def test_legacy_state_without_queue_remains_readable(tmp_path):
    path = tmp_path / "legacy.json"
    path.write_text(json.dumps({"cash_balance": 75, "slots": []}))

    saved = PortfolioStateManager(str(path)).state

    assert saved == {"cash_balance": 75, "slots": [], "pending_mc_entries": []}


def test_5y_defers_entries_but_10y_rebalances_immediately(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "utility.paper_trade.macro_regime.evaluate_live_macro_regime",
        lambda: {"is_bear_regime": False},
    )
    account_files = {
        f"account_{account}_{kind}_file": str(tmp_path / f"{account}-{kind}.{ext}")
        for account in (1, 2)
        for kind, ext in (("state", "json"), ("orders", "csv"), ("trades", "csv"), ("summary", "csv"))
    }
    engine = DualPaperTradingEngine(
        **account_files, dual_summary_file=str(tmp_path / "dual.csv"),
    )

    orders = engine.execute_afternoon_rebalance(
        [(SYMBOL, 0.05, 2)], [(SYMBOL, 0.05)], {SYMBOL: 100},
        is_bear_regime=False, defer_entries_to_mc=True,
    )

    assert orders["account_1"] == []
    assert [order["symbol"] for order in orders["account_2"]] == [SYMBOL]
    assert [item["symbol"] for item in engine.account_1.mgr.state["pending_mc_entries"]] == [SYMBOL]
    assert engine.account_2.mgr.state["pending_mc_entries"] == []


def test_mc_orders_and_trade_log_reconcile_with_cash(tmp_path, monkeypatch):
    engine = PaperTradingEngine(
        state_file=str(tmp_path / "state.json"), orders_log_file=str(tmp_path / "orders.csv"),
        trades_log_file=str(tmp_path / "trades.csv"), summary_file=str(tmp_path / "summary.csv"),
        total_positions=1,
    )
    engine.mgr.state.update(cash_balance=500, pending_mc_entries=[
        {"symbol": SYMBOL, "allocated_cash": 250, "shortlist_price": 95},
    ])
    engine.mgr.save_state()
    monkeypatch.setattr(live_mc_engine, "_resolve_intraday_stem", lambda symbol: None)
    monkeypatch.setattr(live_mc_engine, "simulate_exit_price", lambda **kwargs: (110, 110, 108))

    buy, = engine.execute_morning_mc_entries(
        {SYMBOL: 100}, now_dt=datetime(2026, 8, 21, 10, 45),
    )
    # Friday to Monday: enough trading bars for an early exit, before expiry.
    sell, = engine.execute_afternoon_mc_exits(
        {SYMBOL: 110}, {SYMBOL: {"p50": 0.03}}, sim_date="2026-08-24",
    )

    assert buy["shares"] == sell["shares"] == 2
    with open(engine.orders_log_file, newline="") as stream:
        entry, exit_order = list(csv.DictReader(stream))
    with open(engine.trades_log_file, newline="") as stream:
        trade, = list(csv.DictReader(stream))
    assert (float(entry["price"]), float(exit_order["price"])) == (100.05, 109.95)
    assert trade["entry_date"] == "2026-08-21"
    assert float(trade["net_pnl"]) == pytest.approx(float(exit_order["pnl"]))
    assert engine.mgr.load_state()["cash_balance"] == pytest.approx(500 + float(trade["net_pnl"]))
