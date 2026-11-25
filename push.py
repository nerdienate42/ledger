# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 The Ledger authors
"""Web Push: notifications to a phone or computer that asked for them.

Messages are encrypted for one browser (RFC 8291), so the push service that carries
them can't read them. Only known push services are ever contacted.
"""
import base64
import json
import os
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

HOSTS = ("fcm.googleapis.com", ".push.apple.com", ".push.services.mozilla.com", ".notify.windows.com")
TEST_HOST = os.environ.get("LEDGER_PUSH_TEST_HOST", "")  # tests only: a loopback host:port, over http
TTL = 86400
CONTACT = "mailto:noreply@example.com"  # required by push services; says nothing about the owner


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None


OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())


def b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def unb64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def point(key):
    return key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def load_public(raw):
    return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)


def load_private(raw):
    return ec.derive_private_key(int.from_bytes(raw, "big"), ec.SECP256R1())


def new_private():
    return ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value.to_bytes(32, "big")


def allowed(endpoint):
    if not isinstance(endpoint, str) or len(endpoint) > 1000:
        return False
    try:
        u = urlsplit(endpoint)
        host, port = u.hostname or "", u.port
    except ValueError:
        return False
    if TEST_HOST and TEST_HOST.startswith("127.0.0.1:") and u.scheme == "http" and u.netloc == TEST_HOST:
        return True
    return (u.scheme == "https" and port in (None, 443) and not u.username and u.password is None
            and any(host == h or (h[0] == "." and host.endswith(h)) for h in HOSTS))


def check(sub):
    """(endpoint, p256dh, auth) from what a browser sent, or None."""
    try:
        keys = sub["keys"]
        p, a = unb64(keys["p256dh"]), unb64(keys["auth"])
        load_public(p)
        return (sub["endpoint"], b64(p), b64(a)) if allowed(sub["endpoint"]) and len(a) == 16 else None
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def hkdf(salt, secret, info, n):
    return HKDF(hashes.SHA256(), n, salt, info).derive(secret)


def encrypt(plain, p256dh, auth, private=None, salt=None):
    ua, auth = unb64(p256dh), unb64(auth)
    key, salt = private or ec.generate_private_key(ec.SECP256R1()), salt or os.urandom(16)
    mine = point(key.public_key())
    ikm = hkdf(auth, key.exchange(ec.ECDH(), load_public(ua)), b"WebPush: info\0" + ua + mine, 32)
    cek, nonce = hkdf(salt, ikm, b"Content-Encoding: aes128gcm\0", 16), hkdf(salt, ikm, b"Content-Encoding: nonce\0", 12)
    return salt + (4096).to_bytes(4, "big") + bytes([len(mine)]) + mine + AESGCM(cek).encrypt(nonce, plain + b"\x02", None)


def vapid(endpoint, private):
    """Proof to the push service that messages come from the server the browser subscribed to."""
    u, key = urlsplit(endpoint), load_private(private)
    part = lambda o: b64(json.dumps(o, separators=(",", ":")).encode())
    unsigned = part({"typ": "JWT", "alg": "ES256"}) + "." + part({"aud": f"{u.scheme}://{u.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": CONTACT})
    r, s = decode_dss_signature(key.sign(unsigned.encode(), ec.ECDSA(hashes.SHA256())))
    return f"vapid t={unsigned}.{b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))},k={b64(point(key.public_key()))}"


def send(endpoint, p256dh, auth, private, message):
    """True if accepted, None if that browser has unsubscribed, False for anything else."""
    if not allowed(endpoint):
        return False
    req = urllib.request.Request(endpoint, encrypt(json.dumps(message).encode(), p256dh, auth), {
        "Content-Type": "application/octet-stream", "Content-Encoding": "aes128gcm", "TTL": str(TTL), "Urgency": "normal",
        "Authorization": vapid(endpoint, private)})
    try:
        with OPENER.open(req, timeout=20):
            return True
    except urllib.error.HTTPError as e:
        return None if e.code in (404, 410) else False
    except (OSError, ValueError):
        return False
