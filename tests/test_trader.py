from __future__ import annotations

from typing import Any, cast

import pytest

from conftest import MEME, SOL, FakeJupiter, FakeRpc, FakeWallet, make_quote
from memecoin_bot.config import Config
from memecoin_bot.fees import DEFAULT_COMPUTE_UNIT_LIMIT, priority_fee_lamports
from memecoin_bot.jupiter import JupiterClient
from memecoin_bot.risk import ExitReason, Portfolio, Position
from memecoin_bot.strategy import MomentumParams, MomentumStrategy
from memecoin_bot.trader import Action, Trader
from memecoin_bot.wallet import Wallet


def build_trader(
    config: Config,
    jupiter: FakeJupiter,
    *,
    rpc: FakeRpc | None = None,
    wallet: FakeWallet | None = None,
    strategy: MomentumStrategy | None = None,
    portfolio: Portfolio | None = None,
) -> Trader:
    return Trader(
        config,
        cast(JupiterClient, jupiter),
        rpc=rpc,
        wallet=cast(Wallet, wallet),
        strategy=strategy or MomentumStrategy(MomentumParams(min_samples=2, buy_threshold_bps=300)),
        portfolio=portfolio,
    )


def test_live_trading_requires_wallet_and_rpc(
    live_config: Config, fake_jupiter: FakeJupiter
) -> None:
    with pytest.raises(ValueError, match="live trading"):
        build_trader(live_config, fake_jupiter)


def test_priority_fee_follows_the_configured_percentile(
    dry_config: Config, fake_jupiter: FakeJupiter
) -> None:
    rpc = FakeRpc(fees=[100, 200, 300])
    trader = build_trader(dry_config, fake_jupiter, rpc=rpc)
    assert trader.priority_fee_micro_lamports() == 200


def test_priority_fee_is_capped_by_config(fake_jupiter: FakeJupiter) -> None:
    config = Config(max_priority_fee_lamports=1_000, priority_fee_percentile=100)
    trader = build_trader(config, fake_jupiter, rpc=FakeRpc(fees=[10**9]))
    assert priority_fee_lamports(trader.priority_fee_micro_lamports()) <= 1_000


def test_priority_fee_without_rpc_is_zero(dry_config: Config, fake_jupiter: FakeJupiter) -> None:
    assert build_trader(dry_config, fake_jupiter).priority_fee_micro_lamports() == 0


def test_priority_fee_survives_a_failing_rpc(dry_config: Config, fake_jupiter: FakeJupiter) -> None:
    rpc = FakeRpc()
    rpc.fee_error = RuntimeError("rate limited")
    assert build_trader(dry_config, fake_jupiter, rpc=rpc).priority_fee_micro_lamports() == 0


def test_round_trip_cost_counts_both_legs(dry_config: Config, fake_jupiter: FakeJupiter) -> None:
    trader = build_trader(dry_config, fake_jupiter)
    micro = 1_000
    per_leg = 5_000 + priority_fee_lamports(micro, DEFAULT_COMPUTE_UNIT_LIMIT)
    assert trader.round_trip_cost_lamports(micro) == 2 * per_leg


def test_price_from_buy_quote_is_lamports_per_token() -> None:
    quote = make_quote(in_amount=50_000_000, out_amount=1_000_000)
    assert Trader.price_from_buy_quote(quote) == pytest.approx(50.0)


def test_available_lamports_uses_rpc_when_live_capable(
    dry_config: Config, fake_jupiter: FakeJupiter
) -> None:
    trader = build_trader(dry_config, fake_jupiter, rpc=FakeRpc(balance=777), wallet=FakeWallet())
    assert trader.available_lamports() == 777


def test_available_lamports_falls_back_to_the_budget(
    dry_config: Config, fake_jupiter: FakeJupiter
) -> None:
    trader = build_trader(dry_config, fake_jupiter)
    assert trader.available_lamports() == dry_config.max_position_lamports + 10_000


def test_step_holds_until_momentum_appears(dry_config: Config, fake_jupiter: FakeJupiter) -> None:
    trader = build_trader(dry_config, fake_jupiter)
    fake_jupiter.queue(make_quote(out_amount=1_000_000))
    fake_jupiter.queue(make_quote(out_amount=1_000_100))  # +1 bps in price terms
    assert trader.step(MEME) is None
    assert trader.step(MEME) is None
    assert len(trader.portfolio) == 0


def test_step_buys_on_momentum_and_records_the_position(
    dry_config: Config, fake_jupiter: FakeJupiter
) -> None:
    trader = build_trader(dry_config, fake_jupiter)
    # More output tokens per SOL means a cheaper token, so momentum needs fewer of them.
    fake_jupiter.queue(make_quote(out_amount=1_000_000))
    fake_jupiter.queue(make_quote(out_amount=900_000))
    assert trader.step(MEME) is None
    result = trader.step(MEME)

    assert result is not None
    assert result.action is Action.BUY
    assert result.dry_run is True
    assert result.signature is None
    assert result.reason == "momentum"
    position = trader.portfolio.get(MEME)
    assert position is not None
    assert position.amount_tokens == 900_000
    assert fake_jupiter.requests[0][:2] == (SOL, MEME)


