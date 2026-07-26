"""Keypair loading and transaction signing.

Secrets are only ever read from the environment or a local file; nothing is
logged, and ``Wallet.__repr__`` exposes the public key only.
"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path

import base58
from solders.keypair import Keypair
from solders.transaction import VersionedTransaction


class WalletError(ValueError):
    """Raised when a secret key cannot be interpreted."""


def keypair_from_secret(secret: str) -> Keypair:
    """Build a keypair from a base58 string or a JSON byte array.

    Both formats are accepted because Phantom exports base58 while the Solana
    CLI writes ``[12, 34, ...]``.
    """
    secret = secret.strip()
    if not secret:
        raise WalletError("secret key is empty")
    if secret.startswith("["):
        try:
            raw = bytes(json.loads(secret))
        except (ValueError, TypeError) as exc:
            raise WalletError("secret key is not a valid JSON byte array") from exc
    else:
        try:
            raw = base58.b58decode(secret)
        except ValueError as exc:
            raise WalletError("secret key is not valid base58") from exc
    if len(raw) not in (32, 64):
        raise WalletError(f"secret key must be 32 or 64 bytes, got {len(raw)}")
    try:
        return Keypair.from_seed(raw) if len(raw) == 32 else Keypair.from_bytes(raw)
    except Exception as exc:  # solders raises bare exceptions for bad curve points
        raise WalletError(f"secret key rejected by solders: {exc}") from exc


def keypair_from_file(path: str | Path) -> Keypair:
    """Load a Solana CLI style keypair file."""
    file_path = Path(path)
    if not file_path.is_file():
        raise WalletError(f"keypair file not found: {file_path}")
    return keypair_from_secret(file_path.read_text(encoding="utf-8"))


class Wallet:
    """A signing wallet."""

    def __init__(self, keypair: Keypair) -> None:
        self._keypair = keypair

    @classmethod
    def from_secret(cls, secret: str) -> Wallet:
        return cls(keypair_from_secret(secret))

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None, key: str = "PRIVATE_KEY") -> Wallet:
        env = dict(os.environ) if env is None else env
        secret = env.get(key)
        if not secret:
            raise WalletError(f"{key} is not set")
        return cls.from_secret(secret)

    @property
    def public_key(self) -> str:
        return str(self._keypair.pubkey())

    def sign_base64_transaction(self, encoded: str) -> str:
        """Sign a base64 unsigned versioned transaction and re-encode it."""
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (ValueError, TypeError) as exc:
            raise WalletError("transaction is not valid base64") from exc
        try:
            unsigned = VersionedTransaction.from_bytes(raw)
        except Exception as exc:
            raise WalletError(f"transaction could not be decoded: {exc}") from exc
        signed = VersionedTransaction(unsigned.message, [self._keypair])
        return base64.b64encode(bytes(signed)).decode("ascii")

    def __repr__(self) -> str:
        return f"Wallet(public_key={self.public_key})"
