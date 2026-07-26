"""Entry signals.

A deliberately simple momentum rule: buy a token whose price rose by more than a
threshold across a short rolling window, as long as the route is cheap enough
that fees do not eat the move.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from enum import Enum

BPS_DENOMINATOR = 10_000


class Signal(str, Enum):
    BUY = "buy"
    HOLD = "hold"


@dataclass(frozen=True)
class MomentumParams:
    """Tunables for :class:`MomentumStrategy`."""

    lookback: int = 6
    min_samples: int = 3
    buy_threshold_bps: int = 300
    max_price_impact_bps: int = 150

    def __post_init__(self) -> None:
        if self.lookback < 2:
            raise ValueError("lookback must be at least 2")
        if not 2 <= self.min_samples <= self.lookback:
            raise ValueError("min_samples must be in [2, lookback]")
        if self.buy_threshold_bps <= 0:
            raise ValueError("buy_threshold_bps must be positive")
        if self.max_price_impact_bps < 0:
            raise ValueError("max_price_impact_bps must not be negative")


class PriceHistory:
    """Rolling per-mint price window."""

    def __init__(self, lookback: int) -> None:
        if lookback < 2:
            raise ValueError("lookback must be at least 2")
        self._lookback = lookback
        self._prices: dict[str, deque[float]] = {}

    def add(self, mint: str, price: float) -> None:
        if price <= 0:
            raise ValueError("price must be positive")
        window = self._prices.setdefault(mint, deque(maxlen=self._lookback))
        window.append(price)

    def window(self, mint: str) -> list[float]:
        return list(self._prices.get(mint, ()))

    def samples(self, mint: str) -> int:
        return len(self._prices.get(mint, ()))

    def latest(self, mint: str) -> float | None:
        window = self._prices.get(mint)
        return window[-1] if window else None

    def change_bps(self, mint: str) -> float | None:
        """Return the window's first-to-last change in bps."""
        window = self._prices.get(mint)
        if not window or len(window) < 2:
            return None
        first, last = window[0], window[-1]
        return (last / first - 1) * BPS_DENOMINATOR

    def reset(self, mint: str) -> None:
        self._prices.pop(mint, None)


class MomentumStrategy:
    """Stateful strategy driven by :class:`PriceHistory`."""

    def __init__(self, params: MomentumParams | None = None) -> None:
        self.params = params or MomentumParams()
        self.history = PriceHistory(self.params.lookback)

    def observe(self, mint: str, price: float) -> None:
        self.history.add(mint, price)

    def evaluate(
        self,
        mint: str,
        *,
        price_impact_bps: int = 0,
        has_position: bool = False,
    ) -> Signal:
        """Signal for ``mint`` given the prices observed so far."""
        if has_position:
            return Signal.HOLD
        if self.history.samples(mint) < self.params.min_samples:
            return Signal.HOLD
        if price_impact_bps > self.params.max_price_impact_bps:
            return Signal.HOLD
        change = self.history.change_bps(mint)
        if change is None or change < self.params.buy_threshold_bps:
            return Signal.HOLD
        return Signal.BUY
