"""Position sizing and exit rules.

Prices in this module are always "lamports per token unit", so profit and loss is
denominated in SOL and never depends on a USD feed.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum


class ExitReason(str, Enum):
    TAKE_PROFIT = "take_profit"
    STOP_LOSS = "stop_loss"
    TRAILING_STOP = "trailing_stop"


class RiskError(ValueError):
    """Raised on impossible position bookkeeping."""


@dataclass(frozen=True)
class Position:
    """An open long in a single memecoin."""

    mint: str
    amount_tokens: int
    cost_lamports: int
    fees_lamports: int = 0
    high_water_price: float = field(default=0.0)

    def __post_init__(self) -> None:
        if self.amount_tokens <= 0:
            raise RiskError("amount_tokens must be positive")
        if self.cost_lamports <= 0:
            raise RiskError("cost_lamports must be positive")
        if self.fees_lamports < 0:
            raise RiskError("fees_lamports must not be negative")
        if self.high_water_price == 0.0:
            object.__setattr__(self, "high_water_price", self.entry_price)

    @property
    def entry_price(self) -> float:
        return self.cost_lamports / self.amount_tokens

    def value_lamports(self, price: float) -> float:
        return price * self.amount_tokens

    def pnl_pct(self, price: float, *, include_fees: bool = True) -> float:
        """Fractional profit or loss at ``price`` (``0.1`` == +10%)."""
        basis = self.cost_lamports + (self.fees_lamports if include_fees else 0)
        return (self.value_lamports(price) - basis) / basis

    def mark(self, price: float) -> Position:
        """Return a copy with the high-water mark advanced."""
        if price <= self.high_water_price:
            return self
        return replace(self, high_water_price=price)


def exit_reason(
    position: Position,
    price: float,
    *,
    take_profit_pct: float,
    stop_loss_pct: float,
    trailing_stop_pct: float | None = None,
) -> ExitReason | None:
    """Decide whether a position should be closed.

    Stops are evaluated before targets so a violent wick out is respected even if
    the same tick also clears the profit target.
    """
    if price < 0:
        raise RiskError("price must not be negative")
    pnl = position.pnl_pct(price)
    if pnl <= -abs(stop_loss_pct):
        return ExitReason.STOP_LOSS
    # Multiplicative form avoids the float error of comparing 1 - price / high.
    if trailing_stop_pct is not None and price <= position.high_water_price * (
        1 - abs(trailing_stop_pct)
    ):
        return ExitReason.TRAILING_STOP
    if pnl >= take_profit_pct:
        return ExitReason.TAKE_PROFIT
    return None


def position_size_lamports(
    *,
    balance_lamports: int,
    trade_size_lamports: int,
    max_position_lamports: int,
    open_exposure_lamports: int = 0,
    reserve_lamports: int = 10_000,
) -> int:
    """Lamports to spend on the next entry (``0`` means "skip the trade").

    ``reserve_lamports`` is kept back so the wallet can always pay fees for the
    exit transaction.
    """
    if trade_size_lamports <= 0:
        raise RiskError("trade_size_lamports must be positive")
    if min(balance_lamports, max_position_lamports, reserve_lamports) < 0:
        raise RiskError("lamport inputs must not be negative")
    remaining_allowance = max_position_lamports - open_exposure_lamports
    spendable = balance_lamports - reserve_lamports
    size = min(trade_size_lamports, remaining_allowance, spendable)
    return max(0, size)


class Portfolio:
    """In-memory book of open positions."""

    def __init__(self, positions: dict[str, Position] | None = None) -> None:
        self._positions: dict[str, Position] = dict(positions or {})

    @property
    def positions(self) -> dict[str, Position]:
        return dict(self._positions)

    def __len__(self) -> int:
        return len(self._positions)

    def __contains__(self, mint: object) -> bool:
        return mint in self._positions

    def get(self, mint: str) -> Position | None:
        return self._positions.get(mint)

    def exposure_lamports(self) -> int:
        return sum(position.cost_lamports for position in self._positions.values())

    def open(self, position: Position) -> None:
        if position.mint in self._positions:
            raise RiskError(f"position already open for {position.mint}")
        self._positions[position.mint] = position

    def close(self, mint: str) -> Position:
        try:
            return self._positions.pop(mint)
        except KeyError as exc:
            raise RiskError(f"no open position for {mint}") from exc

    def mark(self, mint: str, price: float) -> Position:
        position = self._positions.get(mint)
        if position is None:
            raise RiskError(f"no open position for {mint}")
        marked = position.mark(price)
        self._positions[mint] = marked
        return marked
