from __future__ import annotations

import pytest

from memecoin_bot.config import (
    DEFAULT_JUPITER_BASE_URL,
    LAMPORTS_PER_SOL,
    Config,
    ConfigError,
    lamports_to_sol,
    load_config,
    sol_to_lamports,
)


def test_defaults_are_free_and_dry() -> None:
    config = Config()
    assert config.dry_run is True
    assert config.jupiter_base_url == DEFAULT_JUPITER_BASE_URL


def test_lamport_conversions_round_trip() -> None:
    assert sol_to_lamports(1.0) == LAMPORTS_PER_SOL
    assert sol_to_lamports(0.05) == 50_000_000
    assert lamports_to_sol(50_000_000) == 0.05
    assert sol_to_lamports(1e-12) == 0


def test_derived_lamport_properties() -> None:
    config = Config(trade_size_sol=0.05, max_position_sol=0.2)
    assert config.trade_size_lamports == 50_000_000
    assert config.max_position_lamports == 200_000_000


@pytest.mark.parametrize(
    "kwargs",
    [
        {"trade_size_sol": 0},
        {"trade_size_sol": -1},
        {"trade_size_sol": 1, "max_position_sol": 0.5},
        {"slippage_bps": 0},
        {"slippage_bps": 10_001},
        {"max_priority_fee_lamports": -1},
        {"priority_fee_percentile": 101},
        {"priority_fee_percentile": -1},
        {"take_profit_pct": 0},
        {"stop_loss_pct": 0},
        {"stop_loss_pct": 1},
        {"poll_interval_seconds": 0},
        {"dry_run": False},
    ],
)
def test_invalid_configs_raise(kwargs: dict[str, object]) -> None:
    with pytest.raises(ConfigError):
        Config(**kwargs)  # type: ignore[arg-type]


def test_live_config_requires_private_key() -> None:
    config = Config(dry_run=False, private_key="abc")
    assert config.private_key == "abc"
    assert "abc" not in repr(config)


def test_load_config_uses_defaults_for_empty_env() -> None:
    config = load_config({})
    assert config == Config()


def test_load_config_reads_every_field() -> None:
    config = load_config(
        {
            "RPC_URL": "https://rpc.example",
            "JUPITER_BASE_URL": "https://jup.example",
            "BASE_MINT": "Base111",
            "TRADE_SIZE_SOL": "0.2",
            "MAX_POSITION_SOL": "1.5",
            "SLIPPAGE_BPS": "250",
            "MAX_PRIORITY_FEE_LAMPORTS": "1234",
            "PRIORITY_FEE_PERCENTILE": "75",
            "TAKE_PROFIT_PCT": "0.4",
            "STOP_LOSS_PCT": "0.15",
            "POLL_INTERVAL_SECONDS": "3",
            "DRY_RUN": "false",
            "PRIVATE_KEY": "secret",
        }
    )
    assert config.rpc_url == "https://rpc.example"
    assert config.jupiter_base_url == "https://jup.example"
    assert config.base_mint == "Base111"
    assert config.trade_size_sol == 0.2
    assert config.max_position_sol == 1.5
    assert config.slippage_bps == 250
    assert config.max_priority_fee_lamports == 1234
    assert config.priority_fee_percentile == 75
    assert config.take_profit_pct == 0.4
    assert config.stop_loss_pct == 0.15
    assert config.poll_interval_seconds == 3
    assert config.dry_run is False
    assert config.private_key == "secret"


@pytest.mark.parametrize("raw", ["1", "true", "TRUE", "yes", "y", "on"])
def test_truthy_dry_run_values(raw: str) -> None:
    assert load_config({"DRY_RUN": raw}).dry_run is True


@pytest.mark.parametrize("raw", ["0", "false", "No", "n", "off"])
def test_falsey_dry_run_values(raw: str) -> None:
    assert load_config({"DRY_RUN": raw, "PRIVATE_KEY": "k"}).dry_run is False


def test_invalid_boolean_raises() -> None:
    with pytest.raises(ConfigError, match="DRY_RUN"):
        load_config({"DRY_RUN": "maybe"})


def test_invalid_number_raises() -> None:
    with pytest.raises(ConfigError, match="TRADE_SIZE_SOL"):
        load_config({"TRADE_SIZE_SOL": "a lot"})


def test_load_config_falls_back_to_os_environ(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRADE_SIZE_SOL", "0.75")
    monkeypatch.setenv("MAX_POSITION_SOL", "0.75")
    monkeypatch.delenv("PRIVATE_KEY", raising=False)
    monkeypatch.delenv("DRY_RUN", raising=False)
    assert load_config().trade_size_sol == 0.75
