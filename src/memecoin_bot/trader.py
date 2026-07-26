"""Trading loop orchestration.

The trader wires together quotes (Jupiter), fee math, risk limits and the
strategy.  Everything it touches is injected, so a full buy/sell cycle can be
exercised without a network or a funded wallet, and ``dry_run`` keeps signing and
submission switched off by default.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum

from . import fees
from .config import Config
from .jupiter import JupiterClient, Quote
from .risk import ExitReason, Portfolio, Position, exit_reason, position_size_lamports
from .rpc import SupportsRpc
from .strategy import MomentumStrategy, Signal
from .wallet import Wallet

logger = logging.getLogger(__name__)

BPS_DENOMINATOR = 10_000


class Action(str, Enum):
    BUY = "buy"
    SELL = "sell"


@dataclass(frozen=True)
class TradeResult:
    """Outcome of one executed (or simulated) trade."""

    action: Action
    mint: str
    in_amount: int
    out_amount: int
    fee_lamports: int
    dry_run: bool
    signature: str | None = None
    reason: str | None = None


class Trader:
    """Single-threaded trading engine."""

    def __init__(
        self,
        config: Config,
        jupiter: JupiterClient,
        *,
        rpc: SupportsRpc | None = None,
        wallet: Wallet | None = None,
        strategy: MomentumStrategy | None = None,
        portfolio: Portfolio | None = None,
    ) -> None:
        if not config.dry_run and (wallet is None or rpc is None):
            raise ValueError("live trading requires both a wallet and an RPC client")
        self.config = config
        self.jupiter = jupiter
        self.rpc = rpc
        self.wallet = wallet
        self.strategy = strategy or MomentumStrategy()
        self.portfolio = portfolio or Portfolio()

    # -- fees ---------------------------------------------------------------
    def priority_fee_micro_lamports(self) -> int:
        """Current price per compute unit, capped by config."""
        recent: list[int] = []
        if self.rpc is not None:
            try:
                recent = self.rpc.get_recent_prioritization_fees()
            except Exception as exc:  # a fee probe must never abort a cycle
                logger.warning("could not read recent prioritization fees: %s", exc)
        return fees.choose_priority_fee(
            recent,
            percentile_target=self.config.priority_fee_percentile,
            max_priority_fee_lamports=self.config.max_priority_fee_lamports,
        )

    def round_trip_cost_lamports(self, micro_lamports_per_cu: int) -> int:
        cost = fees.estimate_swap_cost(micro_lamports_per_cu)
        return fees.round_trip_cost_lamports(cost, cost)

    # -- pricing ------------------------------------------------------------
    def buy_quote(self, mint: str, amount_lamports: int) -> Quote:
        return self.jupiter.get_quote(
            self.config.base_mint,
            mint,
            amount_lamports,
            slippage_bps=self.config.slippage_bps,
        )

    def sell_quote(self, mint: str, amount_tokens: int) -> Quote:
        return self.jupiter.get_quote(
            mint,
            self.config.base_mint,
            amount_tokens,
            slippage_bps=self.config.slippage_bps,
        )

    @staticmethod
    def price_from_buy_quote(quote: Quote) -> float:
        """Lamports per token unit implied by a base -> token quote."""
        return quote.in_amount / quote.out_amount

    def available_lamports(self) -> int:
        if self.rpc is not None and self.wallet is not None:
            return self.rpc.get_balance(self.wallet.public_key)
        # Dry runs assume exactly the configured budget is available.
        return self.config.max_position_lamports + 10_000

    # -- execution ----------------------------------------------------------
    def _submit(self, quote: Quote, micro_lamports_per_cu: int) -> str | None:
        if self.config.dry_run or self.wallet is None or self.rpc is None:
            return None
        encoded = self.jupiter.build_swap_transaction(
            quote,
            self.wallet.public_key,
            compute_unit_price_micro_lamports=micro_lamports_per_cu,
        )
        return self.rpc.send_transaction(self.wallet.sign_base64_transaction(encoded))

    def open_position(self, mint: str, quote: Quote, fee_lamports: int) -> TradeResult:
        signature = self._submit(quote, self.priority_fee_micro_lamports())
        self.portfolio.open(
            Position(
                mint=mint,
                amount_tokens=quote.out_amount,
                cost_lamports=quote.in_amount,
                fees_lamports=fee_lamports,
            )
        )
        return TradeResult(
            action=Action.BUY,
            mint=mint,
            in_amount=quote.in_amount,
            out_amount=quote.out_amount,
            fee_lamports=fee_lamports,
            dry_run=self.config.dry_run,
            signature=signature,
            reason="momentum",
        )

    def close_position(self, mint: str, quote: Quote, reason: ExitReason) -> TradeResult:
        micro_lamports = self.priority_fee_micro_lamports()
        signature = self._submit(quote, micro_lamports)
        self.portfolio.close(mint)
        return TradeResult(
            action=Action.SELL,
            mint=mint,
            in_amount=quote.in_amount,
            out_amount=quote.out_amount,
            fee_lamports=fees.estimate_swap_cost(micro_lamports).total_lamports,
            dry_run=self.config.dry_run,
            signature=signature,
            reason=reason.value,
        )

    # -- main loop ----------------------------------------------------------
    def step(self, mint: str) -> TradeResult | None:
        """Evaluate one token once; return a trade if one was made."""
        position = self.portfolio.get(mint)
        micro_lamports = self.priority_fee_micro_lamports()

        if position is not None:
            sell = self.sell_quote(mint, position.amount_tokens)
            price = sell.out_amount / sell.in_amount
            position = self.portfolio.mark(mint, price)
            reason = exit_reason(
                position,
                price,
                take_profit_pct=self.config.take_profit_pct,
                stop_loss_pct=self.config.stop_loss_pct,
            )
            if reason is None:
                return None
            return self.close_position(mint, sell, reason)

        size = position_size_lamports(
            balance_lamports=self.available_lamports(),
            trade_size_lamports=self.config.trade_size_lamports,
            max_position_lamports=self.config.max_position_lamports,
            open_exposure_lamports=self.portfolio.exposure_lamports(),
        )
        if size <= 0:
            logger.info("skipping %s: no budget left", mint)
            return None

        quote = self.buy_quote(mint, size)
        self.strategy.observe(mint, self.price_from_buy_quote(quote))
        signal = self.strategy.evaluate(mint, price_impact_bps=quote.price_impact_bps)
        if signal is not Signal.BUY:
            return None

        round_trip = self.round_trip_cost_lamports(micro_lamports)
        expected_move_bps = self.config.take_profit_pct * BPS_DENOMINATOR
        if not fees.is_trade_worth_it(
            expected_move_bps,
            size,
            round_trip,
            price_impact_bps=quote.price_impact_bps,
        ):
            logger.info("skipping %s: fees exceed the expected move", mint)
            return None

        return self.open_position(
            mint, quote, fees.estimate_swap_cost(micro_lamports).total_lamports
        )
