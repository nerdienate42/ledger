# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 The Ledger authors
"""Passkeys, with a software authenticator standing in for Face ID: real keys, real signatures."""
import base64
import hashlib
import hmac
import json
import os
import struct
import sys
import time
import unittest
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.dont_write_bytecode = True
import passkeys  # noqa: E402
from test_ledger import Base, Client  # noqa: E402


def b64u(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def unb64u(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def cbor(v):
    """Enough CBOR to write what an authenticator sends."""
    def head(major, n):
        if n < 24:
            return bytes([major << 5 | n])
        for info, size in ((24, 1), (25, 2), (26, 4), (27, 8)):
            if n < 1 << (8 * size):
                return bytes([major << 5 | info]) + n.to_bytes(size, "big")
    if isinstance(v, bool):
        return bytes([0xf5 if v else 0xf4])
    if isinstance(v, int):
        return head(0, v) if v >= 0 else head(1, -1 - v)
    if isinstance(v, bytes):
        return head(2, len(v)) + v
    if isinstance(v, str):
        return head(3, len(v.encode())) + v.encode()
    if isinstance(v, list):
        return head(4, len(v)) + b"".join(map(cbor, v))
    return head(5, len(v)) + b"".join(cbor(k) + cbor(x) for k, x in v.items())


class Authenticator:
    """A passkey manager on one device. prf: whether it supports the PRF extension (iOS 18+, Chrome)."""
    AAGUID = bytes.fromhex("fbfc3007154e4ecc8c0b6e020557d7bd")  # iCloud Keychain

    def __init__(self, prf=True, kind="ec"):
        self.prf, self.kind, self.keys = prf, kind, {}

    def cose(self, key):
        pub = key.public_key()
        if self.kind == "ec":
            n = pub.public_numbers()
            return {1: 2, 3: -7, -1: 1, -2: n.x.to_bytes(32, "big"), -3: n.y.to_bytes(32, "big")}
        if self.kind == "ed":
            return {1: 1, 3: -8, -1: 6, -2: pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)}
        n = pub.public_numbers()
        return {1: 3, 3: -257, -1: n.n.to_bytes(256, "big"), -2: n.e.to_bytes(3, "big")}

    def sign(self, key, data):
        if self.kind == "ec":
            return key.sign(data, ec.ECDSA(hashes.SHA256()))
        if self.kind == "ed":
            return key.sign(data)
        return key.sign(data, padding.PKCS1v15(), hashes.SHA256())

    def secret(self, cid, salt):
        return hmac.new(self.keys[cid]["prf"], salt, hashlib.sha256).digest()

    def create(self, options, origin, flags=0x45):
        key = {"ec": lambda: ec.generate_private_key(ec.SECP256R1()), "ed": Ed25519PrivateKey.generate,
               "rsa": lambda: rsa.generate_private_key(public_exponent=65537, key_size=2048)}[self.kind]()
        cid = os.urandom(16)
        self.keys[cid] = {"key": key, "rp": options["rp"]["id"], "user": unb64u(options["user"]["id"]), "prf": os.urandom(32), "count": 0}
        auth = hashlib.sha256(options["rp"]["id"].encode()).digest() + bytes([flags]) + struct.pack(">I", 0) + self.AAGUID + struct.pack(">H", 16) + cid + cbor(self.cose(key))
        client = json.dumps({"type": "webauthn.create", "challenge": options["challenge"], "origin": origin}).encode()
        out = {"attestation": b64u(cbor({"fmt": "none", "attStmt": {}, "authData": auth})), "client": b64u(client)}
        if self.prf:
            out["prf"] = b64u(self.secret(cid, unb64u(options["extensions"]["prf"]["eval"]["first"])))
        return cid, out

    def get(self, options, origin, cid=None, flags=0x05, count=None, prf=True):
        cid = cid or next(iter(self.keys))
        k = self.keys[cid]
        k["count"] = k["count"] if count is None else count
        auth = hashlib.sha256(options["rpId"].encode()).digest() + bytes([flags]) + struct.pack(">I", k["count"])
        client = json.dumps({"type": "webauthn.get", "challenge": options["challenge"], "origin": origin}).encode()
        out = {"id": b64u(cid), "authenticator": b64u(auth), "client": b64u(client),
               "signature": b64u(self.sign(k["key"], auth + hashlib.sha256(client).digest())), "user": b64u(k["user"])}
        if self.prf and prf:
            out["prf"] = b64u(self.secret(cid, unb64u(options["extensions"]["prf"]["eval"]["first"])))
        return out


class Passkeys(Base):
    def at(self, u):
        """Passkeys need a name, not an IP address: reach the test server as localhost."""
        u.headers = {"Host": f"localhost:{self.port}"}
        return u

    def origin(self):
        return f"http://localhost:{self.port}"

    def add(self, u, device, password=None):
        st, r = u("POST", "passkeys/new", {"current": password or u.password})
        self.assertEqual(st, 200, r)
        cid, made = device.create(r["options"], self.origin())
        return cid, u("POST", "passkeys", made)

    def signin(self, device, **kw):
        c = self.at(Client(self.port))
        o = self.status(c("POST", "passkeys/signin/start"), 200)["options"]
        return c, c("POST", "passkeys/signin", device.get(o, self.origin(), **kw))

    def person(self, name, **kw):
        u = self.at(self.register(name, **kw))
        u.password = name + "-password-1"
        return u

    def test_sign_in_with_a_passkey(self):
        u, phone = self.person("pia"), Authenticator()
        cid, (st, r) = self.add(u, phone)
        self.assertEqual(st, 200, r)
        self.assertEqual([(p["name"], p["unlocks"]) for p in r["passkeys"]], [("iCloud Keychain", True)])
        self.status(u("POST", "passkeys/new", {"current": "wrong"}), 403)  # adding one needs the password
        c, (st, r) = self.signin(phone)
        self.assertEqual(st, 200, r)
        me = self.status(c("GET", "state"), 200)["user"]
        self.assertEqual(me["username"], "pia")
        self.status(c("GET", "month?m=2026-11"), 200)
        self.assertIsNotNone(u("GET", "passkeys")[1]["passkeys"][0]["used"])
        # removed: it can't sign in any more, and only its owner can remove it
        other = self.person("otto")
        self.status(other("DELETE", f"passkeys/{b64u(cid)}"), 404)
        self.assertEqual(self.status(u("DELETE", f"passkeys/{b64u(cid)}"), 200)["passkeys"], [])
        self.assertIn("isn't on this Ledger", self.signin(phone)[1][1]["error"])

    def test_encrypted_accounts_need_prf(self):
        u = self.person("enzo", encrypt=True)
        st, r = self.add(u, Authenticator(prf=False))[1]
        self.assertEqual(st, 400)
        self.assertIn("can't use a passkey to unlock encrypted data", r["error"])
        phone = Authenticator()
        self.assertEqual(self.add(u, phone)[1][0], 200)
        self.status(u("PUT", "settings", {"budget_cents": 4321}), 200)
        c, (st, r) = self.signin(phone)
        self.assertEqual(st, 200, r)
        self.assertEqual(c("GET", f"month?m={time.strftime('%Y-%m')}")[1]["settings"]["budget_cents"], 4321)  # the data key, unlocked by the passkey
        self.assertIn("can't unlock", self.signin(phone, prf=False)[1][1]["error"])
        phone.keys[next(iter(phone.keys))]["prf"] = os.urandom(32)  # a passkey that gives back the wrong secret
        self.assertEqual(self.signin(phone)[1][0], 403)

    def test_passkey_counts_as_two_factor(self):
        u = self.person("tess")
        st, r = u("POST", "2fa/start", {"current": u.password})
        import twofactor
        self.status(u("POST", "2fa/confirm", {"code": twofactor.code_at(twofactor.raw(r["secret"]), int(time.time() // 30))}), 200)
        phone = Authenticator()
        self.add(u, phone)
        self.assertTrue(self.status(Client(self.port)("POST", "login", {"username": "tess", "password": u.password}), 200)["two_factor"])
        c, (st, r) = self.signin(phone)
        self.assertEqual((st, r), (200, {"ok": True}))  # no code asked for

    def test_tampering_is_refused(self):
        u, phone = self.person("vic"), Authenticator()
        cid = self.add(u, phone)[0]

        def attempt(make, n):
            c = self.at(Client(self.port))
            c.headers["X-Forwarded-For"] = f"10.9.0.{n}"  # each from its own address, so the rate limit doesn't decide it
            o = self.status(c("POST", "passkeys/signin/start"), 200)["options"]
            return c("POST", "passkeys/signin", make(o))

        def forged(o):
            a = phone.get(o, self.origin())
            sig = bytearray(unb64u(a["signature"]))
            sig[-1] ^= 1
            return {**a, "signature": b64u(bytes(sig))}
        for n, make in enumerate((forged,
                                  lambda o: phone.get(o, "https://evil.example"),             # another site's page
                                  lambda o: phone.get({**o, "rpId": "evil.example"}, self.origin()),  # a passkey for another site
                                  lambda o: phone.get(o, self.origin(), flags=0x01),          # present, but no Face ID
                                  lambda o: {**phone.get(o, self.origin()), "id": b64u(os.urandom(16))})):
            st, r = attempt(make, n)
            self.assertEqual(st, 403, (n, r))
        # a challenge works once
        c = self.at(Client(self.port))
        o = self.status(c("POST", "passkeys/signin/start"), 200)["options"]
        answer = phone.get(o, self.origin())
        self.status(c("POST", "passkeys/signin", answer), 200)
        self.status(self.at(Client(self.port))("POST", "passkeys/signin", answer), 410)
        # a copied security key: its count goes backwards
        self.assertEqual(self.signin(phone, cid=cid, count=7)[1][0], 200)
        self.assertIn("copy", self.signin(phone, cid=cid, count=3)[1][1]["error"])

    def test_only_at_a_web_address(self):
        u = self.person("ida")
        u.headers = {}  # 127.0.0.1
        self.assertIn("not an IP address", self.status(u("POST", "passkeys/new", {"current": u.password}), 400)["error"])
        self.assertIn("not an IP address", self.status(Client(self.port)("POST", "passkeys/signin/start"), 400)["error"])

    def test_encryption_on_removes_passkeys_that_cannot_unlock(self):
        u = self.person("eva")
        self.add(u, Authenticator(prf=False))
        self.add(u, Authenticator())
        self.assertEqual(sorted(p["unlocks"] for p in u("GET", "passkeys")[1]["passkeys"]), [False, True])
        self.status(u("PUT", "encryption", {"encrypted": True, "current": u.password}), 200)
        self.assertEqual([p["unlocks"] for p in u("GET", "passkeys")[1]["passkeys"]], [True])

    def test_other_key_types_and_removal_with_account(self):
        for kind in ("ed", "rsa"):
            u, key = self.person("k" + kind), Authenticator(kind=kind)
            self.assertEqual(self.add(u, key)[1][0], 200)
            self.assertEqual(self.signin(key)[1][0], 200, kind)
        u, phone = self.person("gone"), Authenticator()
        self.add(u, phone)
        self.status(self.admin("DELETE", f"people/{u.id}", {}), 200)
        self.assertEqual(self.db("SELECT count(*) FROM passkeys WHERE user_id=?", u.id), [(0,)])

    def test_malformed(self):
        for raw in (b"", b"\xff", b"\x5f", b"\xbb" + b"\x00" * 3, b"\x9f" * 20, cbor({"a": 1})[:-1]):
            with self.assertRaises(passkeys.Invalid):
                passkeys.cbor(raw)
        u = self.person("mal")
        self.status(u("POST", "passkeys", {"attestation": "!!", "client": "x"}), 400)
        self.status(self.at(Client(self.port))("POST", "passkeys/signin", {"id": 1}), 400)

    def test_unlock_with_a_passkey(self):
        u, phone = self.person("ulla"), Authenticator()
        cid = self.add(u, phone)[0]
        self.status(u("PUT", "lock", {"after": 0}), 200)
        self.status(u("POST", "lock"), 200)
        self.assertEqual(u("GET", "state")[1]["user"]["passkeys"], 1)
        o = self.status(u("POST", "unlock/start"), 200)["options"]
        self.assertEqual([x["id"] for x in o["allowCredentials"]], [b64u(cid)])
        answer = phone.get(o, self.origin(), cid=cid, prf=False)
        self.status(u("POST", "unlock/passkey", answer), 200)
        self.status(u("GET", "month?m=2026-11"), 200)
        self.status(u("POST", "unlock/passkey", answer), 410)  # a challenge works once
        # someone else's passkey doesn't unlock this account
        other, theirs = self.person("olga"), Authenticator()
        self.add(other, theirs)
        self.status(u("POST", "lock"), 200)
        o = self.status(u("POST", "unlock/start"), 200)["options"]
        self.assertEqual(self.status(u("POST", "unlock/passkey", theirs.get(o, self.origin(), prf=False)), 403)["error"], "That passkey isn't one of yours on this Ledger.")
        self.status(u("GET", "month?m=2026-11"), 423)
