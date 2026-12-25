import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest

@pytest.fixture(scope="module")
def dashboard_modules():
    # The historical scraper creates its broker on import. Keep these tests offline.
    with patch("Data.broker_data.Fyersbrocker.FyersBrocker", autospec=True):
        from utility.paper_trade import dashboard_server, telemetry_service

    return dashboard_server, telemetry_service


SYMBOL = "NSE:EXAMPLE-EQ"


def test_search_prioritizes_prefix_matches_and_ranks_default_results(monkeypatch, dashboard_modules):
    _, telemetry = dashboard_modules
    items = [
        dict(symbol="NSE:XALPHA-EQ", ticker="XALPHA", rank_5y=None, turnover_20d=100),
        dict(symbol="NSE:ALPHA-EQ", ticker="ALPHA", rank_5y=2, turnover_20d=20),
        dict(symbol="NSE:BETA-EQ", ticker="BETA", rank_5y=1, turnover_20d=10),
        dict(symbol="NSE:GAMMA-EQ", ticker="GAMMA", rank_5y=None, turnover_20d=200),
    ]
    monkeypatch.setattr(telemetry, "get_universe_index", lambda: {"items": items})

    assert telemetry.search_universe(" alpha ") == [items[1], items[0]]
    assert telemetry.search_universe("alpha", limit=1) == [items[1]]
    assert telemetry.search_universe("missing") == []
    assert telemetry.search_universe() == [items[2], items[1], items[3], items[0]]


@pytest.mark.parametrize(
    ("account", "score", "skew", "close", "turnover", "state_key", "status"),
    [
        (1, 0, 2, 20, 1e7, None, "REJECTED_CONVICTION"),
        (1, 0.01, 1.24, 20, 1e7, None, "REJECTED_SKEW"),
        (1, 0.01, 1.25, 19.99, 1e7, None, "REJECTED_HYGIENE"),
        (1, 0.01, 1.25, 20, 9_999_999, None, "REJECTED_HYGIENE"),
        (1, 0.01, 1.25, 20, 1e7, "quarantine", "QUARANTINED"),
        (1, 0, 0, 10, 0, "slots", "HELD_IN_PORTFOLIO"),
        (1, 0.01, 1.25, 20, 1e7, None, "QUALIFIED_READY"),
        (2, 0.0349, 0, 20, 1e7, None, "REJECTED_CONVICTION"),
        (2, 0.035, 0, 20, 1e7, None, "QUALIFIED_READY"),
    ],
)
def test_candidate_funnel_gates_and_deduplicates_series_aliases(
    monkeypatch, dashboard_modules, account, score, skew, close, turnover, state_key, status
):
    _, telemetry = dashboard_modules
    alias = "NSE:EXAMPLE-BE"
    inference = {
        "symbol": SYMBOL, "rank": 1, "as_of_date": "2026-08-20",
        "p10": -0.02, "p50": score, "p90": 0.06, "upside_skew": skew,
    }
    monkeypatch.setattr(telemetry, "get_inference_lookup", lambda acc_id: {
        SYMBOL: inference, alias: inference,
    })
    monkeypatch.setattr(telemetry, "get_universe_index", lambda: {"items": [
        {"symbol": alias, "close": close, "turnover_20d": turnover, "has_intraday": True},
    ]})
    state = {"slots": [{"symbol": SYMBOL}]} if state_key == "slots" else (
        {"quarantine": {SYMBOL: 3}} if state_key == "quarantine" else {}
    )

    row, = telemetry.build_candidates_funnel(account, state)

    assert row["symbol"] == SYMBOL
    assert row["status"] == status
    assert row["close"] == close
    assert row["mc_available"] is True


def test_daily_analysis_route_skips_live_sources_and_keeps_cache_separate(tmp_path, monkeypatch, dashboard_modules):
    dashboard, telemetry = dashboard_modules
    account_path = tmp_path / "account2.json"
    account_path.write_text(json.dumps({"slots": [{"symbol": SYMBOL, "ltp": 123}]}))
    monkeypatch.setattr(dashboard, "STATE_ACC2_PATH", str(account_path))
    monkeypatch.setattr(dashboard, "build_1h_chart_series", Mock(side_effect=AssertionError("live chart read")))
    monkeypatch.setattr(dashboard, "load_recent_orders", Mock(side_effect=AssertionError("orders read")))
    monkeypatch.setattr(dashboard, "load_recent_trades", Mock(side_effect=AssertionError("trades read")))
    monkeypatch.setattr(telemetry, "_analysis_cache", {})
    daily = Mock(return_value={"found": True, "symbol": SYMBOL, "latest_close": 100})
    intraday = Mock(return_value={"mc_entry": {"available": False}})
    monkeypatch.setattr(telemetry, "_compute_daily_features_and_gates", daily)
    monkeypatch.setattr(telemetry, "_compute_intraday_and_mc", intraday)
    monkeypatch.setattr(telemetry, "_is_nse_market_live", lambda quote: False)

    response = asyncio.run(dashboard.handle_symbol_analysis(SimpleNamespace(
        query={"mode": " DAILY_ONLY ", "account": "2"},
    )))

    payload = json.loads(response.text)
    assert response.status == 200
    assert payload["data_basis"] == "DAILY_ONLY"
    assert payload["latest_close"] == 100
    assert {"ltp", "mc_entry", "intraday_bars"}.isdisjoint(payload)
    assert daily.call_args.kwargs["acc_id"] == 2
    intraday.assert_not_called()

    live = telemetry.build_symbol_analysis(
        SYMBOL, acc_id=2, state_dict={"slots": [{"symbol": SYMBOL, "ltp": 123}]},
    )
    assert (live["data_basis"], live["ltp"]) == ("LIVE_AND_DAILY", 123)
    intraday.assert_called_once()


