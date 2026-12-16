"""Envelope encryption for user BYOK credentials (Fase 6).

Kunci enkripsi enkiri (KEK) dibaca dari env `ASTERIA_MASTER_KEY` (base64 32 byte).
Tiap kunci milik user dienkripsi dengan kunci enkripsi data (DEK) acak, dan DEK itu
sendiri dienkripsi dengan KEK. Nol plaintext kunci yang tersimpan di database atau log.
"""

from __future__ import annotations

import base64
import os
from dataclasses import dataclass
from typing import Optional

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_MASTER_KEY_ENV = "ASTERIA_MASTER_KEY"
_NONCE_BYTES = 12


@dataclass
class EnvelopeCiphertext:
    """Hasil enkripsi siap disimpan (semua dalam base64, nol plaintext)."""

    encrypted_key_ciphertext: str  # base64(nonce + AESGCM(secret, DEK))
    encrypted_dek: str             # base64(nonce + AESGCM(DEK, KEK))
    key_hint_last4: str            # 4 karakter akhir kunci asli (untuk UI hint)


class EnvelopeEncryption:
    """Envelope encryption lapisan ganda: KEK -> DEK -> secret pengguna."""

    def __init__(self, master_key: Optional[bytes] = None) -> None:
        if master_key is not None:
            self._kek = master_key
        else:
            raw = os.getenv(_MASTER_KEY_ENV)
            if raw:
                try:
                    self._kek = base64.b64decode(raw)
                except (ValueError, Exception):  # keep module importable on bad env
                    self._kek = os.urandom(32)
            else:
                # Dev-only fallback: never use in production without an explicit KEK.
                self._kek = os.urandom(32)
        if len(self._kek) != 32:
            raise ValueError("ASTERIA_MASTER_KEY must decode to exactly 32 bytes (AES-256).")
        self._aesgcm = AESGCM(self._kek)

    @classmethod
    def from_env(cls) -> "EnvelopeEncryption":
        return cls()

    def _encode(self, nonce: bytes, payload: bytes) -> str:
        # AESGCM.encrypt returns ciphertext || tag (16 bytes) already concatenated.
        return base64.b64encode(nonce + payload).decode("ascii")

    def _decode(self, value: str) -> tuple[bytes, bytes]:
        raw = base64.b64decode(value)
        if len(raw) < _NONCE_BYTES + 16:
            raise ValueError("Ciphertext too short to contain nonce + GCM tag.")
        return raw[:_NONCE_BYTES], raw[_NONCE_BYTES:]

    def encrypt_secret(self, secret: str) -> EnvelopeCiphertext:
        if not secret:
            raise ValueError("secret must be non-empty")
        plaintext = secret.encode("utf-8")
        dek = os.urandom(32)
        dek_aesgcm = AESGCM(dek)
        key_nonce = os.urandom(_NONCE_BYTES)
        encrypted_key = self._encode(
            key_nonce, dek_aesgcm.encrypt(key_nonce, plaintext, None)
        )
        dek_nonce = os.urandom(_NONCE_BYTES)
        encrypted_dek = self._encode(
            dek_nonce, self._aesgcm.encrypt(dek_nonce, dek, None)
        )
        return EnvelopeCiphertext(
            encrypted_key_ciphertext=encrypted_key,
            encrypted_dek=encrypted_dek,
            key_hint_last4=secret[-4:] if len(secret) >= 4 else secret,
        )

    def decrypt_secret(
        self, encrypted_key_ciphertext: str, encrypted_dek: str
    ) -> str:
        nonce, dek_ciphertext = self._decode(encrypted_dek)
        dek = self._aesgcm.decrypt(nonce, dek_ciphertext, None)
        dek_aesgcm = AESGCM(dek)
        nonce2, key_ciphertext = self._decode(encrypted_key_ciphertext)
        plaintext = dek_aesgcm.decrypt(nonce2, key_ciphertext, None)
        return plaintext.decode("utf-8")


def require_master_key() -> bytes:
    """Return the master KEK bytes, raising a clear error if misconfigured for production."""
    raw = os.getenv(_MASTER_KEY_ENV)
    if not raw:
        raise RuntimeError(
            f"Environment variable {_MASTER_KEY_ENV} (base64 32-byte AES-256 KEK) is not set."
        )
    try:
        key = base64.b64decode(raw)
    except (ValueError, Exception) as exc:
        raise RuntimeError(f"{_MASTER_KEY_ENV} must be base64-encoded 32 bytes: {exc}") from exc
    if len(key) != 32:
        raise RuntimeError(f"{_MASTER_KEY_ENV} must decode to exactly 32 bytes.")
    return key


__all__ = [
    "EnvelopeCiphertext",
    "EnvelopeEncryption",
    "require_master_key",
    "_MASTER_KEY_ENV",
]
