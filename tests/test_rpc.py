from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from memecoin_bot.rpc import RpcError, SolanaRpc

URL = "https://rpc.test"


def rpc_with(handler: Any) -> SolanaRpc:
    return SolanaRpc(URL, client=httpx.Client(transport=httpx.MockTransport(handler)))


def result(value: Any) -> httpx.Response:
    return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": value})


def test_get_balance_reads_value() -> None:
    with rpc_with(lambda request: result({"context": {"slot": 1}, "value": 12_345})) as rpc:
        assert rpc.get_balance("Pubkey") == 12_345


def test_get_balance_rejects_unexpected_shape() -> None:
    with rpc_with(lambda request: result(12_345)) as rpc:
        with pytest.raises(RpcError, match="getBalance"):
            rpc.get_balance("Pubkey")


def test_get_recent_prioritization_fees_extracts_fees() -> None:
    payload = [
        {"slot": 1, "prioritizationFee": 0},
        {"slot": 2, "prioritizationFee": 1_500},
        {"slot": 3},
        "junk",
    ]
    with rpc_with(lambda request: result(payload)) as rpc:
        assert rpc.get_recent_prioritization_fees(["Account"]) == [0, 1_500]


def test_get_recent_prioritization_fees_rejects_non_list() -> None:
    with rpc_with(lambda request: result({})) as rpc:
        with pytest.raises(RpcError, match="getRecentPrioritizationFees"):
            rpc.get_recent_prioritization_fees()


def test_send_transaction_returns_signature_and_sends_base64() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return result("sig123")

    with rpc_with(handler) as rpc:
        assert rpc.send_transaction("dHg=") == "sig123"

    assert captured["method"] == "sendTransaction"
    assert captured["params"][0] == "dHg="
    assert captured["params"][1]["encoding"] == "base64"


def test_send_transaction_rejects_empty_signature() -> None:
    with rpc_with(lambda request: result("")) as rpc:
        with pytest.raises(RpcError, match="sendTransaction"):
            rpc.send_transaction("dHg=")


def test_rpc_error_payload_is_raised() -> None:
    error = {"jsonrpc": "2.0", "id": 1, "error": {"code": -32002, "message": "blockhash not found"}}
    with rpc_with(lambda request: httpx.Response(200, json=error)) as rpc:
        with pytest.raises(RpcError, match="blockhash not found"):
            rpc.get_balance("Pubkey")


def test_missing_result_is_raised() -> None:
    with rpc_with(lambda request: httpx.Response(200, json={"jsonrpc": "2.0", "id": 1})) as rpc:
        with pytest.raises(RpcError, match="missing result"):
            rpc.get_balance("Pubkey")


def test_non_object_response_is_raised() -> None:
    with rpc_with(lambda request: httpx.Response(200, json=[1])) as rpc:
        with pytest.raises(RpcError, match="expected object"):
            rpc.get_balance("Pubkey")


def test_http_and_json_errors_are_wrapped() -> None:
    with rpc_with(lambda request: httpx.Response(500, text="boom")) as rpc:
        with pytest.raises(RpcError, match="failed"):
            rpc.get_balance("Pubkey")
    with rpc_with(lambda request: httpx.Response(200, text="not json")) as rpc:
        with pytest.raises(RpcError, match="invalid JSON"):
            rpc.get_balance("Pubkey")


def test_request_ids_increment() -> None:
    ids: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        ids.append(json.loads(request.content)["id"])
        return result({"value": 1})

    with rpc_with(handler) as rpc:
        rpc.get_balance("Pubkey")
        rpc.get_balance("Pubkey")
    assert ids == [1, 2]


def test_owned_client_is_closed() -> None:
    rpc = SolanaRpc(URL)
    rpc.close()
    assert rpc._client.is_closed is True


def test_injected_client_is_not_closed_by_the_wrapper() -> None:
    http_client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    SolanaRpc(URL, client=http_client).close()
    assert http_client.is_closed is False
    http_client.close()