def test_universe_toggle_preflight_and_persisted_setting(tmp_path, monkeypatch, dashboard_modules):
    dashboard, _ = dashboard_modules
    settings = tmp_path / "cache" / "universe_settings.json"
    monkeypatch.setattr(dashboard, "UNIVERSE_SETTINGS_PATH", str(settings))

    assert dashboard._read_include_smallcaps() is False
    preflight = asyncio.run(dashboard.handle_universe_toggle(SimpleNamespace(method="OPTIONS")))
    assert preflight.status == 204
    assert "POST" in preflight.headers["Access-Control-Allow-Methods"]
    assert not settings.exists()

    for include in (True, False):
        request = SimpleNamespace(method="POST", json=AsyncMock(return_value={"include_smallcaps": include}))
        response = asyncio.run(dashboard.handle_universe_toggle(request))
        assert response.status == 200
        assert json.loads(response.text) == {"ok": True, "include_smallcaps": include}
        assert dashboard._read_include_smallcaps() is include

    settings.write_text("incomplete json")
    assert dashboard._read_include_smallcaps() is False


def test_action_logs_use_recorded_exit_times_and_ignore_undated_stream_lines(tmp_path, monkeypatch, dashboard_modules):
    _, telemetry = dashboard_modules
    monkeypatch.setattr(telemetry, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(telemetry, "HISTORICAL_INTRADAY_DATA_PATH", str(tmp_path / "intraday"))
    monkeypatch.setattr(telemetry, "get_universe_index", lambda: {"items": []})
    monkeypatch.setattr(telemetry, "evaluate_live_macro_regime", lambda **kwargs: {})
    (tmp_path / "paper_orders_log_account_1_5y.csv").write_text(
        "timestamp,action,symbol\n"
        f"2026-08-20T14:50:00,STOP_LOSS,{SYMBOL}\n"
        f"2026-08-20T14:55:00,BUY_MC_ENTRY,{SYMBOL}\n"
    )
    (tmp_path / "live_data.log").write_text(
        "untimed stream line\n[15:31:00] audit signal date=2026-08-20\n"
    )
    same_order = {"order_id": 42, "timestamp": "2026-08-20T09:20:00", "symbol": SYMBOL}
    bundle = {
        "orders": [same_order, same_order],
        "trades": [{"symbol": SYMBOL, "exit_date": "2026-08-20"}],
        "quarantine": {SYMBOL: 3},
    }

    payload = telemetry.build_action_logs_and_diagnostics(bundle, {}, ws_clients_count=2)

    assert payload["diagnostics"]["ws_active_clients"] == 2
    assert payload["diagnostics"]["fyers_token"]["present"] is False
    events = payload["events"]
    assert [event["category"] for event in events] == ["STREAM", "EXIT", "GATE", "FILL", "FILL"]
    assert [event["timestamp"] for event in events[:3]] == [
        "2026-08-20T15:31:00", "2026-08-20T14:50:00", "2026-08-20T14:50:00",
    ]
    assert len({event["id"] for event in events}) == len(events)


@pytest.mark.parametrize("missing_cvar", [False, True])
def test_pending_mc_uses_execution_telemetry_even_without_intraday_history(
    monkeypatch, dashboard_modules, missing_cvar
):
    _, telemetry = dashboard_modules
    monkeypatch.setattr(telemetry, "_resolve_intraday_symbol_stem", lambda symbol: None)
    simulate = Mock(return_value=(120, 119, 122))
    monkeypatch.setattr(telemetry, "simulate_wait_price", simulate)
    pending = {
        "symbol": SYMBOL, "last_ltp": 100, "day_open": 99, "last_m_rem": 6,
        "last_p_wait": 101, "last_f_mean": 102, "last_cvar": None if missing_cvar else 103,
        "last_signal": "WAIT (streak 1/2)", "streak": 1, "has_intraday_data": False,
        "last_eval_time": "2026-08-20 10:15:00", "last_p_wait_ts": "2026-08-20 10:10:00",
    }

    payload = telemetry._compute_intraday_and_mc(SYMBOL, None, None, 0.02, 98, pending)

    assert payload["intraday"]["available"] is False
    assert payload["mc_exit"]["available"] is False
    entry = payload["mc_entry"]
    assert entry["available"] is entry["is_live_queue"] is True
    assert entry["has_intraday_data"] is False
    assert (entry["start_price"], entry["p_wait"], entry["f_mean"]) == (100, 101, 102)
    assert (entry["last_p_wait_ts"], entry["signal"], entry["streak"]) == (
        pending["last_p_wait_ts"], pending["last_signal"], 1,
    )
    assert entry["step_labels"][0] == "10:15"
    assert entry["step_labels"][-1] == "10:45"
    if missing_cvar:
        assert entry["cvar"] == 122
        simulate.assert_called_once()
        assert simulate.call_args.kwargs["N"] == 10_000
    else:
        assert entry["cvar"] == 103
        simulate.assert_not_called()
