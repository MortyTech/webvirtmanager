"""
Password hashing for auth mode = local (stdlib scrypt, no extra dependency).

Hash format (one line, safe to paste into config.ini):
    scrypt$<n>$<r>$<p>$<salt b64>$<hash b64>
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

_N, _R, _P = 2 ** 15, 8, 1
_DKLEN = 32
_MAXMEM = 64 * 1024 * 1024


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def _parse(h: str):
    parts = h.strip().split("$")
    if len(parts) != 6 or parts[0] != "scrypt":
        raise ValueError("not a scrypt hash")
    n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
    salt = base64.b64decode(parts[4], validate=True)
    digest = base64.b64decode(parts[5], validate=True)
    if n < 2 ** 14 or n & (n - 1) or r < 1 or p < 1 or len(salt) < 16 or not digest:
        raise ValueError("weak or malformed scrypt parameters")
    return n, r, p, salt, digest


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=_N, r=_R, p=_P, dklen=_DKLEN, maxmem=_MAXMEM
    )
    return f"scrypt${_N}${_R}${_P}${_b64(salt)}${_b64(digest)}"


def is_valid_hash(h: str) -> bool:
    try:
        _parse(h)
        return True
    except Exception:
        return False


def verify_password(password: str, h: str) -> bool:
    try:
        n, r, p, salt, digest = _parse(h)
        cand = hashlib.scrypt(
            password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=len(digest), maxmem=_MAXMEM
        )
    except Exception:
        return False
    return hmac.compare_digest(cand, digest)
