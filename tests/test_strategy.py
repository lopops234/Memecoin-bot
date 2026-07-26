from __future__ import annotations

import pytest

from memecoin_bot.strategy import MomentumParams, MomentumStrategy, PriceHistory, Signal


def test_price_history_keeps_only_the_lookback_window() -> None:
    history = PriceHistory(3)
    for price in (1.0, 2.0, 3.0, 4.0):
        history.add("MEME", price)
    assert history.window("MEME") == [2.0, 3.0, 4.0]
    assert history.samples("MEME") == 3
    assert history.latest("MEME") == 4.0


def test_price_history_is_per_mint() -> None:
    history = PriceHistory(2)
    history.add("A", 1.0)
    history.add("B", 5.0)
    assert history.window("A") == [1.0]
    assert history.latest("B") == 5.0
    assert history.window("C") == []
    assert history.latest("C") is None


def test_change_bps_needs_two_samples() -> None:
    history = PriceHistory(4)
    assert history.change_bps("MEME") is None
    history.add("MEME", 1.0)
    assert history.change_bps("MEME") is None
    history.add("MEME", 1.05)
    assert history.change_bps("MEME") == pytest.approx(500.0)


def test_change_bps_is_negative_on_a_drop() -> None:
    history = PriceHistory(2)
    history.add("MEME", 2.0)
    history.add("MEME", 1.0)
    assert history.change_bps("MEME") == pytest.approx(-5_000.0)


def test_price_history_rejects_bad_inputs() -> None:
    with pytest.raises(ValueError):
        PriceHistory(1)
    with pytest.raises(ValueError):
        PriceHistory(3).add("MEME", 0)


def test_price_history_reset_forgets_a_mint() -> None:
    history = PriceHistory(2)
    history.add("MEME", 1.0)
    history.reset("MEME")
    history.reset("MEME")  # idempotent
    assert history.samples("MEME") == 0


@pytest.mark.parametrize(
    "kwargs",
    [
        {"lookback": 1},
        {"min_samples": 1},
        {"min_samples": 10},
        {"buy_threshold_bps": 0},
        {"max_price_impact_bps": -1},
    ],
)
def test_momentum_params_validation(kwargs: dict[str, int]) -> None:
    with pytest.raises(ValueError):
        MomentumParams(**kwargs)


def feed(strategy: MomentumStrategy, prices: list[float], mint: str = "MEME") -> None:
    for price in prices:
        strategy.observe(mint, price)


def test_buy_on_strong_momentum() -> None:
    strategy = MomentumStrategy(MomentumParams(buy_threshold_bps=300, min_samples=3))
    feed(strategy, [1.0, 1.02, 1.10])
    assert strategy.evaluate("MEME") is Signal.BUY


def test_hold_when_momentum_is_below_threshold() -> None:
    strategy = MomentumStrategy(MomentumParams(buy_threshold_bps=300, min_samples=3))
    feed(strategy, [1.0, 1.01, 1.02])
    assert strategy.evaluate("MEME") is Signal.HOLD


def test_hold_when_price_falls() -> None:
    strategy = MomentumStrategy()
    feed(strategy, [1.0, 0.9, 0.8])
    assert strategy.evaluate("MEME") is Signal.HOLD


def test_hold_until_enough_samples() -> None:
    strategy = MomentumStrategy(MomentumParams(min_samples=3))
    feed(strategy, [1.0, 2.0])
    assert strategy.evaluate("MEME") is Signal.HOLD


def test_hold_when_price_impact_is_too_high() -> None:
    strategy = MomentumStrategy(MomentumParams(max_price_impact_bps=100, min_samples=2))
    feed(strategy, [1.0, 2.0])
    assert strategy.evaluate("MEME", price_impact_bps=101) is Signal.HOLD
    assert strategy.evaluate("MEME", price_impact_bps=100) is Signal.BUY


def test_hold_when_a_position_is_already_open() -> None:
    strategy = MomentumStrategy(MomentumParams(min_samples=2))
    feed(strategy, [1.0, 2.0])
    assert strategy.evaluate("MEME", has_position=True) is Signal.HOLD


def test_unknown_mint_holds() -> None:
    assert MomentumStrategy().evaluate("NEVER_SEEN") is Signal.HOLD


def test_momentum_is_measured_across_the_window_only() -> None:
    strategy = MomentumStrategy(MomentumParams(lookback=3, min_samples=3, buy_threshold_bps=300))
    # The 10x from the first tick scrolls out of the window, leaving a flat tape.
    feed(strategy, [1.0, 10.0, 10.0, 10.0])
    assert strategy.evaluate("MEME") is Signal.HOLD
