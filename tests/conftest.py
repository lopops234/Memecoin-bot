from __future__ import annotations

from typing import Any

import pytest

from memecoin_bot.config import Config, sol_to_lamports
from memecoin_bot.jupiter import Quote

SOL = "So11111111111111111111111111111111111111112"
MEME = "MEMEfake111111111111111111111111111111111111"


def make_quote(
    *,
    input_mint: str = SOL,
    output_mint: str = MEME,
    in_amount: int = sol_to_lamports(0.05),
    out_amount: int = 1_000_000,
    price_impact_bps: int = 10,
    slippage_bps: int = 100,
) -> Quote:
    raw: dict[str, Any] = {
        "inputMint": input_mint,
        "outputMint": output_mint,
        "inAmount": str(in_amount),
        "outAmount": str(out_amount),
        "slippageBps": slippage_bps,
    }
    return Quote(
        input_mint=input_mint,
        output_mint=output_mint,
        in_amount=in_amount,
        out_amount=out_amount,
        other_amount_threshold=out_amount,
        price_impact_bps=price_impact_bps,
        slippage_bps=slippage_bps,
        route_labels=("Raydium",),
        raw=raw,
    )


class FakeJupiter:
    """Records quote requests and replays queued quotes."""

    def __init__(self, quotes: list[Quote] | None = None) -> None:
        self.quotes = list(quotes or [])
        self.requests: list[tuple[str, str, int]] = []
        self.swap_calls: list[dict[str, Any]] = []
        self.swap_transaction = "AA=="

    def queue(self, quote: Quote) -> None:
        self.quotes.append(quote)

    def get_quote(
        self, input_mint: str, output_mint: str, amount: int, *, slippage_bps: int = 100
    ) -> Quote:
        self.requests.append((input_mint, output_mint, amount))
        if not self.quotes:
            raise AssertionError("FakeJupiter ran out of queued quotes")
        return self.quotes.pop(0)

    def build_swap_transaction(self, quote: Quote, user_public_key: str, **kwargs: Any) -> str:
        self.swap_calls.append({"quote": quote, "user": user_public_key, **kwargs})
        return self.swap_transaction


class FakeRpc:
    def __init__(self, balance: int = sol_to_lamports(1.0), fees: list[int] | None = None) -> None:
        self.balance = balance
        self.fees = [1_000] if fees is None else fees
        self.sent: list[str] = []
        self.fee_error: Exception | None = None

    def get_balance(self, public_key: str) -> int:
        return self.balance

    def get_recent_prioritization_fees(self, accounts: list[str] | None = None) -> list[int]:
        if self.fee_error is not None:
            raise self.fee_error
        return list(self.fees)

    def send_transaction(self, signed_base64: str) -> str:
        self.sent.append(signed_base64)
        return f"sig{len(self.sent)}"


class FakeWallet:
    public_key = "FakeWa11et1111111111111111111111111111111111"

    def __init__(self) -> None:
        self.signed: list[str] = []

    def sign_base64_transaction(self, encoded: str) -> str:
        self.signed.append(encoded)
        return f"signed:{encoded}"


@pytest.fixture
def dry_config() -> Config:
    return Config(trade_size_sol=0.05, max_position_sol=0.1, dry_run=True)


@pytest.fixture
def live_config() -> Config:
    return Config(
        trade_size_sol=0.05,
        max_position_sol=0.1,
        dry_run=False,
        private_key="not-used-by-fakes",
    )


@pytest.fixture
def fake_jupiter() -> FakeJupiter:
    return FakeJupiter()


@pytest.fixture
def fake_rpc() -> FakeRpc:
    return FakeRpc()
