"""Command line entry point."""

from __future__ import annotations

import argparse
import logging
import time
from collections.abc import Callable, Mapping, Sequence

from .config import Config, ConfigError, lamports_to_sol, load_config
from .fees import estimate_swap_cost
from .jupiter import JupiterClient, JupiterError
from .rpc import SolanaRpc
from .strategy import MomentumParams, MomentumStrategy
from .trader import Trader
from .wallet import Wallet, WalletError

logger = logging.getLogger("memecoin_bot")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="memecoin-bot", description=__doc__)
    parser.add_argument("--verbose", "-v", action="store_true", help="log at DEBUG level")
    subparsers = parser.add_subparsers(dest="command", required=True)

    show = subparsers.add_parser("config", help="print the effective configuration")
    show.set_defaults(handler=cmd_config)

    quote = subparsers.add_parser("quote", help="print a quote for one token")
    quote.add_argument("mint", help="token mint address")
    quote.set_defaults(handler=cmd_quote)

    run = subparsers.add_parser("run", help="poll mints and trade them")
    run.add_argument("mints", nargs="+", help="token mint addresses to watch")
    run.add_argument("--iterations", type=int, default=0, help="stop after N cycles (0 = forever)")
    run.add_argument(
        "--buy-threshold-bps",
        type=int,
        default=MomentumParams().buy_threshold_bps,
        help="momentum needed to buy, in basis points",
    )
    run.set_defaults(handler=cmd_run)
    return parser


def cmd_config(args: argparse.Namespace, config: Config) -> int:
    fee = estimate_swap_cost(0)
    print(f"rpc_url:              {config.rpc_url}")
    print(f"jupiter_base_url:     {config.jupiter_base_url}")
    print(f"dry_run:              {config.dry_run}")
    print(f"trade_size_sol:       {config.trade_size_sol}")
    print(f"max_position_sol:     {config.max_position_sol}")
    print(f"slippage_bps:         {config.slippage_bps}")
    print(f"take_profit_pct:      {config.take_profit_pct}")
    print(f"stop_loss_pct:        {config.stop_loss_pct}")
    print(f"min_swap_fee_sol:     {lamports_to_sol(fee.total_lamports)}")
    return 0


def cmd_quote(args: argparse.Namespace, config: Config) -> int:
    with JupiterClient(config.jupiter_base_url) as jupiter:
        quote = jupiter.get_quote(
            config.base_mint,
            args.mint,
            config.trade_size_lamports,
            slippage_bps=config.slippage_bps,
        )
    print(f"in:            {lamports_to_sol(quote.in_amount)} SOL")
    print(f"out:           {quote.out_amount} raw units")
    print(f"price impact:  {quote.price_impact_bps} bps")
    print(f"route:         {' -> '.join(quote.route_labels) or 'direct'}")
    return 0


def cmd_run(
    args: argparse.Namespace, config: Config, sleep: Callable[[float], None] | None = None
) -> int:
    sleep = sleep or time.sleep
    wallet = Wallet.from_secret(config.private_key) if config.private_key else None
    rpc = SolanaRpc(config.rpc_url)
    strategy = MomentumStrategy(MomentumParams(buy_threshold_bps=args.buy_threshold_bps))
    with JupiterClient(config.jupiter_base_url) as jupiter:
        trader = Trader(config, jupiter, rpc=rpc, wallet=wallet, strategy=strategy)
        if config.dry_run:
            logger.info("dry run: no transaction will be signed or submitted")
        cycle = 0
        try:
            while args.iterations <= 0 or cycle < args.iterations:
                cycle += 1
                for mint in args.mints:
                    try:
                        result = trader.step(mint)
                    except (JupiterError, ValueError) as exc:
                        logger.warning("%s: %s", mint, exc)
                        continue
                    if result is not None:
                        logger.info(
                            "%s %s in=%s out=%s fee=%s sig=%s",
                            result.action.value,
                            result.mint,
                            result.in_amount,
                            result.out_amount,
                            result.fee_lamports,
                            result.signature or "dry-run",
                        )
                if args.iterations <= 0 or cycle < args.iterations:
                    sleep(config.poll_interval_seconds)
        except KeyboardInterrupt:
            logger.info("stopped after %s cycles", cycle)
        finally:
            rpc.close()
    return 0


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    try:
        config = load_config(env)
    except ConfigError as exc:
        parser.error(str(exc))
    try:
        return int(args.handler(args, config))
    except (JupiterError, WalletError) as exc:
        logger.error("%s", exc)
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
