# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 The Ledger authors
"""Passkeys (WebAuthn): Face ID, Touch ID, Windows Hello, Android, or a security key.

Only what Ledger needs: no attestation (which brand of device made a passkey isn't checked), user
verification always required, and the PRF extension, which lets a passkey give Ledger a secret that
unlocks an encrypted account's data key. Everything from the browser is untrusted and checked here.
"""
import base64
import hashlib
import json
import struct

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

# What the browser hands the passkey for PRF, the same for every sign-in. The passkey's answer is
# different for each passkey and each site, and only the passkey can work it out.
PRF_INPUT = hashlib.sha256(b"Ledger passkey PRF v1").digest()
ALGORITHMS = (-7, -8, -257)  # ES256, EdDSA, RS256: what platforms and security keys use

# Names for the passkey managers most people have, from the id they report (AAGUID).
PROVIDERS = {
    "fbfc3007-154e-4ecc-8c0b-6e020557d7bd": "iCloud Keychain",
    "dd4ec289-e01d-41c9-bb89-70fa845d4bf2": "iCloud Keychain",
    "ea9b8d66-4d01-1d21-3ce4-b6b48cb575d4": "Google Password Manager",
    "adce0002-35bc-c60a-648b-0b25f1f05503": "Chrome on Mac",
    "08987058-cadc-4b81-b6e1-30de50dcbe96": "Windows Hello",
    "9ddd1817-af5a-4672-a2b9-3e3dd95000a9": "Windows Hello",
    "6028b017-b1d4-4c02-b4b3-afcdafc96bb2": "Windows Hello",
    "bada5566-a7aa-401f-bd96-45619a55120d": "1Password",
    "d548826e-79b4-db40-a3d8-11116f7e8349": "Bitwarden",
    "531126d6-e717-415c-9320-3d9aa6981239": "Dashlane",
}


class Invalid(Exception):
    """The browser's answer isn't a valid passkey answer. Shown to no one; sign-in just fails."""


def b64u(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def unb64u(s, most=4096):
    if not isinstance(s, str) or len(s) > most * 2:
        raise Invalid("not base64url")
    try:
        return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    except ValueError:
        raise Invalid("not base64url")


# ---------- CBOR, as much as WebAuthn uses ----------
def cbor(data, i=0, depth=0):
    """(value, next index). Integers, byte and text strings, arrays, maps, true/false/null."""
    if depth > 8 or i >= len(data):
        raise Invalid("bad CBOR")
    major, info = data[i] >> 5, data[i] & 31
    i += 1
    if info < 24:
        n = info
    elif info in (24, 25, 26, 27):
        size = 1 << (info - 24)
        if i + size > len(data):
            raise Invalid("bad CBOR")
        n = int.from_bytes(data[i:i + size], "big")
        i += size
    else:
        raise Invalid("bad CBOR")
    if major == 0:
        return n, i
    if major == 1:
        return -1 - n, i
    if major in (2, 3):
        if i + n > len(data):
            raise Invalid("bad CBOR")
        raw = data[i:i + n]
        return (raw if major == 2 else raw.decode()), i + n
    if major == 4:
        out = []
        for _ in range(min(n, 1000)):
            v, i = cbor(data, i, depth + 1)
            out.append(v)
        return out, i
    if major == 5:
        out = {}
        for _ in range(min(n, 1000)):
            k, i = cbor(data, i, depth + 1)
            out[k], i = cbor(data, i, depth + 1)
        return out, i
    if major == 7 and info in (20, 21, 22):
        return {20: False, 21: True, 22: None}[info], i
    raise Invalid("bad CBOR")


# ---------- keys ----------
def public_key(cose):
    """The cryptography key for a COSE public key."""
    k = cose if isinstance(cose, dict) else cbor(cose)[0]
    try:
        if k[1] == 2 and k[3] == -7 and k[-1] == 1:
            return ec.EllipticCurvePublicNumbers(int.from_bytes(k[-2], "big"), int.from_bytes(k[-3], "big"), ec.SECP256R1()).public_key()
        if k[1] == 1 and k[3] == -8 and k[-1] == 6:
            return Ed25519PublicKey.from_public_bytes(k[-2])
        if k[1] == 3 and k[3] == -257:
            return rsa.RSAPublicNumbers(int.from_bytes(k[-2], "big"), int.from_bytes(k[-1], "big")).public_key()
    except (KeyError, TypeError, ValueError):
        pass
    raise Invalid("unsupported key")


def verify(cose, signature, data):
    key = public_key(cose)
    try:
        if isinstance(key, ec.EllipticCurvePublicKey):
            key.verify(signature, data, ec.ECDSA(hashes.SHA256()))
        elif isinstance(key, Ed25519PublicKey):
            key.verify(signature, data)
        else:
            key.verify(signature, data, padding.PKCS1v15(), hashes.SHA256())
    except InvalidSignature:
        raise Invalid("bad signature")


# ---------- checking the browser's answers ----------
def client_data(raw, kind, challenge, origin):
    try:
        x = json.loads(raw)
    except ValueError:
        raise Invalid("bad client data")
    if not isinstance(x, dict) or x.get("type") != kind or x.get("challenge") != challenge or x.get("origin") != origin or x.get("crossOrigin") is True:
        raise Invalid("wrong client data")


def auth_data(raw, rp_id, created=False):
    """Flags, sign count, and for a new passkey its id, key and provider."""
    if len(raw) < 37 or raw[:32] != hashlib.sha256(rp_id.encode()).digest():
        raise Invalid("wrong site")
    flags, count = raw[32], struct.unpack(">I", raw[33:37])[0]
    if not flags & 1 or not flags & 4:  # user present, and verified (Face ID, fingerprint or PIN)
        raise Invalid("not verified")
    out = {"count": count}
    if created:
        if not flags & 64 or len(raw) < 55:
            raise Invalid("no key")
        aaguid, n = raw[37:53], struct.unpack(">H", raw[53:55])[0]
        if not 16 <= n <= 1023 or len(raw) < 55 + n:
            raise Invalid("bad id")
        key, end = cbor(raw, 55 + n)
        public_key(key)  # one we can use
        h = aaguid.hex()
        out.update(id=raw[55:55 + n], key=raw[55 + n:end],
                   provider=PROVIDERS.get(f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}", ""))
    return out


def check_created(attestation, client_json, challenge, origin, rp_id):
    """A new passkey: (id, public key, provider). Attestation isn't checked: any passkey will do."""
    client_data(client_json, "webauthn.create", challenge, origin)
    obj, _ = cbor(attestation)
    if not isinstance(obj, dict) or not isinstance(obj.get("authData"), bytes):
        raise Invalid("bad attestation")
    return auth_data(obj["authData"], rp_id, created=True)


def check_used(cose, authenticator, client_json, signature, challenge, origin, rp_id):
    """A sign-in with a known passkey: its new sign count."""
    client_data(client_json, "webauthn.get", challenge, origin)
    got = auth_data(authenticator, rp_id)
    verify(cose, signature, authenticator + hashlib.sha256(client_json).digest())
    return got["count"]
