from __future__ import annotations

from typing import Any

import pytest

from conftest import MEME, FakeJupiter, make_quote
from memecoin_bot import cli
from memecoin_bot.jupiter import JupiterError


class ContextJupiter(FakeJupiter):
    """FakeJupiter usable as the context manager the CLI expects."""

    def __enter__(self) -> ContextJupiter:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.closed = True


class FakeRpcClient:
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.closed = False

    def get_balance(self, public_key: str) -> int:
        return 1_000_000_000

    def get_recent_prioritization_fees(self, accounts: list[str] | None = None) -> list[int]:
        return [1_000]

    def send_transaction(self, signed_base64: str) -> str:  # pragma: no cover - dry run only
        raise AssertionError("dry runs must not submit transactions")

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def jupiter(monkeypatch: pytest.MonkeyPatch) -> ContextJupiter:
    fake = ContextJupiter()
    monkeypatch.setattr(cli, "JupiterClient", lambda *args, **kwargs: fake)
    monkeypatch.setattr(cli, "SolanaRpc", FakeRpcClient)
    return fake


def test_missing_command_exits_with_usage_error() -> None:
    with pytest.raises(SystemExit) as excinfo:
        cli.main([])
    assert excinfo.value.code == 2


def test_config_command_prints_settings(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["config"], {"TRADE_SIZE_SOL": "0.3", "MAX_POSITION_SOL": "0.6"}) == 0
    out = capsys.readouterr().out
    assert "dry_run:              True" in out
    assert "trade_size_sol:       0.3" in out
    assert "min_swap_fee_sol:     5e-06" in out


def test_invalid_environment_exits_with_usage_error() -> None:
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["config"], {"TRADE_SIZE_SOL": "-1"})
    assert excinfo.value.code == 2


def test_quote_command_prints_the_route(
    jupiter: ContextJupiter, capsys: pytest.CaptureFixture[str]
) -> None:
    jupiter.queue(make_quote(in_amount=50_000_000, out_amount=1_234))
    assert cli.main(["quote", MEME], {}) == 0
    out = capsys.readouterr().out
    assert "in:            0.05 SOL" in out
    assert "out:           1234 raw units" in out
    assert "route:         Raydium" in out


def test_quote_command_reports_jupiter_errors(
    jupiter: ContextJupiter, monkeypatch: pytest.MonkeyPatch
) -> None:
    def explode(*args: Any, **kwargs: Any) -> None:
        raise JupiterError("no route found")

    monkeypatch.setattr(jupiter, "get_quote", explode)
    assert cli.main(["quote", MEME], {}) == 1


def test_run_command_executes_a_bounded_number_of_cycles(
    jupiter: ContextJupiter, monkeypatch: pytest.MonkeyPatch
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(cli.time, "sleep", sleeps.append)
    for out_amount in (1_000_000, 950_000, 900_000):
        jupiter.queue(make_quote(out_amount=out_amount))

    assert cli.main(["run", MEME, "--iterations", "3"], {"POLL_INTERVAL_SECONDS": "0.01"}) == 0
    assert sleeps == [0.01, 0.01]  # no sleep after the final cycle


def test_run_command_logs_executed_trades(
    jupiter: ContextJupiter, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(cli.time, "sleep", lambda _seconds: None)
    for out_amount in (1_000_000, 900_000, 800_000):  # token getting more expensive
        jupiter.queue(make_quote(out_amount=out_amount))

    with caplog.at_level("INFO"):
        assert cli.main(["run", MEME, "--iterations", "3"], {}) == 0

    assert "dry run" in caplog.text
    assert f"buy {MEME}" in caplog.text
    assert "sig=dry-run" in caplog.text


def test_run_command_logs_and_continues_after_a_quote_error(
    jupiter: ContextJupiter, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(cli.time, "sleep", lambda _seconds: None)

    def explode(*args: Any, **kwargs: Any) -> None:
        raise JupiterError("rate limited")

    monkeypatch.setattr(jupiter, "get_quote", explode)
    with caplog.at_level("WARNING"):
        assert cli.main(["run", MEME, "--iterations", "1"], {}) == 0
    assert "rate limited" in caplog.text


def test_run_command_stops_cleanly_on_keyboard_interrupt(
    jupiter: ContextJupiter, monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupt(_seconds: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli.time, "sleep", interrupt)
    jupiter.queue(make_quote())
    assert cli.main(["run", MEME], {}) == 0


def test_run_command_accepts_a_private_key_and_stays_in_dry_run(
    jupiter: ContextJupiter, monkeypatch: pytest.MonkeyPatch
) -> None:
    import base58
    from solders.keypair import Keypair

    monkeypatch.setattr(cli.time, "sleep", lambda _seconds: None)
    secret = base58.b58encode(bytes(Keypair.from_seed(bytes(range(32))))).decode()
    jupiter.queue(make_quote())
    assert cli.main(["-v", "run", MEME, "--iterations", "1"], {"PRIVATE_KEY": secret}) == 0


def test_run_command_reports_a_bad_private_key(jupiter: ContextJupiter) -> None:
    assert cli.main(["run", MEME, "--iterations", "1"], {"PRIVATE_KEY": "nope!"}) == 1


def test_build_parser_exposes_the_documented_commands() -> None:
    parser = cli.build_parser()
    args = parser.parse_args(["run", "A", "B", "--buy-threshold-bps", "900"])
    assert args.mints == ["A", "B"]
    assert args.buy_threshold_bps == 900
    assert args.handler is cli.cmd_run
