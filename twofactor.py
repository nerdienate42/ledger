# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 The Ledger authors
"""Time-based one-time codes (RFC 6238), as shown by authenticator apps, and backup codes."""
import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

STEP, DIGITS, DRIFT = 30, 6, 1  # codes change every 30 seconds; one either side is accepted for clock drift
BACKUP_COUNT = 10


def new_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def raw(secret):
    return base64.b32decode(secret + "=" * (-len(secret) % 8))


def code_at(key, step, digits=DIGITS, algo="sha1"):
    mac = hmac.new(key, struct.pack(">Q", step), algo).digest()
    n = struct.unpack(">I", mac[mac[-1] & 15:][:4])[0] & 0x7FFFFFFF
    return str(n % 10 ** digits).zfill(digits)


def check(secret, code, last_step, now=None):
    """The time step a code belongs to, or None. A step used before (last_step or earlier) is refused, so a code can't be replayed."""
    code = "".join(ch for ch in str(code) if ch.isdigit())
    if len(code) != DIGITS:
        return None
    now_step = int((now if now is not None else time.time()) // STEP)
    for step in range(now_step - DRIFT, now_step + DRIFT + 1):
        if step > (last_step or -1) and hmac.compare_digest(code_at(raw(secret), step), code):
            return step
    return None


def link(secret, account, issuer):
    label = quote(f"{issuer}:{account}", safe="")
    return f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer, safe='')}&algorithm=SHA1&digits={DIGITS}&period={STEP}"


def new_backup_codes():
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    return ["".join(secrets.choice(alphabet) for _ in range(4)) + "-" + "".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(BACKUP_COUNT)]


def backup_hash(uid, code):
    return hashlib.sha256(f"backup:{uid}:{''.join(ch for ch in str(code).lower() if ch.isalnum())}".encode()).hexdigest()


def looks_like_backup(code):
    return len("".join(ch for ch in str(code) if ch.isalnum())) == 8
