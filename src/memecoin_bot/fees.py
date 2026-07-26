"""Fee math.

Solana charges a fixed base fee per signature plus an optional priority fee
(price per compute unit x compute unit limit).  The bot pays the smallest
priority fee that is still competitive with recent blocks, capped by config, and
refuses trades whose expected move cannot cover the round-trip cost.
"""

from __future__ import annotations

from dataclasses import dataclass

BASE_FEE_LAMPORTS_PER_SIGNATURE = 5_000
MICRO_LAMPORTS_PER_LAMPORT = 1_000_000
DEFAULT_COMPUTE_UNIT_LIMIT = 200_000
BPS_DENOMINATOR = 10_000


def percentile(values: list[int] | list[float], p: float) -> float:
    """Linear-interpolated percentile of ``values``.

    ``p`` is expressed in ``[0, 100]``.  An empty input yields ``0.0`` so callers
    can fall back to "no priority fee" when the RPC returns no samples.
    """
    if not 0 <= p <= 100:
        raise ValueError("p must be in [0, 100]")
    if not values:
        return 0.0
    ordered = sorted(float(value) for value in values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * (p / 100)
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def priority_fee_lamports(
    micro_lamports_per_cu: int, compute_unit_limit: int = DEFAULT_COMPUTE_UNIT_LIMIT
) -> int:
    """Lamports paid for a priority fee, rounded up like the runtime does."""
    if micro_lamports_per_cu < 0 or compute_unit_limit < 0:
        raise ValueError("priority fee inputs must not be negative")
    total_micro_lamports = micro_lamports_per_cu * compute_unit_limit
    return -(-total_micro_lamports // MICRO_LAMPORTS_PER_LAMPORT)


def choose_priority_fee(
    recent_fees_micro_lamports: list[int],
    *,
    percentile_target: int = 50,
    max_priority_fee_lamports: int = 20_000,
    compute_unit_limit: int = DEFAULT_COMPUTE_UNIT_LIMIT,
) -> int:
    """Pick a price per compute unit in micro-lamports.

    The percentile of recent fees keeps us competitive, and the config cap keeps
    a fee spike from silently draining the wallet.
    """
    if compute_unit_limit <= 0:
        raise ValueError("compute_unit_limit must be positive")
    if max_priority_fee_lamports < 0:
        raise ValueError("max_priority_fee_lamports must not be negative")
    target = int(percentile(recent_fees_micro_lamports, percentile_target))
    ceiling = (max_priority_fee_lamports * MICRO_LAMPORTS_PER_LAMPORT) // compute_unit_limit
    return max(0, min(target, ceiling))


@dataclass(frozen=True)
class SwapCost:
    """Breakdown of what a single swap costs, in lamports."""

    base_fee_lamports: int
    priority_fee_lamports: int
    account_rent_lamports: int = 0

    @property
    def total_lamports(self) -> int:
        return self.base_fee_lamports + self.priority_fee_lamports + self.account_rent_lamports


def estimate_swap_cost(
    micro_lamports_per_cu: int,
    *,
    signatures: int = 1,
    compute_unit_limit: int = DEFAULT_COMPUTE_UNIT_LIMIT,
    account_rent_lamports: int = 0,
) -> SwapCost:
    """Estimate the network cost of one swap transaction."""
    if signatures < 1:
        raise ValueError("a transaction needs at least one signature")
    return SwapCost(
        base_fee_lamports=BASE_FEE_LAMPORTS_PER_SIGNATURE * signatures,
        priority_fee_lamports=priority_fee_lamports(micro_lamports_per_cu, compute_unit_limit),
        account_rent_lamports=account_rent_lamports,
    )


def round_trip_cost_lamports(entry: SwapCost, exit_: SwapCost) -> int:
    """Total lamports burnt entering and leaving a position."""
    return entry.total_lamports + exit_.total_lamports


def breakeven_move_bps(
    trade_size_lamports: int,
    round_trip_cost: int,
    *,
    dex_fee_bps: int = 0,
    price_impact_bps: int = 0,
) -> float:
    """Price move (in bps) required for a round trip to break even."""
    if trade_size_lamports <= 0:
        raise ValueError("trade_size_lamports must be positive")
    if round_trip_cost < 0:
        raise ValueError("round_trip_cost must not be negative")
    network_bps = round_trip_cost / trade_size_lamports * BPS_DENOMINATOR
    # Both legs pay the DEX fee and suffer price impact.
    return network_bps + 2 * (dex_fee_bps + price_impact_bps)


def is_trade_worth_it(
    expected_move_bps: float,
    trade_size_lamports: int,
    round_trip_cost: int,
    *,
    dex_fee_bps: int = 0,
    price_impact_bps: int = 0,
) -> bool:
    """Whether the expected move covers fees with something left over."""
    required = breakeven_move_bps(
        trade_size_lamports,
        round_trip_cost,
        dex_fee_bps=dex_fee_bps,
        price_impact_bps=price_impact_bps,
    )
    return expected_move_bps > required
