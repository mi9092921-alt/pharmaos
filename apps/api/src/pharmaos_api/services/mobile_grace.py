"""The 60-second grace token (plan §5.5, encryption contract §5.6).

A refresh resend inside the window returns the *same* successor token, so a
phone whose T2 response arrives after a T3 response is not left holding a dead
token. That means the successor refresh token has to be readable for exactly
those 60 seconds — hashed-only is what broke the promise in 5.4.

So the token is stored encrypted, never plaintext, and the key is derived per
session and per family, so a row copied to another session does not decrypt.

Blob layout: ``v1 || key_id(1) || nonce(12) || ciphertext+tag``.
DEK = HKDF-SHA256(KEK, salt="pharmaos/grace/v1", info=session_id|family_id, 32).
AAD = session_id|family_id|user_id|device_id.

Failure to decrypt is a server fault (lost KEK, unavailable keystore, retired
key), not client reuse: the caller answers E-MOB-001 and logs
`grace_decrypt_fail` — it must not kill the session family for it.
"""

import secrets

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from pharmaos_api.security import keystore

_VERSION = b"v1"
_KEY_ID = 1
_SALT = b"pharmaos/grace/v1"
_NONCE_BYTES = 12
_TAG_BYTES = 16


class GraceTokenUnreadableError(Exception):
    """The stored blob cannot be read with the keys this process has."""


def _dek(session_id: object, family_id: object) -> bytes:
    info = f"{session_id}|{family_id}".encode()
    hkdf = HKDF(algorithm=hashes.SHA256(), length=32, salt=_SALT, info=info)
    return hkdf.derive(keystore.ensure_encryption_key())


def _aad(session_id: object, family_id: object, user_id: object, device_id: object) -> bytes:
    return f"{session_id}|{family_id}|{user_id}|{device_id}".encode()


def seal(
    token: str,
    *,
    session_id: object,
    family_id: object,
    user_id: object,
    device_id: object,
) -> bytes:
    nonce = secrets.token_bytes(_NONCE_BYTES)
    ciphertext = AESGCM(_dek(session_id, family_id)).encrypt(
        nonce, token.encode(), _aad(session_id, family_id, user_id, device_id)
    )
    return _VERSION + bytes([_KEY_ID]) + nonce + ciphertext


def open_sealed(
    blob: bytes,
    *,
    session_id: object,
    family_id: object,
    user_id: object,
    device_id: object,
) -> str:
    head = len(_VERSION) + 1 + _NONCE_BYTES
    if len(blob) < head + _TAG_BYTES or blob[: len(_VERSION)] != _VERSION:
        raise GraceTokenUnreadableError("unknown grace blob version or truncated row")
    key_id = blob[len(_VERSION)]
    if key_id != _KEY_ID:
        raise GraceTokenUnreadableError(f"grace blob written with retired key id {key_id}")
    nonce = blob[len(_VERSION) + 1 : head]
    ciphertext = blob[head:]
    try:
        plaintext = AESGCM(_dek(session_id, family_id)).decrypt(
            nonce, ciphertext, _aad(session_id, family_id, user_id, device_id)
        )
    except Exception as exc:  # InvalidTag, wrong key, moved row
        raise GraceTokenUnreadableError(str(exc)) from None
    return plaintext.decode()
