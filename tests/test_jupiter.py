from __future__ import annotations

from typing import Any

import httpx
import pytest

from memecoin_bot.jupiter import (
    PRICE_PATH,
    QUOTE_PATH,
    SWAP_PATH,
    JupiterClient,
    JupiterError,
    parse_quote,
)

BASE_URL = "https://jup.test"

QUOTE_PAYLOAD: dict[str, Any] = {
    "inputMint": "So11111111111111111111111111111111111111112",
    "outputMint": "MEME",
    "inAmount": "50000000",
    "outAmount": "123456789",
    "otherAmountThreshold": "120000000",
    "slippageBps": 100,
    "priceImpactPct": "0.0123",
    "routePlan": [
        {"swapInfo": {"label": "Raydium"}},
        {"swapInfo": {"label": "Orca"}},
        {"swapInfo": {}},
        "junk",
    ],
}


def client_with(handler: Any) -> JupiterClient:
    transport = httpx.MockTransport(handler)
    return JupiterClient(BASE_URL, client=httpx.Client(transport=transport))


def test_parse_quote_normalizes_fields() -> None:
    quote = parse_quote(QUOTE_PAYLOAD)
    assert quote.in_amount == 50_000_000
    assert quote.out_amount == 123_456_789
    assert quote.other_amount_threshold == 120_000_000
    assert quote.price_impact_bps == 123
    assert quote.route_labels == ("Raydium", "Orca")
    assert quote.price == pytest.approx(123_456_789 / 50_000_000)


def test_parse_quote_defaults_missing_optional_fields() -> None:
    quote = parse_quote({"inputMint": "A", "outputMint": "B", "inAmount": "1", "outAmount": "2"})
    assert quote.other_amount_threshold == 2
    assert quote.price_impact_bps == 0
    assert quote.slippage_bps == 0
    assert quote.route_labels == ()


def test_parse_quote_uses_absolute_price_impact() -> None:
    payload = dict(QUOTE_PAYLOAD, priceImpactPct="-0.02")
    assert parse_quote(payload).price_impact_bps == 200


def test_parse_quote_surfaces_api_error() -> None:
    with pytest.raises(JupiterError, match="no route"):
        parse_quote({"error": "no route"})


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"inputMint": "A", "outputMint": "B", "inAmount": "x", "outAmount": "1"},
        {"inputMint": "A", "outputMint": "B", "inAmount": "1"},
    ],
)
def test_parse_quote_rejects_malformed_payloads(payload: dict[str, Any]) -> None:
    with pytest.raises(JupiterError, match="malformed"):
        parse_quote(payload)


def test_parse_quote_rejects_zero_output() -> None:
    payload = dict(QUOTE_PAYLOAD, outAmount="0")
    with pytest.raises(JupiterError, match="non-positive"):
        parse_quote(payload)


def test_quote_price_rejects_zero_input() -> None:
    quote = parse_quote(dict(QUOTE_PAYLOAD, inAmount="0"))
    with pytest.raises(JupiterError, match="zero input"):
        _ = quote.price


def test_get_quote_sends_free_low_fee_params() -> None:
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == QUOTE_PATH
        seen.update(dict(request.url.params))
        return httpx.Response(200, json=QUOTE_PAYLOAD)

    with client_with(handler) as jupiter:
        quote = jupiter.get_quote("SOL", "MEME", 50_000_000, slippage_bps=150)

    assert quote.out_amount == 123_456_789
    assert seen["platformFeeBps"] == "0"
    assert seen["slippageBps"] == "150"
    assert seen["restrictIntermediateTokens"] == "true"
    assert seen["onlyDirectRoutes"] == "false"
    assert seen["amount"] == "50000000"


def test_get_quote_can_restrict_to_direct_routes() -> None:
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(dict(request.url.params))
        return httpx.Response(200, json=QUOTE_PAYLOAD)

    with client_with(handler) as jupiter:
        jupiter.get_quote("SOL", "MEME", 1, only_direct_routes=True)
    assert seen["onlyDirectRoutes"] == "true"


