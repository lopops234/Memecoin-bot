# Memecoin bot

A Solana memecoin trading bot built to be **free to run** and to pay the
**lowest fee** that still lands a transaction. It quotes every Solana DEX through
Jupiter, sizes positions against hard risk limits, and refuses trades whose
expected move cannot cover the round trip.

**It is a dry run by default: nothing is signed or submitted until you opt in.**

## Why this is cheap and free

| Cost | How it is minimized |
| --- | --- |
| Data / quotes | Jupiter's free public API (`lite-api.jup.ag`) — no API key, no plan, no rate-limit contract |
| RPC | Any free RPC endpoint; only `getBalance`, `getRecentPrioritizationFees` and `sendTransaction` are used |
| Base network fee | 5,000 lamports per signature (~$0.001), the Solana minimum |
| Priority fee | Set to a percentile of *recently observed* fees and hard-capped by `MAX_PRIORITY_FEE_LAMPORTS` — never a fixed guess |
| Bot / referral fee | Zero. `platformFeeBps=0` is sent on every quote, so no cut is taken from your trades |
| DEX + slippage | `restrictIntermediateTokens` keeps routes short and liquid; `SLIPPAGE_BPS` bounds the worst fill |
| Wasted trades | `fees.is_trade_worth_it` blocks entries whose target move is smaller than the round-trip cost |

## Install

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

## Use

```bash
# effective settings and the cheapest possible swap fee
memecoin-bot config

# what a 0.05 SOL buy would get you, and what it would cost in price impact
memecoin-bot quote <TOKEN_MINT>

# watch mints and trade them (dry run unless DRY_RUN=false)
memecoin-bot run <TOKEN_MINT> [<TOKEN_MINT> ...] --iterations 10
```

## Configuration

All settings come from the environment; every one of them has a safe default.

| Variable | Default | Meaning |
| --- | --- | --- |
| `DRY_RUN` | `true` | When true, nothing is signed or sent |
| `PRIVATE_KEY` | — | Base58 or JSON-array secret key. Required only for live trading |
| `RPC_URL` | `https://api.mainnet-beta.solana.com` | Solana RPC endpoint |
| `JUPITER_BASE_URL` | `https://lite-api.jup.ag` | Jupiter API base URL |
| `TRADE_SIZE_SOL` | `0.05` | Size of a single entry |
| `MAX_POSITION_SOL` | `0.25` | Total lamports the bot may hold in open positions |
| `SLIPPAGE_BPS` | `100` | Max slippage per swap |
| `MAX_PRIORITY_FEE_LAMPORTS` | `20000` | Hard cap on the priority fee per transaction |
| `PRIORITY_FEE_PERCENTILE` | `50` | Percentile of recent fees to bid |
| `TAKE_PROFIT_PCT` | `0.5` | Exit at +50% |
| `STOP_LOSS_PCT` | `0.2` | Exit at −20% |
| `POLL_INTERVAL_SECONDS` | `15` | Delay between cycles |

## Layout

| Module | Responsibility |
| --- | --- |
| `config.py` | Environment parsing and validation, lamport conversions |
| `fees.py` | Priority-fee selection, swap cost estimates, breakeven math |
| `jupiter.py` | Free Jupiter quote / swap / price client |
| `rpc.py` | Minimal Solana JSON-RPC client |
| `risk.py` | Position bookkeeping, sizing, stop loss / take profit / trailing stop |
| `strategy.py` | Rolling price window and momentum entry signal |
| `trader.py` | Orchestration of quote → risk → fee check → execution |
| `cli.py` | `config`, `quote` and `run` commands |

## Development

```bash
pytest --cov=memecoin_bot --cov-report=term-missing
ruff check . && ruff format --check .
mypy
```

The test suite is fully offline: HTTP is served by `httpx.MockTransport`, and a
whole buy/sell cycle runs against fakes, so no wallet or network is needed.

## Risk

Memecoins are extremely volatile and most go to zero. This is not financial
advice; run it with money you are willing to lose, and keep `DRY_RUN=true` until
you have watched its decisions for a while.
