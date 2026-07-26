"""Thin client for Jupiter's free public API.

``lite-api.jup.ag`` needs no API key and no paid plan, which is why it is the
default venue: quotes are aggregated across every Solana DEX and the bot never
attaches a platform (referral) fee of its own.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

QUOTE_PATH = "/swap/v1/quote"
SWAP_PATH = "/swap/v1/swap"
PRICE_PATH = "/price/v3"


class JupiterError(RuntimeError):
    """Raised when Jupiter returns an error or an unusable payload."""


@dataclass(frozen=True)
class Quote:
    """A normalized Jupiter quote."""

    input_mint: str
    output_mint: str
    in_amount: int
    out_amount: int
    other_amount_threshold: int
    price_impact_bps: int
    slippage_bps: int
    route_labels: tuple[str, ...]
    raw: dict[str, Any]

    @property
    def price(self) -> float:
        """Output units per input unit."""
        if self.in_amount == 0:
            raise JupiterError("quote has a zero input amount")
        return self.out_amount / self.in_amount


def parse_quote(payload: dict[str, Any]) -> Quote:
    """Convert a raw quote payload into a :class:`Quote`."""
    if "error" in payload:
        raise JupiterError(str(payload["error"]))
    try:
        in_amount = int(payload["inAmount"])
        out_amount = int(payload["outAmount"])
        input_mint = payload["inputMint"]
        output_mint = payload["outputMint"]
    except (KeyError, TypeError, ValueError) as exc:
        raise JupiterError(f"malformed quote payload: {payload!r}") from exc
    if out_amount <= 0:
        raise JupiterError("quote has a non-positive output amount")

    price_impact = float(payload.get("priceImpactPct") or 0.0)
    route_plan = payload.get("routePlan") or []
    labels = tuple(
        str(step["swapInfo"]["label"])
        for step in route_plan
        if isinstance(step, dict) and "label" in (step.get("swapInfo") or {})
    )
    return Quote(
        input_mint=input_mint,
        output_mint=output_mint,
        in_amount=in_amount,
        out_amount=out_amount,
        other_amount_threshold=int(payload.get("otherAmountThreshold") or out_amount),
        price_impact_bps=round(abs(price_impact) * 10_000),
        slippage_bps=int(payload.get("slippageBps") or 0),
        route_labels=labels,
        raw=payload,
    )


class JupiterClient:
    """Blocking Jupiter client.

    The HTTP client is injected so tests (and callers wanting custom timeouts or
    retries) stay in control of transport behaviour.
    """

    def __init__(
        self,
        base_url: str = "https://lite-api.jup.ag",
        client: httpx.Client | None = None,
        timeout: float = 10.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._owns_client = client is None
        self._client = client or httpx.Client(timeout=timeout)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> JupiterClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        try:
            response = self._client.request(method, url, **kwargs)
            response.raise_for_status()
            payload = response.json()
        except httpx.HTTPError as exc:
            raise JupiterError(f"{method} {url} failed: {exc}") from exc
        except ValueError as exc:
            raise JupiterError(f"{method} {url} returned invalid JSON") from exc
        if not isinstance(payload, dict):
            raise JupiterError(f"{method} {url} returned {type(payload).__name__}, expected object")
        return payload

    def get_quote(
        self,
        input_mint: str,
        output_mint: str,
        amount: int,
        *,
        slippage_bps: int = 100,
        only_direct_routes: bool = False,
        restrict_intermediate_tokens: bool = True,
    ) -> Quote:
        """Fetch the best quote for swapping ``amount`` of ``input_mint``.

        ``restrict_intermediate_tokens`` keeps routes on liquid intermediates,
        which lowers both price impact and compute (hence fees).
        """
        if amount <= 0:
            raise ValueError("amount must be positive")
        params = {
            "inputMint": input_mint,
            "outputMint": output_mint,
            "amount": str(amount),
            "slippageBps": str(slippage_bps),
            "onlyDirectRoutes": "true" if only_direct_routes else "false",
            "restrictIntermediateTokens": "true" if restrict_intermediate_tokens else "false",
            # Never charge our users an extra referral fee.
            "platformFeeBps": "0",
        }
        return parse_quote(self._request("GET", QUOTE_PATH, params=params))

    def build_swap_transaction(
        self,
        quote: Quote,
        user_public_key: str,
        *,
        compute_unit_price_micro_lamports: int | None = None,
        max_priority_fee_lamports: int | None = None,
        wrap_and_unwrap_sol: bool = True,
    ) -> str:
        """Ask Jupiter for a base64 unsigned swap transaction.

        Pass ``compute_unit_price_micro_lamports`` to pin the fee we computed
        locally, or ``max_priority_fee_lamports`` to let Jupiter estimate while
        still respecting a hard cap.
        """
        body: dict[str, Any] = {
            "quoteResponse": quote.raw,
            "userPublicKey": user_public_key,
            "wrapAndUnwrapSol": wrap_and_unwrap_sol,
            "dynamicComputeUnitLimit": True,
        }
        if compute_unit_price_micro_lamports is not None:
            if compute_unit_price_micro_lamports < 0:
                raise ValueError("compute unit price must not be negative")
            body["computeUnitPriceMicroLamports"] = compute_unit_price_micro_lamports
        elif max_priority_fee_lamports is not None:
            body["prioritizationFeeLamports"] = {
                "priorityLevelWithMaxLamports": {
                    "priorityLevel": "medium",
                    "maxLamports": max_priority_fee_lamports,
                }
            }
        payload = self._request("POST", SWAP_PATH, json=body)
        transaction = payload.get("swapTransaction")
        if not isinstance(transaction, str) or not transaction:
            raise JupiterError(f"swap response missing swapTransaction: {payload!r}")
        return transaction

    def get_price(self, mint: str) -> float:
        """USD price for ``mint`` from Jupiter's free price API."""
        payload = self._request("GET", PRICE_PATH, params={"ids": mint})
        entry = payload.get(mint)
        if not isinstance(entry, dict) or entry.get("usdPrice") is None:
            raise JupiterError(f"no price for {mint}")
        return float(entry["usdPrice"])
