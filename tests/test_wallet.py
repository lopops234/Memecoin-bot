from __future__ import annotations

import base64
import json
from pathlib import Path

import base58
import pytest
from solders.hash import Hash
from solders.keypair import Keypair
from solders.message import MessageV0
from solders.signature import Signature
from solders.system_program import TransferParams, transfer
from solders.transaction import VersionedTransaction

from memecoin_bot.wallet import Wallet, WalletError, keypair_from_file, keypair_from_secret


@pytest.fixture
def keypair() -> Keypair:
    return Keypair.from_seed(bytes(range(32)))


def unsigned_transaction(keypair: Keypair) -> str:
    instruction = transfer(
        TransferParams(from_pubkey=keypair.pubkey(), to_pubkey=keypair.pubkey(), lamports=1)
    )
    message = MessageV0.try_compile(keypair.pubkey(), [instruction], [], Hash.default())
    transaction = VersionedTransaction.populate(message, [Signature.default()])
    return base64.b64encode(bytes(transaction)).decode("ascii")


def test_keypair_from_base58_secret(keypair: Keypair) -> None:
    loaded = keypair_from_secret(base58.b58encode(bytes(keypair)).decode())
    assert loaded.pubkey() == keypair.pubkey()


def test_keypair_from_json_array_secret(keypair: Keypair) -> None:
    loaded = keypair_from_secret(json.dumps(list(bytes(keypair))))
    assert loaded.pubkey() == keypair.pubkey()


def test_keypair_from_32_byte_seed(keypair: Keypair) -> None:
    loaded = keypair_from_secret(base58.b58encode(bytes(keypair)[:32]).decode())
    assert loaded.pubkey() == keypair.pubkey()


def test_secret_is_stripped_of_whitespace(keypair: Keypair) -> None:
    secret = f"  {base58.b58encode(bytes(keypair)).decode()}\n"
    assert keypair_from_secret(secret).pubkey() == keypair.pubkey()


@pytest.mark.parametrize("secret", ["", "   ", "\n"])
def test_empty_secret_is_rejected(secret: str) -> None:
    with pytest.raises(WalletError, match="empty"):
        keypair_from_secret(secret)


def test_invalid_json_array_is_rejected() -> None:
    with pytest.raises(WalletError, match="JSON byte array"):
        keypair_from_secret("[1, 2, oops]")


def test_invalid_base58_is_rejected() -> None:
    with pytest.raises(WalletError, match="base58"):
        keypair_from_secret("0OIl-not-base58")


def test_wrong_length_secret_is_rejected() -> None:
    with pytest.raises(WalletError, match="32 or 64 bytes"):
        keypair_from_secret(base58.b58encode(b"short").decode())


def test_mismatched_64_byte_secret_is_rejected() -> None:
    with pytest.raises(WalletError, match="rejected by solders"):
        keypair_from_secret(base58.b58encode(bytes(range(64))).decode())


def test_keypair_from_file(tmp_path: Path, keypair: Keypair) -> None:
    path = tmp_path / "id.json"
    path.write_text(json.dumps(list(bytes(keypair))), encoding="utf-8")
    assert keypair_from_file(path).pubkey() == keypair.pubkey()


def test_keypair_from_missing_file(tmp_path: Path) -> None:
    with pytest.raises(WalletError, match="not found"):
        keypair_from_file(tmp_path / "nope.json")


def test_wallet_from_env(keypair: Keypair) -> None:
    secret = base58.b58encode(bytes(keypair)).decode()
    wallet = Wallet.from_env({"PRIVATE_KEY": secret})
    assert wallet.public_key == str(keypair.pubkey())


def test_wallet_from_env_requires_the_variable() -> None:
    with pytest.raises(WalletError, match="PRIVATE_KEY"):
        Wallet.from_env({})


def test_wallet_from_env_falls_back_to_os_environ(
    monkeypatch: pytest.MonkeyPatch, keypair: Keypair
) -> None:
    monkeypatch.setenv("PRIVATE_KEY", base58.b58encode(bytes(keypair)).decode())
    assert Wallet.from_env().public_key == str(keypair.pubkey())


def test_repr_exposes_only_the_public_key(keypair: Keypair) -> None:
    wallet = Wallet(keypair)
    rendered = repr(wallet)
    assert wallet.public_key in rendered
    assert base58.b58encode(bytes(keypair)).decode() not in rendered


def test_sign_base64_transaction_produces_a_valid_signature(keypair: Keypair) -> None:
    wallet = Wallet(keypair)
    signed = wallet.sign_base64_transaction(unsigned_transaction(keypair))
    transaction = VersionedTransaction.from_bytes(base64.b64decode(signed))
    assert transaction.signatures[0] != Signature.default()
    assert transaction.verify_with_results() == [True]


def test_sign_rejects_non_base64(keypair: Keypair) -> None:
    with pytest.raises(WalletError, match="base64"):
        Wallet(keypair).sign_base64_transaction("!!!not base64!!!")


def test_sign_rejects_undecodable_transaction(keypair: Keypair) -> None:
    with pytest.raises(WalletError, match="could not be decoded"):
        Wallet(keypair).sign_base64_transaction(base64.b64encode(b"nonsense").decode())
