"""Configuration loading and validation.

Every default here is chosen so the bot stays free to run and pays the smallest
fee that still lands a transaction:

* ``JUPITER_BASE_URL`` defaults to Jupiter's free public endpoint (no API key).
* ``RPC_URL`` defaults to the public mainnet RPC (rate limited but free).
* ``platform_fee_bps`` is always 0 -- the bot never adds a referral fee.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field

WRAPPED_SOL_MINT = "So11111111111111111111111111111111111111112"
LAMPORTS_PER_SOL = 1_000_000_000

DEFAULT_JUPITER_BASE_URL = "https://lite-api.jup.ag"
DEFAULT_RPC_URL = "https://api.mainnet-beta.solana.com"


class ConfigError(ValueError):
    """Raised when the environment holds an unusable configuration."""


@dataclass(frozen=True)
class Config:
    """Runtime settings for a bot process."""

    rpc_url: str = DEFAULT_RPC_URL
    jupiter_base_url: str = DEFAULT_JUPITER_BASE_URL
    base_mint: str = WRAPPED_SOL_MINT
    trade_size_sol: float = 0.05
    max_position_sol: float = 0.25
    slippage_bps: int = 100
    max_priority_fee_lamports: int = 20_000
    priority_fee_percentile: int = 50
    take_profit_pct: float = 0.5
    stop_loss_pct: float = 0.2
    poll_interval_seconds: float = 15.0
    dry_run: bool = True
    private_key: str | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if self.trade_size_sol <= 0:
            raise ConfigError("trade_size_sol must be positive")
        if self.max_position_sol < self.trade_size_sol:
            raise ConfigError("max_position_sol must be >= trade_size_sol")
        if not 0 < self.slippage_bps <= 10_000:
            raise ConfigError("slippage_bps must be in (0, 10000]")
        if self.max_priority_fee_lamports < 0:
            raise ConfigError("max_priority_fee_lamports must not be negative")
        if not 0 <= self.priority_fee_percentile <= 100:
            raise ConfigError("priority_fee_percentile must be in [0, 100]")
        if self.take_profit_pct <= 0:
            raise ConfigError("take_profit_pct must be positive")
        if not 0 < self.stop_loss_pct < 1:
            raise ConfigError("stop_loss_pct must be in (0, 1)")
        if self.poll_interval_seconds <= 0:
            raise ConfigError("poll_interval_seconds must be positive")
        if not self.dry_run and not self.private_key:
            raise ConfigError("live trading requires PRIVATE_KEY to be set")

    @property
    def trade_size_lamports(self) -> int:
        return sol_to_lamports(self.trade_size_sol)

    @property
    def max_position_lamports(self) -> int:
        return sol_to_lamports(self.max_position_sol)


def sol_to_lamports(amount_sol: float) -> int:
    """Convert SOL to lamports, truncating sub-lamport dust."""
    return int(amount_sol * LAMPORTS_PER_SOL)


def lamports_to_sol(lamports: int) -> float:
    """Convert lamports to SOL."""
    return lamports / LAMPORTS_PER_SOL


def _get_bool(env: Mapping[str, str], key: str, default: bool) -> bool:
    raw = env.get(key)
    if raw is None or raw == "":
        return default
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "y", "on"}:
        return True
    if normalized in {"0", "false", "no", "n", "off"}:
        return False
    raise ConfigError(f"{key} must be a boolean, got {raw!r}")


def _get_number(
    env: Mapping[str, str], key: str, default: float, cast: type[int] | type[float]
) -> float:
    raw = env.get(key)
    if raw is None or raw == "":
        return default
    try:
        return cast(raw)
    except ValueError as exc:
        raise ConfigError(f"{key} must be a number, got {raw!r}") from exc


def load_config(env: Mapping[str, str] | None = None) -> Config:
    """Build a :class:`Config` from a mapping (``os.environ`` by default)."""
    env = os.environ if env is None else env
    defaults = Config()
    return Config(
        rpc_url=env.get("RPC_URL") or defaults.rpc_url,
        jupiter_base_url=env.get("JUPITER_BASE_URL") or defaults.jupiter_base_url,
        base_mint=env.get("BASE_MINT") or defaults.base_mint,
        trade_size_sol=_get_number(env, "TRADE_SIZE_SOL", defaults.trade_size_sol, float),
        max_position_sol=_get_number(env, "MAX_POSITION_SOL", defaults.max_position_sol, float),
        slippage_bps=int(_get_number(env, "SLIPPAGE_BPS", defaults.slippage_bps, int)),
        max_priority_fee_lamports=int(
            _get_number(env, "MAX_PRIORITY_FEE_LAMPORTS", defaults.max_priority_fee_lamports, int)
        ),
        priority_fee_percentile=int(
            _get_number(env, "PRIORITY_FEE_PERCENTILE", defaults.priority_fee_percentile, int)
        ),
        take_profit_pct=_get_number(env, "TAKE_PROFIT_PCT", defaults.take_profit_pct, float),
        stop_loss_pct=_get_number(env, "STOP_LOSS_PCT", defaults.stop_loss_pct, float),
        poll_interval_seconds=_get_number(
            env, "POLL_INTERVAL_SECONDS", defaults.poll_interval_seconds, float
        ),
        dry_run=_get_bool(env, "DRY_RUN", defaults.dry_run),
        private_key=env.get("PRIVATE_KEY") or None,
    )
