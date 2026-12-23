import importlib.util
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


@pytest.fixture
def live_data(monkeypatch, tmp_path):
    # The script initializes the broker and the account engines on import.
    from Data.broker_data import Fyersbrocker
    from utility.paper_trade import dual_paper_trader

    monkeypatch.setattr(Fyersbrocker, "FyersBrocker", Mock(return_value=SimpleNamespace(
        client_id="test", secret_id="test", get_token=Mock(return_value="test"),
    )))
    monkeypatch.setattr(dual_paper_trader, "DualPaperTradingEngine", Mock(return_value=SimpleNamespace(
        account_1=SimpleNamespace(mgr=Mock()),
        account_2=SimpleNamespace(mgr=Mock()),
    )))
    # This module only consumes the path; the signal generator loads the ML stack.
    monkeypatch.setitem(
        sys.modules, "utility.backtest.generate_backtest_signals",
        SimpleNamespace(OUTPUT_CACHE_PATH=str(tmp_path / "signals.parquet")),
    )
    source = Path(__file__).resolve().parents[1] / "live-market-trading" / "live_data.py"
    spec = importlib.util.spec_from_file_location("live_data_under_test", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_morning_mc_requires_current_tradable_quote_even_at_deadline(live_data, monkeypatch):
    class Deadline(datetime):
        @classmethod
        def now(cls):
            return cls(2026, 8, 20, 10, 45)

    monkeypatch.setattr(live_data, "datetime", Deadline)
    engine = live_data.dual_engine
    engine.account_1.mgr.state = {"pending_mc_entries": [
        {"symbol": "FRESH"}, {"symbol": "STALE"}, {"symbol": "BLOCKED"}, {"symbol": "REFRESHED"},
    ]}
    engine.account_2.mgr.state = {"pending_mc_entries": []}
    engine.execute_morning_mc_entries = Mock(return_value={"account_1": [], "account_2": []})
    live_data.live_pool_bar.update({
        "FRESH": {"ltp": 100, "updated_at": "2026-08-20 10:44:00"},
        "STALE": {"ltp": 101, "updated_at": "2026-08-19 15:00:00"},
        "BLOCKED": {"ltp": 102, "updated_at": "2026-08-20 10:44:00"},
    })

    def refresh(_symbols):
        live_data.live_pool_bar["REFRESHED"] = {"ltp": 103, "updated_at": "2026-08-20 10:45:00"}

    fetch = Mock(side_effect=refresh)
    monkeypatch.setattr(live_data, "fetch_live_quotes_for_symbols", fetch)
    monkeypatch.setattr(live_data, "is_tradable_at_rebalance", lambda symbol: symbol != "BLOCKED")
    monkeypatch.setattr(live_data, "_fetch_today_5m_bars", Mock(return_value={}))

    live_data.run_morning_mc_entry_evaluation()

    fetch.assert_called_once_with({"STALE", "REFRESHED"})
    engine.execute_morning_mc_entries.assert_called_once()
    assert engine.execute_morning_mc_entries.call_args.kwargs["current_prices"] == {
        "FRESH": 100, "REFRESHED": 103,
    }
    assert engine.account_1.mgr.state["last_live_data_ts"] == "2026-08-20 10:45:00"
