from __future__ import annotations

import pytest

from memecoin_bot.fees import (
    BASE_FEE_LAMPORTS_PER_SIGNATURE,
    DEFAULT_COMPUTE_UNIT_LIMIT,
    SwapCost,
    breakeven_move_bps,
    choose_priority_fee,
    estimate_swap_cost,
    is_trade_worth_it,
    percentile,
    priority_fee_lamports,
    round_trip_cost_lamports,
)


def test_percentile_of_empty_is_zero() -> None:
    assert percentile([], 50) == 0.0


def test_percentile_of_single_value() -> None:
    assert percentile([7], 99) == 7.0


@pytest.mark.parametrize(
    ("p", "expected"),
    [(0, 1.0), (50, 3.0), (100, 5.0), (25, 2.0), (75, 4.0)],
)
def test_percentile_positions(p: float, expected: float) -> None:
    assert percentile([5, 1, 3, 2, 4], p) == expected


def test_percentile_interpolates() -> None:
    assert percentile([0, 10], 35) == pytest.approx(3.5)


@pytest.mark.parametrize("p", [-1, 101])
def test_percentile_rejects_out_of_range(p: float) -> None:
    with pytest.raises(ValueError):
        percentile([1, 2], p)


def test_priority_fee_lamports_rounds_up() -> None:
    assert priority_fee_lamports(0) == 0
    assert priority_fee_lamports(1, compute_unit_limit=1) == 1  # sub-lamport rounds up
    assert priority_fee_lamports(1_000, compute_unit_limit=200_000) == 200


@pytest.mark.parametrize(("price", "limit"), [(-1, 100), (100, -1)])
def test_priority_fee_lamports_rejects_negatives(price: int, limit: int) -> None:
    with pytest.raises(ValueError):
        priority_fee_lamports(price, compute_unit_limit=limit)


def test_choose_priority_fee_uses_percentile() -> None:
    fee = choose_priority_fee(
        [100, 200, 300], percentile_target=50, max_priority_fee_lamports=1_000_000
    )
    assert fee == 200


def test_choose_priority_fee_respects_cap() -> None:
    fee = choose_priority_fee([10_000_000], percentile_target=100, max_priority_fee_lamports=20_000)
    assert fee == 20_000 * 1_000_000 // DEFAULT_COMPUTE_UNIT_LIMIT
    assert priority_fee_lamports(fee) <= 20_000


def test_choose_priority_fee_without_samples_is_free() -> None:
    assert choose_priority_fee([]) == 0


def test_choose_priority_fee_with_zero_cap_is_free() -> None:
    assert choose_priority_fee([500], max_priority_fee_lamports=0) == 0


def test_choose_priority_fee_validates_inputs() -> None:
    with pytest.raises(ValueError):
        choose_priority_fee([1], compute_unit_limit=0)
    with pytest.raises(ValueError):
        choose_priority_fee([1], max_priority_fee_lamports=-1)


def test_estimate_swap_cost_components() -> None:
    cost = estimate_swap_cost(1_000, signatures=2, account_rent_lamports=2_039_280)
    assert cost.base_fee_lamports == 2 * BASE_FEE_LAMPORTS_PER_SIGNATURE
    assert cost.priority_fee_lamports == 200
    assert cost.total_lamports == 10_000 + 200 + 2_039_280


def test_estimate_swap_cost_requires_a_signature() -> None:
    with pytest.raises(ValueError):
        estimate_swap_cost(0, signatures=0)


def test_round_trip_cost_adds_both_legs() -> None:
    entry = SwapCost(base_fee_lamports=5_000, priority_fee_lamports=100)
    exit_ = SwapCost(base_fee_lamports=5_000, priority_fee_lamports=300)
    assert round_trip_cost_lamports(entry, exit_) == 10_400


def test_breakeven_move_includes_dex_fee_and_impact_on_both_legs() -> None:
    # 10_000 lamports of network cost on a 0.1 SOL trade == 1 bps.
    assert breakeven_move_bps(100_000_000, 10_000) == pytest.approx(1.0)
    assert breakeven_move_bps(
        100_000_000, 10_000, dex_fee_bps=25, price_impact_bps=5
    ) == pytest.approx(61.0)


@pytest.mark.parametrize(("size", "cost"), [(0, 10), (-1, 10), (100, -1)])
def test_breakeven_move_validates_inputs(size: int, cost: int) -> None:
    with pytest.raises(ValueError):
        breakeven_move_bps(size, cost)


def test_is_trade_worth_it_rejects_marginal_trades() -> None:
    size = 50_000_000
    cost = round_trip_cost_lamports(estimate_swap_cost(1_000), estimate_swap_cost(1_000))
    assert is_trade_worth_it(500, size, cost, dex_fee_bps=25) is True
    assert is_trade_worth_it(1, size, cost, dex_fee_bps=25) is False


def test_is_trade_worth_it_is_strict_at_breakeven() -> None:
    required = breakeven_move_bps(50_000_000, 10_000)
    assert is_trade_worth_it(required, 50_000_000, 10_000) is False
    assert is_trade_worth_it(required + 0.1, 50_000_000, 10_000) is True