def test_step_skips_when_the_budget_is_exhausted(
    dry_config: Config, fake_jupiter: FakeJupiter
) -> None:
    portfolio = Portfolio(
        {
            "OTHER": Position(
                mint="OTHER",
                amount_tokens=1,
                cost_lamports=dry_config.max_position_lamports,
            )
        }
    )
    trader = build_trader(dry_config, fake_jupiter, portfolio=portfolio)
    assert trader.step(MEME) is None
    assert fake_jupiter.requests == []  # no quote requested at all


def test_step_skips_when_fees_exceed_the_expected_move(fake_jupiter: FakeJupiter) -> None:
    # A tiny trade with a big fee cap can never pay for itself.
    config = Config(
        trade_size_sol=0.00002,
        max_position_sol=0.00002,
        take_profit_pct=0.01,
        max_priority_fee_lamports=20_000,
        priority_fee_percentile=100,
    )
    trader = build_trader(config, fake_jupiter, rpc=FakeRpc(fees=[10**9]))
    fake_jupiter.queue(make_quote(in_amount=20_000, out_amount=1_000_000))
    fake_jupiter.queue(make_quote(in_amount=20_000, out_amount=500_000))
    assert trader.step(MEME) is None
    assert trader.step(MEME) is None
    assert len(trader.portfolio) == 0


def test_step_skips_when_price_impact_is_too_high(
    dry_config: Config, fake_jupiter: FakeJupiter
) -> None:
    strategy = MomentumStrategy(
        MomentumParams(min_samples=2, buy_threshold_bps=300, max_price_impact_bps=50)
    )
    trader = build_trader(dry_config, fake_jupiter, strategy=strategy)
    fake_jupiter.queue(make_quote(out_amount=1_000_000, price_impact_bps=500))
    fake_jupiter.queue(make_quote(out_amount=500_000, price_impact_bps=500))
    assert trader.step(MEME) is None
    assert trader.step(MEME) is None
    assert len(trader.portfolio) == 0


def test_step_takes_profit_on_an_open_position(
    dry_config: Config, fake_jupiter: FakeJupiter
) -> None:
    portfolio = Portfolio(
        {MEME: Position(mint=MEME, amount_tokens=1_000_000, cost_lamports=50_000_000)}
    )
    trader = build_trader(dry_config, fake_jupiter, portfolio=portfolio)
    # Selling the position back yields 2x the lamports that were paid for it.
    fake_jupiter.queue(
        make_quote(input_mint=MEME, output_mint=SOL, in_amount=1_000_000, out_amount=100_000_000)
    )
    result = trader.step(MEME)

    assert result is not None
    assert result.action is Action.SELL
    assert result.reason == ExitReason.TAKE_PROFIT.value
    assert MEME not in trader.portfolio
    assert fake_jupiter.requests[0][:2] == (MEME, SOL)


def test_step_stops_out_an_open_position(dry_config: Config, fake_jupiter: FakeJupiter) -> None:
    portfolio = Portfolio(
        {MEME: Position(mint=MEME, amount_tokens=1_000_000, cost_lamports=50_000_000)}
    )
    trader = build_trader(dry_config, fake_jupiter, portfolio=portfolio)
    fake_jupiter.queue(
        make_quote(input_mint=MEME, output_mint=SOL, in_amount=1_000_000, out_amount=25_000_000)
    )
    result = trader.step(MEME)
    assert result is not None
    assert result.reason == ExitReason.STOP_LOSS.value


def test_step_holds_an_open_position_inside_the_band(
    dry_config: Config, fake_jupiter: FakeJupiter
) -> None:
    portfolio = Portfolio(
        {MEME: Position(mint=MEME, amount_tokens=1_000_000, cost_lamports=50_000_000)}
    )
    trader = build_trader(dry_config, fake_jupiter, portfolio=portfolio)
    fake_jupiter.queue(
        make_quote(input_mint=MEME, output_mint=SOL, in_amount=1_000_000, out_amount=55_000_000)
    )
    assert trader.step(MEME) is None
    position = trader.portfolio.get(MEME)
    assert position is not None
    assert position.high_water_price == pytest.approx(55.0)


def test_dry_run_never_signs_or_sends(dry_config: Config, fake_jupiter: FakeJupiter) -> None:
    rpc = FakeRpc()
    wallet = FakeWallet()
    trader = build_trader(dry_config, fake_jupiter, rpc=rpc, wallet=wallet)
    fake_jupiter.queue(make_quote(out_amount=1_000_000))
    fake_jupiter.queue(make_quote(out_amount=500_000))
    trader.step(MEME)
    trader.step(MEME)
    assert wallet.signed == []
    assert rpc.sent == []
    assert fake_jupiter.swap_calls == []


def test_live_run_signs_and_submits(live_config: Config, fake_jupiter: FakeJupiter) -> None:
    rpc = FakeRpc(fees=[500])
    wallet = FakeWallet()
    trader = build_trader(live_config, fake_jupiter, rpc=rpc, wallet=wallet)
    fake_jupiter.queue(make_quote(out_amount=1_000_000))
    fake_jupiter.queue(make_quote(out_amount=500_000))
    trader.step(MEME)
    result = trader.step(MEME)

    assert result is not None
    assert result.dry_run is False
    assert result.signature == "sig1"
    assert wallet.signed == [fake_jupiter.swap_transaction]
    assert rpc.sent == [f"signed:{fake_jupiter.swap_transaction}"]
    swap_call: dict[str, Any] = fake_jupiter.swap_calls[0]
    assert swap_call["user"] == wallet.public_key
    assert swap_call["compute_unit_price_micro_lamports"] == 500
