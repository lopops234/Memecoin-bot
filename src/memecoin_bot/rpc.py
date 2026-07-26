"""Minimal Solana JSON-RPC client.

Only the handful of methods the bot needs are implemented, over plain HTTP, so
any free RPC endpoint works without an SDK-specific client.
"""

from __future__ import annotations

from typing import Any, Protocol

import httpx


class RpcError(RuntimeError):
    """Raised when the RPC endpoint errors or answers with an odd shape."""


class SupportsRpc(Protocol):
    """The RPC surface the trader depends on."""

    def get_balance(self, public_key: str) -> int: ...

    def get_recent_prioritization_fees(self, accounts: list[str] | None = None) -> list[int]: ...

    def send_transaction(self, signed_base64: str) -> str: ...


class SolanaRpc:
    """JSON-RPC client for a Solana node."""

    def __init__(
        self,
        url: str = "https://api.mainnet-beta.solana.com",
        client: httpx.Client | None = None,
        timeout: float = 15.0,
    ) -> None:
        self.url = url
        self._owns_client = client is None
        self._client = client or httpx.Client(timeout=timeout)
        self._request_id = 0

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> SolanaRpc:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _call(self, method: str, params: list[Any]) -> Any:
        self._request_id += 1
        body = {"jsonrpc": "2.0", "id": self._request_id, "method": method, "params": params}
        try:
            response = self._client.post(self.url, json=body)
            response.raise_for_status()
            payload = response.json()
        except httpx.HTTPError as exc:
            raise RpcError(f"{method} failed: {exc}") from exc
        except ValueError as exc:
            raise RpcError(f"{method} returned invalid JSON") from exc
        if not isinstance(payload, dict):
            raise RpcError(f"{method} returned {type(payload).__name__}, expected object")
        if payload.get("error"):
            raise RpcError(f"{method} error: {payload['error']}")
        if "result" not in payload:
            raise RpcError(f"{method} response missing result: {payload!r}")
        return payload["result"]

    def get_balance(self, public_key: str) -> int:
        """Wallet balance in lamports."""
        result = self._call("getBalance", [public_key])
        if isinstance(result, dict) and "value" in result:
            return int(result["value"])
        raise RpcError(f"unexpected getBalance result: {result!r}")

    def get_recent_prioritization_fees(self, accounts: list[str] | None = None) -> list[int]:
        """Recent per-compute-unit fees (micro-lamports) observed by the node."""
        result = self._call("getRecentPrioritizationFees", [accounts or []])
        if not isinstance(result, list):
            raise RpcError(f"unexpected getRecentPrioritizationFees result: {result!r}")
        fees: list[int] = []
        for entry in result:
            if isinstance(entry, dict) and entry.get("prioritizationFee") is not None:
                fees.append(int(entry["prioritizationFee"]))
        return fees

    def send_transaction(self, signed_base64: str) -> str:
        """Submit a signed transaction and return its signature."""
        result = self._call(
            "sendTransaction",
            [signed_base64, {"encoding": "base64", "skipPreflight": False, "maxRetries": 3}],
        )
        if not isinstance(result, str) or not result:
            raise RpcError(f"unexpected sendTransaction result: {result!r}")
        return result
