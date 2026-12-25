"""AES-256-GCM encryption for per-user secrets.

Stored encrypted at rest in the ``user_secrets`` table. The master key is
derived from ``OMAKASE_PLUS_MASTER_KEY`` via HKDF-SHA256.

A server started with a different master key finds rows it cannot open. Those raise
``SecretUnreadable``, which is deliberately not the same answer as "nothing saved":
code that took it for a missing value would overwrite, delete or give up on data that
is still good once the right key is back. ``omakase.plus.master_key`` explains it to
people.
"""

from __future__ import annotations

import base64
import os
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

WRONG_KEY = (
    "Some saved settings cannot be read with this server's master key "
    "(OMAKASE_PLUS_MASTER_KEY). Nothing was changed or deleted. Start the server with the "
    "original key again, or clear the unreadable settings in Settings > Connections."
)
NO_KEY = (
    "This server was started without its master key (OMAKASE_PLUS_MASTER_KEY), so its saved "
    "settings cannot be read. Nothing was changed or deleted. Start the server with the original "
    "key again."
)


class SecretUnreadable(InvalidTag):
    """A value is saved, but the current master key cannot open it.

    Not a ``ValueError``, so the many handlers for bad input never mistake it for one.
    The text names no value and is safe to show or log.
    """

    def __init__(self, message: str = "") -> None:
        super().__init__(message or (WRONG_KEY if master_key_configured() else NO_KEY))


class MasterKeyMissing(RuntimeError):
    """Production refuses to encrypt with a throwaway key. The text is safe to show."""


def master_key_configured() -> bool:
    """Whether the operator set a master key at all, matching or not."""
    return bool(os.getenv("OMAKASE_PLUS_MASTER_KEY", ""))


def _derive_key() -> bytes:
    """Derive a 32-byte AES-256 key from the master env var via HKDF."""
    raw = os.getenv("OMAKASE_PLUS_MASTER_KEY", "")
    if not raw:
        if os.getenv("OMAKASE_ENV", "").strip().lower() == "production":
            raise MasterKeyMissing(
                "This server was started without its master key (OMAKASE_PLUS_MASTER_KEY), so it "
                "cannot encrypt private settings. Nothing was saved. Start the server with the key."
            )
        return secrets.token_bytes(32)  # dev fallback — never in production
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=b"omakase-plus-secrets",
    ).derive(raw.encode())


_KEY: bytes | None = None


def _get_key() -> bytes:
    global _KEY
    if _KEY is None:
        _KEY = _derive_key()
    return _KEY


def encrypt(plaintext: str) -> str:
    """Encrypt a string with AES-256-GCM.

    Returns a base64-encoded blob containing the nonce + ciphertext.
    """
    key = _get_key()
    nonce = os.urandom(12)
    aesgcm = AESGCM(key)
    ciphertext = aesgcm.encrypt(nonce, plaintext.encode(), None)
    packed = nonce + ciphertext
    return base64.b64encode(packed).decode()


def decrypt(blob: str) -> str:
    """Decrypt a base64-encoded AES-256-GCM blob.

    Raises ``ValueError`` if the blob is malformed and ``SecretUnreadable`` if the
    master key is not the one that encrypted it, or is missing.
    """
    packed = base64.b64decode(blob)
    nonce, ciphertext = packed[:12], packed[12:]
    try:
        plaintext = AESGCM(_get_key()).decrypt(nonce, ciphertext, None)
    except (InvalidTag, MasterKeyMissing):
        raise SecretUnreadable() from None
    return plaintext.decode()


def store_secret(db, user_id: int, key_name: str, plaintext: str) -> None:
    """Store (or update) an encrypted secret for a user.

    Upserts: replaces the existing row for the same (user_id, key_name).
    """
    encrypted = encrypt(plaintext)
    db.execute(
        """INSERT INTO user_secrets (user_id, key_name, encrypted_value)
           VALUES (?, ?, ?)
           ON CONFLICT(user_id, key_name) DO UPDATE SET
               encrypted_value = excluded.encrypted_value,
               created_at = datetime('now')""",
        (user_id, key_name, encrypted),
    )
    db.commit()


def read_secret(db, user_id: int, key_name: str) -> str | None:
    """Read and decrypt a stored secret. Returns ``None`` if not found.

    Raises ``SecretUnreadable`` when a value is saved but cannot be opened, so that no
    caller can save over it, delete it or act as if the account never had it.
    """
    row = db.execute(
        "SELECT encrypted_value FROM user_secrets WHERE user_id = ? AND key_name = ?",
        (user_id, key_name),
    ).fetchone()
    if row is None:
        return None
    try:
        return decrypt(row["encrypted_value"])
    except (ValueError, base64.binascii.Error):
        return None


def read_secret_for_display(db, user_id: int, key_name: str) -> str | None:
    """Read a secret for a page that only shows something: unreadable looks like missing.

    Code that saves, deletes, sends or schedules based on the answer needs
    ``read_secret``. The page itself carries the notice from ``omakase.plus.master_key``.
    """
    try:
        return read_secret(db, user_id, key_name)
    except SecretUnreadable:
        return None


def unreadable_secrets(db, user_id: int) -> tuple[str, ...]:
    """Names of this account's saved values that the current master key cannot open."""
    names = []
    for row in db.execute(
        "SELECT key_name, encrypted_value FROM user_secrets WHERE user_id = ? ORDER BY key_name",
        (user_id,),
    ).fetchall():
        try:
            decrypt(row["encrypted_value"])
        except SecretUnreadable:
            names.append(row["key_name"])
        except ValueError:
            continue
    return tuple(names)


def secret_is_unreadable(db, user_id: int, key_name: str) -> bool:
    """Whether this one value is saved and cannot be opened."""
    try:
        read_secret(db, user_id, key_name)
    except SecretUnreadable:
        return True
    return False


def delete_blanked_secret(db, user_id: int, key_name: str) -> bool:
    """Delete a value because its form field was emptied. Returns whether there was one.

    The field is also empty when the saved value could not be shown; that one stays.
    """
    try:
        had_value = bool(read_secret(db, user_id, key_name))
    except SecretUnreadable:
        return False
    delete_secret(db, user_id, key_name)
    return had_value


def delete_secret(db, user_id: int, key_name: str) -> None:
    """Delete a stored secret."""
    db.execute(
        "DELETE FROM user_secrets WHERE user_id = ? AND key_name = ?",
        (user_id, key_name),
    )
    db.commit()
