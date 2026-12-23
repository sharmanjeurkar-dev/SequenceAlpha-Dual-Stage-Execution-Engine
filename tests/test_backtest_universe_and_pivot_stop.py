from types import SimpleNamespace

import backtrader as bt
import pandas as pd
import pytest

from utility.backtest.data_feed import TFTData
from utility.backtest.strategy import TFTRollingCohortsStrategy


def run_one_bar_backtest(csv_path, enabled=True):
    cerebro = bt.Cerebro(stdstats=False)
    for name, score in [("NSE:ACME-HOLDINGS-BE", 0.05), ("NSE:SMALL-EQ", 0.10)]:
        frame = pd.DataFrame({
            "Open": [100], "High": [101], "Low": [99], "Close": [100], "Volume": [100_000],
            "p50_returns_predicted": [score], "p10": [-0.02], "p90": [0.08],
        }, index=pd.to_datetime(["2026-08-20"]))
        cerebro.adddata(TFTData(dataname=frame), name=name)
    cerebro.addstrategy(
        TFTRollingCohortsStrategy, total_positions=1, daily_cohort_size=1,
        enable_largemidcap_only=enabled, largemidcap_csv_path=str(csv_path),
        enable_hygiene_gate=False,
    )
    strategy, = cerebro.run()
    return strategy


def test_universe_filter_keeps_hyphenated_ticker_and_excludes_higher_ranked_smallcap(tmp_path):
    universe = tmp_path / "universe.csv"
    universe.write_text('Symbol,Company\n" ACME-HOLDINGS ",Acme\n')

    restricted = run_one_bar_backtest(universe)
    unrestricted = run_one_bar_backtest(tmp_path / "missing.csv", enabled=False)

    assert restricted.slots[0]["stock"]._name == "NSE:ACME-HOLDINGS-BE"
    assert unrestricted.slots[0]["stock"]._name == "NSE:SMALL-EQ"


@pytest.mark.parametrize(
    ("contents", "exception", "message"),
    [
        (None, FileNotFoundError, "universe CSV not found"),
        ("Ticker\nACME\n", ValueError, "missing required 'Symbol'"),
        ("Symbol,Company\n ,Acme\n", ValueError, "loaded 0 symbols"),
    ],
)
def test_enabled_universe_filter_fails_closed(tmp_path, contents, exception, message):
    universe = tmp_path / "universe.csv"
    if contents is not None:
        universe.write_text(contents)
    with pytest.raises(exception, match=message):
        run_one_bar_backtest(universe)


@pytest.mark.parametrize(
    ("current_low", "prior_lows", "entry", "expected"),
    [
        (20, [100, 98, 101, 96, 100], 100, 0.0249),
        (150, [100, 98, 101, 96, 100], 100, 0.0249),
        (100, [100, 99.4, 100, 101], 100, 0.015),
        (100, [100, 91, 100, 101], 100, 0.040),
        (100, [100, 99.4], 100, 0.040),
        (100, [100, 99.4, 100, 101], 0, 0.040),
        (100, [100, 101, 102, 103], 100, 0.040),
    ],
)
def test_pivot_stop_uses_only_prior_bars_and_respects_floor_and_cap(
    current_low, prior_lows, entry, expected
):
    # Backtrader indexes the current bar at zero and previous bars at negative offsets.
    feed = SimpleNamespace(low=[current_low, *reversed(prior_lows)])
    params = SimpleNamespace(
        kill_switch_threshold=0.04, pivot_support_lookback=20,
        pivot_support_floor=0.015, pivot_support_buffer=0.005,
    )

    distance = TFTRollingCohortsStrategy._compute_pivot_support_stop_dist(
        SimpleNamespace(p=params), feed, entry,
    )

    assert distance == pytest.approx(expected)
