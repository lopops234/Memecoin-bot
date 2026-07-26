from __future__ import annotations

import pytest

from memecoin_bot.risk import (
    ExitReason,
    Portfolio,
    Position,
    RiskError,
    exit_reason,
    position_size_lamports,
)


def make_position(**kwargs: object) -> Position:
    defaults: dict[str, object] = {
        "mint": "MEME",
        "amount_tokens": 1_000,
        "cost_lamports": 1_000_000,
    }
    defaults.update(kwargs)
    return Position(**defaults)  # type: ignore[arg-type]


def test_entry_price_and_high_water_default() -> None:
    position = make_position()
    assert position.entry_price == 1_000.0
    assert position.high_water_price == 1_000.0


def test_value_and_pnl_with_and_without_fees() -> None:
    position = make_position(fees_lamports=10_000)
    assert position.value_lamports(1_500) == 1_500_000
    assert position.pnl_pct(1_500, include_fees=False) == pytest.approx(0.5)
    assert position.pnl_pct(1_500) == pytest.approx(1_500_000 / 1_010_000 - 1)


def test_mark_only_advances_upward() -> None:
    position = make_position()
    higher = position.mark(1_200)
    assert higher.high_water_price == 1_200
    assert higher.mark(1_100) is higher


@pytest.mark.parametrize(
    "kwargs",
    [
        {"amount_tokens": 0},
        {"amount_tokens": -5},
        {"cost_lamports": 0},
        {"fees_lamports": -1},
    ],
)
def test_position_validates_inputs(kwargs: dict[str, object]) -> None:
    with pytest.raises(RiskError):
        make_position(**kwargs)


def test_exit_reason_take_profit() -> None:
    position = make_position()
    assert (
        exit_reason(position, 1_500, take_profit_pct=0.5, stop_loss_pct=0.2)
        is ExitReason.TAKE_PROFIT
    )


def test_exit_reason_stop_loss() -> None:
    position = make_position()
    assert (
        exit_reason(position, 800, take_profit_pct=0.5, stop_loss_pct=0.2) is ExitReason.STOP_LOSS
    )


def test_exit_reason_holds_inside_the_band() -> None:
    position = make_position()
    assert exit_reason(position, 1_100, take_profit_pct=0.5, stop_loss_pct=0.2) is None


def test_stop_loss_wins_over_take_profit_when_both_trigger() -> None:
    position = make_position(fees_lamports=1_000_000)  # fees make any price a loss
    assert (
        exit_reason(position, 1_400, take_profit_pct=0.01, stop_loss_pct=0.2)
        is ExitReason.STOP_LOSS
    )


def test_trailing_stop_triggers_on_drawdown_from_high() -> None:
    position = make_position().mark(2_000)
    reason = exit_reason(
        position, 1_600, take_profit_pct=5.0, stop_loss_pct=0.9, trailing_stop_pct=0.2
    )
    assert reason is ExitReason.TRAILING_STOP


def test_trailing_stop_ignores_small_pullbacks() -> None:
    position = make_position().mark(2_000)
    assert (
        exit_reason(position, 1_900, take_profit_pct=5.0, stop_loss_pct=0.9, trailing_stop_pct=0.2)
        is None
    )


def test_exit_reason_rejects_negative_price() -> None:
    with pytest.raises(RiskError):
        exit_reason(make_position(), -1, take_profit_pct=0.5, stop_loss_pct=0.2)


def test_position_size_uses_the_smallest_constraint() -> None:
    size = position_size_lamports(
        balance_lamports=1_000_000_000,
        trade_size_lamports=50_000_000,
        max_position_lamports=200_000_000,
    )
    assert size == 50_000_000


def test_position_size_respects_open_exposure() -> None:
    size = position_size_lamports(
        balance_lamports=1_000_000_000,
        trade_size_lamports=50_000_000,
        max_position_lamports=60_000_000,
        open_exposure_lamports=40_000_000,
    )
    assert size == 20_000_000


def test_position_size_keeps_a_fee_reserve() -> None:
    size = position_size_lamports(
        balance_lamports=30_000,
        trade_size_lamports=50_000_000,
        max_position_lamports=200_000_000,
        reserve_lamports=10_000,
    )
    assert size == 20_000


def test_position_size_is_zero_when_nothing_is_spendable() -> None:
    assert (
        position_size_lamports(
            balance_lamports=5_000,
            trade_size_lamports=50_000_000,
            max_position_lamports=200_000_000,
        )
        == 0
    )
    assert (
        position_size_lamports(
            balance_lamports=10_000_000_000,
            trade_size_lamports=50_000_000,
            max_position_lamports=10_000_000,
            open_exposure_lamports=10_000_000,
        )
        == 0
    )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"trade_size_lamports": 0},
        {"max_position_lamports": -1},
        {"reserve_lamports": -1},
    ],
)
def test_position_size_validates_inputs(kwargs: dict[str, int]) -> None:
    base = {
        "balance_lamports": 1_000,
        "trade_size_lamports": 100,
        "max_position_lamports": 100,
    }
    with pytest.raises(RiskError):
        position_size_lamports(**{**base, **kwargs})


def test_portfolio_open_close_and_exposure() -> None:
    portfolio = Portfolio()
    assert len(portfolio) == 0
    portfolio.open(make_position(mint="A"))
    portfolio.open(make_position(mint="B", cost_lamports=2_000_000))
    assert len(portfolio) == 2
    assert "A" in portfolio
    assert portfolio.exposure_lamports() == 3_000_000
    assert portfolio.get("A") is not None
    closed = portfolio.close("A")
    assert closed.mint == "A"
    assert "A" not in portfolio
    assert portfolio.get("A") is None


def test_portfolio_rejects_duplicate_and_unknown_mints() -> None:
    portfolio = Portfolio({"A": make_position(mint="A")})
    with pytest.raises(RiskError, match="already open"):
        portfolio.open(make_position(mint="A"))
    with pytest.raises(RiskError, match="no open position"):
        portfolio.close("Z")
    with pytest.raises(RiskError, match="no open position"):
        portfolio.mark("Z", 1.0)


def test_portfolio_positions_snapshot_is_a_copy() -> None:
    portfolio = Portfolio()
    portfolio.open(make_position(mint="A"))
    snapshot = portfolio.positions
    snapshot.clear()
    assert "A" in portfolio


def test_portfolio_mark_persists_the_high_water_mark() -> None:
    portfolio = Portfolio()
    portfolio.open(make_position(mint="A"))
    portfolio.mark("A", 5_000)
    stored = portfolio.get("A")
    assert stored is not None
    assert stored.high_water_price == 5_000
