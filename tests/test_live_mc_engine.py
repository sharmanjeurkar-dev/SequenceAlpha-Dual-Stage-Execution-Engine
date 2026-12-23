from datetime import datetime
from unittest.mock import Mock

import pandas as pd
import pytest

from utility.paper_trade import live_mc_engine as mc


SYMBOL = "NSE:EXAMPLE-EQ"


@pytest.fixture
def entry_inputs(monkeypatch):
    features = {
        "day_open": 100.0,
        "vwap": 100.0,
        "vol_surge_ratio": 1.0,
        "mu_5m": 0.001,
        "sigma_5m": 0.002,
        "has_intraday_data": True,
    }
    monkeypatch.setattr(mc, "_compute_live_entry_inputs", lambda **kwargs: features)
    return features


def test_entry_streak_resets_when_price_crosses_wait_threshold(monkeypatch, entry_inputs):
    simulate = Mock(return_value=(101, 100, 103))
    monkeypatch.setattr(mc, "simulate_wait_price", simulate)
    pending = {"symbol": SYMBOL}
    fill = Mock(return_value={"symbol": SYMBOL})

    for minute, price, streak in [(25, 100, 1), (30, 101, 0), (35, 100, 1), (40, 100, 2)]:
        orders = mc.evaluate_pending_entries_step(
            [pending], {SYMBOL: price}, datetime(2026, 8, 20, 10, minute),
            on_trigger_fill=fill,
        )
        assert pending["streak"] == streak
        assert pending["last_p_wait"] == 100
        if streak < 2:
            assert orders == []
            assert pending["last_signal"].startswith("WAIT")
            fill.assert_not_called()
        else:
            assert orders == [{"symbol": SYMBOL}]
            assert "streak confirmation" in fill.call_args.args[2]

    fill.assert_called_once()
    assert simulate.call_args.kwargs["m"] == 1
    assert pending["last_p_wait_ts"] == "2026-08-20 10:40:00"


@pytest.mark.parametrize(
    ("vwap", "rvol", "wait_price", "should_fill"),
    [(99, 1.5, 100, True), (100, 1.5, 100, False), (99, 1.49, 100, False), (99, 2, 99, False)],
)
def test_entry_momentum_requires_all_three_conditions(
    monkeypatch, entry_inputs, vwap, rvol, wait_price, should_fill
):
    entry_inputs.update(vwap=vwap, vol_surge_ratio=rvol)
    monkeypatch.setattr(mc, "simulate_wait_price", Mock(return_value=(101, wait_price, 103)))
    fill = Mock(return_value={"symbol": SYMBOL})

    orders = mc.evaluate_pending_entries_step(
        [{"symbol": SYMBOL}], {SYMBOL: 100}, datetime(2026, 8, 20, 10, 35),
        on_trigger_fill=fill,
    )

    assert bool(orders) is should_fill
    if should_fill:
        fill.assert_called_once()
        assert "momentum + RVOL" in fill.call_args.args[2]
    else:
        fill.assert_not_called()


def test_deadline_fills_all_priced_candidates_even_when_callback_removes_them(
    monkeypatch, entry_inputs
):
    simulate = Mock()
    monkeypatch.setattr(mc, "simulate_wait_price", simulate)
    pending = [{"symbol": name} for name in ("FIRST", "SECOND", "NO_QUOTE", "ZERO")]

    def fill(entry, price, reason, shortfall):
        pending.remove(entry)
        assert "deadline" in reason
        assert shortfall == pytest.approx(5.0)
        return {"symbol": entry["symbol"], "price": price}

    orders = mc.evaluate_pending_entries_step(
        pending, {"FIRST": 100, "SECOND": 100, "ZERO": 0},
        datetime(2026, 8, 20, 10, 45), on_trigger_fill=fill,
    )

    assert orders == [{"symbol": "FIRST", "price": 100}, {"symbol": "SECOND", "price": 100}]
    assert pending == [{"symbol": "NO_QUOTE"}, {"symbol": "ZERO"}]
    simulate.assert_not_called()


def test_stale_intraday_bars_do_not_supply_live_confirmation(monkeypatch):
    index = pd.date_range("2026-08-19 09:15", periods=2, freq="5min")
    stale = pd.DataFrame({"Open": [94, 95], "vwap": [94, 95], "vol_surge_ratio": [2, 2]}, index=index)
    live = pd.DataFrame({"Open": [100]}, index=[pd.Timestamp("2026-08-20 09:15")])
    monkeypatch.setattr(mc, "_resolve_intraday_stem", lambda symbol: "example")
    monkeypatch.setattr(mc, "load_intraday_parquet", lambda stem: stale)
    monkeypatch.setattr(mc, "build_live_intraday_features", Mock(return_value=stale))

    result = mc._compute_live_entry_inputs(SYMBOL, 100, 0.05, 0, live)

    assert result["has_intraday_data"] is False
    assert result["vwap"] == result["day_open"] == 100
    assert result["vol_surge_ratio"] == 1
    assert result["sigma_5m"] == pytest.approx(0.0005)


@pytest.mark.parametrize(
    ("changes", "price", "quantiles", "wait_price", "should_simulate", "should_exit"),
    [
        ({}, 101, True, 101, True, True),
        ({}, 101, True, 102, True, False),
        ({"holding_bar": 0}, 101, True, 101, False, False),
        ({"holding_bar": 5}, 101, True, 101, False, False),
        ({"current_shares": 0}, 101, True, 101, False, False),
        ({}, 100.49, True, 100, False, False),
        ({"entry_price": 128}, 128.64, True, 100, False, False),
        ({}, 101, False, 100, False, False),
    ],
)
def test_exit_requires_eligible_holding_profit_and_threshold(
    monkeypatch, changes, price, quantiles, wait_price, should_simulate, should_exit
):
    simulate = Mock(return_value=(102, wait_price, 99))
    monkeypatch.setattr(mc, "simulate_exit_price", simulate)
    slot = {
        "slot_id": 2, "symbol": SYMBOL, "entry_price": 100, "current_shares": 4,
        "holding_bar": 1, "expiry_bar": 5, **changes,
    }

    orders = mc.evaluate_mc_exits_for_slots(
        [slot], {SYMBOL: price}, {SYMBOL: {"p50": 0.05}} if quantiles else {},
    )

    assert bool(orders) is should_exit
    if should_simulate:
        simulate.assert_called_once()
        assert simulate.call_args.kwargs["m"] == 4
    else:
        simulate.assert_not_called()
    if should_exit:
        assert (orders[0]["slot_id"], orders[0]["price"], orders[0]["p_wait"]) == (2, 101, 101)
