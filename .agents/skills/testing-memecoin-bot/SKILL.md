---
name: testing-memecoin-bot
description: How to set up and end-to-end test the memecoin-bot Solana CLI, including how to prove dry-run safety (nothing signed/submitted) and how to force the momentum buy path deterministically.
---

# Testing the memecoin-bot CLI

This repo is a **terminal app** (`memecoin-bot`), no frontend. Test it via the shell. If a recording
is needed, drive a GUI terminal (`konsole` is available on the Devin box) since the app under test is
itself a CLI.

## Setup

```bash
python3 -m venv /tmp/mc-fresh
/tmp/mc-fresh/bin/pip install -e ".[dev]"          # run from repo root
export PATH=/tmp/mc-fresh/bin:$PATH                # gives you `memecoin-bot`
```

Gates (all should be clean):

```bash
pytest --cov=memecoin_bot --cov-report=term-missing   # expect 100% coverage
ruff check . && ruff format --check . && mypy
```

## Devin Secrets Needed

**None.** This is important: the bot must run end-to-end with **no** wallet credential. Dry run
never constructs a `Wallet` (only built when `config.private_key` is set), so no public or private
key is required. Never set `DRY_RUN=false` with a funded key. If a keypair is genuinely needed for
some future live-path test, generate a throwaway one locally with `solders` — never request real funds.

Always strip the env explicitly when testing dry run so a stray variable can't invalidate the result:

```bash
env -u PRIVATE_KEY ... memecoin-bot run <MINT> --iterations 6
```

## Config surface

Env vars: `RPC_URL`, `JUPITER_BASE_URL`, `BASE_MINT`, `TRADE_SIZE_SOL`, `MAX_POSITION_SOL`,
`SLIPPAGE_BPS`, `MAX_PRIORITY_FEE_LAMPORTS`, `PRIORITY_FEE_PERCENTILE`, `TAKE_PROFIT_PCT`,
`STOP_LOSS_PCT`, `POLL_INTERVAL_SECONDS`, `DRY_RUN`, `PRIVATE_KEY`. See `.env.example`.

Invalid config surfaces via `parser.error()`, so expect **exit code 2** and a one-line
`memecoin-bot: error: ...` message — *not* exit 1 and not a traceback. Runtime Jupiter/wallet errors
exit **1**. Assert on the exit code, since both paths print a single line.

## Proving dry-run safety (the assertion that matters)

Do not trust the `dry run: no transaction will be signed or submitted` log line. Put recording
interceptors in front of **both** outbound dependencies and audit what they received.
`Trader._submit` is the only caller of `build_swap_transaction` (POST `/swap/v1/swap`) and
`rpc.send_transaction`, so two log files cover every possible leak.

1. A local HTTP server used as `JUPITER_BASE_URL` that forwards `GET /swap/v1/quote` upstream to the
   real `https://lite-api.jup.ag` (keeps quotes live) and logs every request.
2. A local JSON-RPC server used as `RPC_URL` that logs every method name.

**Make the interceptors return success, not errors.** The swap endpoint should return a plausible
`swapTransaction` and `sendTransaction` a plausible signature, so a leak *succeeds visibly* instead
of failing with an error that could be mistaken for safety.

Then audit:

```bash
grep -c 'POST /swap/v1/swap' jup.log   # must be 0
grep -c sendTransaction      rpc.log   # must be 0
```

In dry run you should see only `getRecentPrioritizationFees` on the RPC — `getBalance` is absent too,
because no wallet exists. Same logs let you verify the fee claims: every quote URL should contain
`platformFeeBps=0` and `restrictIntermediateTokens=true`.

## Forcing the momentum buy deterministically

`MomentumStrategy` needs `min_samples=3` observations and a window first->last rise >=
`--buy-threshold-bps`. With live prices a buy is **not guaranteed** — on real BONK data roughly half
of 6-8 cycle runs produce no buy, so a run with no buy is not evidence of breakage.

To force it, have the Jupiter proxy keep the real route/impact but shrink `outAmount` ~1% per call
(price is carried as lamports-per-token = `in/out`, so a shrinking `outAmount` is a *rising* price).
With `--buy-threshold-bps 1 --iterations 6 POLL_INTERVAL_SECONDS=1` the buy fires on cycle ~3:

```
INFO buy <mint> in=50000000 out=... fee=5350 sig=dry-run
```

`fee=5350` = 5,000 base + 350 priority. Cross-check priority against what your fake RPC serves:
`percentile(samples, PRIORITY_FEE_PERCENTILE)` µlamports/CU x 200,000 CU / 1e6, capped by
`MAX_PRIORITY_FEE_LAMPORTS * 1e6 // 200000`. It collapses to 0 when the RPC returns no samples.

## Robustness scenarios worth covering

* Rate limiting: make the Jupiter interceptor return **429**. Expect one `WARNING <mint>: GET ... failed`
  per mint per cycle, all `--iterations` cycles still completed, exit 0.
* Unreachable RPC: `RPC_URL=http://127.0.0.1:9/`. Expect
  `WARNING could not read recent prioritization fees: ... Connection refused` while quote polling
  continues (the fee probe is wrapped in a broad except and degrades to a zero priority fee).
* Poll interval: verify with log timestamps, not by feel.

## Gotcha: don't pipe the bot through grep when testing Ctrl-C

Piping (`memecoin-bot run ... 2>&1 | grep -v 'HTTP Request'`) is fine for readability, but on Ctrl-C
the SIGINT hits the whole pipeline: `grep` can die before the bot's final
`stopped after N cycles` line flushes, and bash reports `exit=130` for the pipeline. That looks like a
dirty exit but is a harness artifact. Redirect to a file instead, then inspect it:

```bash
memecoin-bot run <MINTS> > /tmp/ctrlc.log 2>&1     # Ctrl-C, then:
echo "exit=$?"; grep -v 'HTTP Request' /tmp/ctrlc.log
# expect: INFO stopped after N cycles, exit=0, zero tracebacks
```

Also note `-v`/`--verbose` sets DEBUG globally and floods the terminal with httpx internals — avoid it
in recordings; default INFO already logs one `HTTP Request` line per call.

## Network

`https://lite-api.jup.ag` is keyless and was reachable from the Devin box. Sanity check before
blaming the bot:

```bash
curl -s -o /dev/null -w '%{http_code}\n' 'https://lite-api.jup.ag/price/v3?ids=So11111111111111111111111111111111111111112'
```

Useful real mints: BONK `DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263`,
WIF `EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm`. To prove `quote` output is live rather than
stubbed, hit `/swap/v1/quote` with `curl` for the same amount and compare `outAmount` exactly.