def test_get_quote_rejects_non_positive_amount() -> None:
    with (
        client_with(lambda request: httpx.Response(200, json={})) as jupiter,
        pytest.raises(ValueError),
    ):
        jupiter.get_quote("SOL", "MEME", 0)


def test_http_error_becomes_jupiter_error() -> None:
    with client_with(lambda request: httpx.Response(429, text="slow down")) as jupiter:
        with pytest.raises(JupiterError, match="failed"):
            jupiter.get_quote("SOL", "MEME", 1)


def test_invalid_json_becomes_jupiter_error() -> None:
    with client_with(lambda request: httpx.Response(200, text="<html>")) as jupiter:
        with pytest.raises(JupiterError, match="invalid JSON"):
            jupiter.get_quote("SOL", "MEME", 1)


def test_non_object_json_becomes_jupiter_error() -> None:
    with client_with(lambda request: httpx.Response(200, json=[1, 2])) as jupiter:
        with pytest.raises(JupiterError, match="expected object"):
            jupiter.get_quote("SOL", "MEME", 1)


def test_build_swap_transaction_pins_compute_unit_price() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == SWAP_PATH
        import json

        captured.update(json.loads(request.content))
        return httpx.Response(200, json={"swapTransaction": "b64tx"})

    quote = parse_quote(QUOTE_PAYLOAD)
    with client_with(handler) as jupiter:
        encoded = jupiter.build_swap_transaction(
            quote, "PubKey", compute_unit_price_micro_lamports=1_234
        )

    assert encoded == "b64tx"
    assert captured["computeUnitPriceMicroLamports"] == 1_234
    assert captured["dynamicComputeUnitLimit"] is True
    assert captured["wrapAndUnwrapSol"] is True
    assert "prioritizationFeeLamports" not in captured


def test_build_swap_transaction_falls_back_to_capped_estimate() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        captured.update(json.loads(request.content))
        return httpx.Response(200, json={"swapTransaction": "b64tx"})

    with client_with(handler) as jupiter:
        jupiter.build_swap_transaction(
            parse_quote(QUOTE_PAYLOAD), "PubKey", max_priority_fee_lamports=20_000
        )

    assert captured["prioritizationFeeLamports"] == {
        "priorityLevelWithMaxLamports": {"priorityLevel": "medium", "maxLamports": 20_000}
    }


def test_build_swap_transaction_rejects_negative_fee() -> None:
    with client_with(lambda request: httpx.Response(200, json={})) as jupiter:
        with pytest.raises(ValueError):
            jupiter.build_swap_transaction(
                parse_quote(QUOTE_PAYLOAD), "PubKey", compute_unit_price_micro_lamports=-1
            )


def test_build_swap_transaction_requires_transaction_in_response() -> None:
    with client_with(lambda request: httpx.Response(200, json={})) as jupiter:
        with pytest.raises(JupiterError, match="missing swapTransaction"):
            jupiter.build_swap_transaction(parse_quote(QUOTE_PAYLOAD), "PubKey")


def test_get_price_reads_usd_price() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == PRICE_PATH
        assert request.url.params["ids"] == "MEME"
        return httpx.Response(200, json={"MEME": {"usdPrice": 0.00042}})

    with client_with(handler) as jupiter:
        assert jupiter.get_price("MEME") == pytest.approx(0.00042)


def test_get_price_errors_when_missing() -> None:
    with client_with(lambda request: httpx.Response(200, json={})) as jupiter:
        with pytest.raises(JupiterError, match="no price"):
            jupiter.get_price("MEME")


def test_base_url_trailing_slash_is_normalized() -> None:
    assert JupiterClient("https://jup.test/").base_url == "https://jup.test"


def test_owned_client_is_closed() -> None:
    jupiter = JupiterClient(BASE_URL)
    jupiter.close()
    assert jupiter._client.is_closed is True


def test_injected_client_is_not_closed_by_the_wrapper() -> None:
    http_client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    jupiter = JupiterClient(BASE_URL, client=http_client)
    jupiter.close()
    assert http_client.is_closed is False
    http_client.close()
