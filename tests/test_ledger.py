# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 The Ledger authors
"""Server tests. Each class runs the real server on a free port with a throwaway database.

Run from the project folder: python3 -m unittest discover -s tests
"""
import base64
import datetime as dt
import http.client
import http.server
import io
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
from pathlib import Path

NOW = f"{dt.date.today():%Y-%m}"  # the month that receipts and settings made today land in
ROOT = Path(__file__).resolve().parent.parent
DBS = {}  # port -> database, so a first account can be given its setup code


def setup_code(port):
    c = sqlite3.connect(f"file:{DBS[port]}?mode=ro", uri=True)
    try:
        r = c.execute("SELECT value FROM config WHERE key='setup_code'").fetchone()
        return r[0] if r else ""
    finally:
        c.close()


def start(db, **env):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    DBS[port] = db
    p = subprocess.Popen([sys.executable, str(ROOT / "server.py")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         env={**os.environ, "LEDGER_ENV": "dev", "LEDGER_PORT": str(port), "LEDGER_DB": db,
                              "LEDGER_HTTPS_PORT": "443", "LEDGER_DOMAIN": "", "LEDGER_PROXY_IP": "",
                              "LEDGER_BACKUP_DIR": "", "LEDGER_BACKUP_DAYS": "",
                              "PYTHONDONTWRITEBYTECODE": "1", **env})
    for _ in range(100):
        if p.poll() is not None:
            raise RuntimeError("server exited")
        try:
            socket.create_connection(("127.0.0.1", port), 1).close()
            return p, port
        except OSError:
            time.sleep(.1)
    p.kill()
    raise RuntimeError("server did not start")


class Client:
    def __init__(self, port, https=False):
        self.port, self.https, self.cookie, self.headers = port, https, "", {}

    def raw(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        h = {"X-Ledger": "1", "Cookie": self.cookie, **({"X-Forwarded-Proto": "https"} if self.https else {}), **self.headers, **(headers or {})}
        c.request(method, path, body, h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r, data

    def __call__(self, method, path, body=None):
        if path == "register" and body and not body.get("invite") and "setup" not in body and self.port in DBS:
            body = {**body, "setup": setup_code(self.port)}  # a first account; tests of the code itself pass their own
        r, data = self.raw(method, "/api/" + path, None if method == "GET" else json.dumps(body or {}))
        cookies = r.headers.get_all("Set-Cookie") or []
        self.set_cookie_all = cookies
        main = [x for x in cookies if "-device=" not in x]
        if main:
            self.set_cookie = main[0]
            self.cookie = "; ".join([main[0].split(";")[0]] + [x for x in self.cookie.split("; ") if "-device=" in x])
        for x in cookies:
            if "-device=" in x:
                self.cookie = "; ".join([x.split(";")[0]] + [y for y in self.cookie.split("; ") if y and "-device=" not in y])
        return r.status, json.loads(data) if data else {}

    def me(self):
        return self("GET", "state")[1]["user"]

    def shared(self):
        return {x["id"]: x for x in self("GET", "state")[1]["shared"]}

    def month(self, bid="", m="2026-11"):
        return self("GET", f"month?m={m}" + (f"&b={bid}" if bid else ""))

    def login(self, name, password=None):
        return self("POST", "login", {"username": name, "password": password or name + "-password-1"})


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.path = cls.tmp.name + "/test.db"
        cls.proc, cls.port = start(cls.path)
        cls.addClassCleanup(cls.stop)
        cls.admin = cls.register("anna")

    @classmethod
    def stop(cls):
        cls.proc.terminate()
        cls.proc.wait()

    @classmethod
    def register(cls, name, **kw):
        u = Client(cls.port, kw.pop("https", False))
        body = {"username": name, "name": name.title(), "password": name + "-password-1", **kw}
        if hasattr(cls, "admin"):
            body["invite"] = cls.admin("POST", "invites")[1]["code"]
        st, u.reg = u("POST", "register", body)
        assert st == 200, u.reg
        u.id = u.me()["id"]
        return u

    def db(self, q, *a):
        c = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)
        try:
            return c.execute(q, a).fetchall()
        finally:
            c.close()

    def rows(self, bid):
        return [self.db(f"SELECT count(*) FROM {t} WHERE budget_id=?", bid)[0][0]
                for t in ("categories", "transactions", "members", "share_invites")]

    def status(self, result, want):
        self.assertEqual(result[0], want, result[1])
        return result[1]

    def on_disk(self):
        """Everything the database's files hold."""
        raw = Path(self.path).read_bytes()
        try:
            return raw + Path(self.path + "-wal").read_bytes()
        except FileNotFoundError:  # SQLite removes it when the last connection closes, which can be right now
            return raw

    def category(self, u, bid="", **kw):
        q = f"?b={bid}" if bid else ""
        return self.status(u("POST", "categories" + q, {"name": "Food", "limit_cents": 100, **kw}), 200)["id"]

    def spend(self, u, cat, bid="", **kw):
        q = f"?b={bid}" if bid else ""
        return self.status(u("POST", "transactions" + q, {"kind": "expense", "amount_cents": 500, "category_id": cat,
                                                         "date": "2026-11-10", "note": "lunch", **kw}), 200)["id"]

    def new_shared(self, owner, *others):
        bid = owner("POST", "shared", {"name": "Home"})[1]["id"]
        self.spend(owner, self.category(owner, bid), bid)
        for o in others:
            code = owner("POST", f"shared/{bid}/invites")[1]["code"]
            self.status(o("POST", "shared/join", {"code": code}), 200)
        return bid


class Accounts(Base):
    def test_signup_rules(self):
        c = Client(self.port)
        body = {"username": "zed", "name": "Zed", "password": "zed-password-1"}
        self.status(c("POST", "register", body), 403)  # no invitation
        code = lambda: self.admin("POST", "invites")[1]["code"]
        self.status(c("POST", "register", {**body, "invite": code(), "password": "short"}), 400)
        self.status(c("POST", "register", {**body, "invite": code(), "name": " "}), 400)
        self.status(c("POST", "register", {**body, "invite": code(), "username": "ANNA"}), 400)
        one = code()
        self.status(c("POST", "register", {**body, "invite": one}), 200)
        self.status(Client(self.port)("POST", "register", {**body, "username": "zed2", "invite": one}), 403)

    def test_name_is_shown_and_can_change(self):
        u = self.register("nia")
        self.assertEqual(u.me()["name"], "Nia")
        self.status(u("PUT", "profile", {"name": "  "}), 400)
        self.status(u("PUT", "profile", {"name": "Nia B"}), 200)
        self.assertEqual((u.me()["name"], u.me()["username"]), ("Nia B", "nia"))

    def test_sign_in_out_and_password_change(self):
        u, other = self.register("sam"), Client(self.port)
        self.status(other.login("sam"), 200)
        self.status(u("POST", "password", {"current": "wrong", "password": "another-pass-1"}), 403)
        self.status(u("POST", "password", {"current": "sam-password-1", "password": "another-pass-1"}), 200)
        self.status(other.month(), 401)  # other devices are signed out
        self.status(u.month(), 200)
        self.status(u("POST", "logout"), 200)
        self.status(u.month(), 401)
        self.status(other.login("sam"), 403)
        self.status(other.login("sam", "another-pass-1"), 200)

    def test_people_is_admin_only(self):
        u = self.register("uma")
        self.status(u("GET", "people"), 403)
        self.status(u("POST", "invites"), 403)
        self.status(u("PUT", "https", {"required": False, "current": "uma-password-1"}), 403)

    def test_repeated_guesses_are_blocked(self):
        c = Client(self.port)
        codes = [c.login("nobody-here")[0] for _ in range(7)]
        self.assertEqual((codes[0], codes[-1]), (403, 429))


class Encryption(Base):
    def test_off_unless_chosen(self):
        self.assertIsNone(self.admin.reg["recovery"])
        self.assertFalse(self.admin.me()["encrypted"])

    def test_encrypted_account(self):
        u = self.register("eve", encrypt=True)
        self.assertTrue(u.me()["encrypted"])
        self.spend(u, self.category(u, name="Zanzibar"), note="Quixotic")
        self.assertEqual(self.db("SELECT open_key FROM users WHERE id=?", u.id), [(None,)])
        raw = self.on_disk()
        self.assertNotIn(b"Zanzibar", raw)
        self.assertNotIn(b"Quixotic", raw)
        # the administrator can't reset it, but the recovery code can
        self.status(self.admin("POST", f"people/{u.id}/reset", {"current": "anna-password-1"}), 400)
        c = Client(self.port)
        self.status(c("POST", "recover", {"username": "eve", "password": "brand-new-pass", "recovery": "WRONG"}), 403)
        ok = {"username": "eve", "password": "brand-new-pass", "recovery": u.reg["recovery"].lower()}
        self.status(c("POST", "recover", ok), 200)
        self.assertEqual(len(c.month()[1]["transactions"]), 1)
        self.status(c("POST", "recover", ok), 403)  # codes work once

    def test_switching(self):
        u = self.register("gus")
        self.spend(u, self.category(u))
        on = {"encrypted": True, "current": "gus-password-1"}
        self.status(u("PUT", "encryption", {**on, "current": "nope"}), 403)
        self.assertTrue(self.status(u("PUT", "encryption", on), 200)["recovery"])
        self.assertEqual(self.db("SELECT open_key FROM users WHERE id=?", u.id), [(None,)])
        self.status(u("PUT", "encryption", {**on, "encrypted": False}), 200)
        self.assertEqual(len(u.month()[1]["transactions"]), 1)

    def test_admin_reset_of_unencrypted_account(self):
        u = self.register("ray")
        self.spend(u, self.category(u))
        self.status(u("POST", f"people/{self.admin.id}/reset", {"current": "ray-password-1"}), 403)
        temp = self.status(self.admin("POST", f"people/{u.id}/reset", {"current": "anna-password-1"}), 200)["password"]
        self.status(u.month(), 401)
        self.status(u.login("ray"), 403)
        self.status(u.login("ray", temp), 200)
        self.assertEqual(len(u.month()[1]["transactions"]), 1)


class Budgets(Base):
    def test_accounts_are_separate(self):
        u = self.register("ben")
        cat = self.category(u)
        tx = self.spend(u, cat)
        self.assertEqual(self.admin.month()[1]["transactions"], [])
        self.status(self.admin("GET", "transactions/" + tx), 404)
        self.assertEqual(self.status(u("GET", "transactions/" + tx), 200)["note"], "lunch")
        self.status(self.admin("DELETE", "transactions/" + tx), 404)
        self.status(self.admin("PUT", "categories/" + cat, {"name": "x", "limit_cents": 0}), 404)
        self.status(self.admin("POST", "transactions", {"kind": "expense", "amount_cents": 1, "category_id": cat, "date": "2026-11-01"}), 400)

    def test_bad_input(self):
        u = self.register("kit")
        cat = self.category(u)
        good = {"kind": "expense", "amount_cents": 1, "category_id": cat, "date": "2026-11-01"}
        for bad in ({"amount_cents": 0}, {"amount_cents": 1.5}, {"amount_cents": True}, {"date": "2026-02-30"},
                    {"kind": "x"}, {"category_id": None}, {"note": "x" * 121}):
            self.status(u("POST", "transactions", {**good, **bad}), 400)

    def test_edit_moves_month(self):
        u = self.register("mia")
        cat = self.category(u)
        tx = self.spend(u, cat)
        self.status(u("PUT", "transactions/" + tx, {"kind": "expense", "amount_cents": 9, "category_id": cat, "date": "2026-10-31"}), 200)
        self.assertEqual(u.month()[1]["transactions"], [])
        self.assertEqual(u("GET", "month?m=2026-10")[1]["transactions"][0]["amount_cents"], 9)

    def test_reordering(self):
        u, other = self.register("ora"), self.register("orin")
        a, b, c = (self.category(u, name=n) for n in ("A", "B", "C"))
        a1, a2 = self.category(u, name="A1", parent=a), self.category(u, name="A2", parent=a)
        names = lambda: [x["name"] for x in u.month()[1]["categories"]]
        self.assertEqual(names(), ["A", "B", "C", "A1", "A2"])
        self.status(u("PUT", "categories/order", {"ids": [c, a, a2, a1, b]}), 200)
        self.assertEqual(names(), ["C", "A", "A2", "A1", "B"])
        self.category(u, name="D")
        self.assertEqual(names()[-1], "D")  # added later: last
        self.status(u("PUT", f"categories/{a}", {"name": "Apples", "limit_cents": 100}), 200)
        self.assertEqual(names(), ["C", "Apples", "A2", "A1", "B", "D"])  # editing keeps its place
        self.status(u("PUT", "categories/order", {"ids": [b]}), 200)  # left out: after, in their order
        self.assertEqual(names(), ["B", "C", "Apples", "A2", "A1", "D"])
        theirs = self.category(other, name="Theirs")
        for bad in ([theirs], [b, b], "x", [1], ["0123456789abcdef"]):
            self.status(u("PUT", "categories/order", {"ids": bad}), 400)
        self.assertEqual(names(), ["B", "C", "Apples", "A2", "A1", "D"])
        self.assertEqual([x["name"] for x in other.month()[1]["categories"]], ["Theirs"])

    def test_sub_categories_and_removal(self):
        u = self.register("lea")
        cat = self.category(u)
        kid = self.category(u, parent=cat)
        self.status(u("POST", "categories", {"name": "x", "parent": kid}), 400)  # one level only
        tx = self.spend(u, kid)
        self.status(u("DELETE", "categories/" + cat), 200)
        m = u.month()[1]
        self.assertEqual(([c["archived"] for c in m["categories"]], len(m["transactions"])), ([True, True], 1))
        self.status(u("DELETE", "transactions/" + tx), 200)
        self.assertEqual(u.month()[1]["transactions"], [])

    def test_setup_runs_once(self):
        u = self.register("oli")
        body = {"budget_cents": 1000, "categories": [{"name": "A", "icon": "", "limit_cents": 5}]}
        self.status(u("POST", "onboard", body), 200)
        self.status(u("POST", "onboard", body), 400)
        self.assertEqual(u.month()[1]["settings"], {"budget_cents": 1000, "budget_now": 1000, "budget_next": 1000, "onboarded": True})


class History(Base):
    def setUp(self):
        t = dt.date.today()
        at = lambda n: f"{(t.year * 12 + t.month - 1 + n) // 12:04}-{(t.year * 12 + t.month - 1 + n) % 12 + 1:02}"
        self.past, self.this, self.next, self.later = at(-1), at(0), at(1), at(2)

    def see(self, u, m, cat=None):
        x = self.status(u("GET", "month?m=" + m), 200)
        return x["settings"]["budget_cents"], next((c["limit_cents"] for c in x["categories"] if c["id"] == cat), None)

    def start(self, name):
        u = self.register(name)
        self.status(u("POST", "onboard", {"budget_cents": 1000, "categories": [{"name": "A", "icon": "", "limit_cents": 400}]}), 200)
        return u, u.month()[1]["categories"][0]["id"]

    def all(self, u, cat):
        return [self.see(u, m, cat) for m in (self.past, self.this, self.next, self.later)]

    def test_budget_from_income(self):
        u = self.register("inca")
        self.status(u("PUT", "settings", {"budget_cents": 2000}), 200)
        self.assertNotIn("from_income", u.month(m=NOW)[1]["settings"])
        self.status(u("PUT", "settings", {"from_income": True}), 200)
        x = u.month(m=NOW)[1]["settings"]
        self.assertEqual((x["from_income"], x["budget_cents"]), (True, 2000))  # the fixed amount is kept, for switching back
        for bad in ("yes", 1, None):
            self.status(u("PUT", "settings", {"from_income": bad}), 400)
        self.status(u("PUT", "settings", {"from_income": False}), 200)
        self.assertIs(u.month(m=NOW)[1]["settings"]["from_income"], False)

    def test_past_months_keep_their_budget(self):
        u, cat = self.start("una")
        self.assertEqual(self.all(u, cat), [(1000, 400)] * 4)
        self.status(u("PUT", "settings", {"budget_cents": 2000}), 200)
        self.status(u("PUT", "categories/" + cat, {"name": "A", "limit_cents": 500}), 200)
        self.assertEqual(self.all(u, cat), [(1000, 400)] + [(2000, 500)] * 3)
        # twice in a month: the last one counts
        self.status(u("PUT", "settings", {"budget_cents": 2500}), 200)
        self.assertEqual([x[0] for x in self.all(u, cat)], [1000, 2500, 2500, 2500])

    def test_next_month_and_all_months(self):
        u, cat = self.start("vic")
        self.status(u("PUT", "settings", {"budget_cents": 3000, "when": "next"}), 200)
        self.status(u("PUT", "categories/" + cat, {"name": "A", "limit_cents": 700, "when": "next"}), 200)
        self.assertEqual(self.all(u, cat), [(1000, 400)] * 2 + [(3000, 700)] * 2)
        x = u.month()[1]
        self.assertEqual((x["settings"]["budget_now"], x["settings"]["budget_next"], x["categories"][0]["limit_next"]), (1000, 3000, 700))
        # a later "from now on" replaces the planned change
        self.status(u("PUT", "settings", {"budget_cents": 1000}), 200)
        self.assertEqual([x[0] for x in self.all(u, cat)], [1000] * 4)
        self.status(u("PUT", "categories/" + cat, {"name": "A", "limit_cents": 9, "when": "all"}), 200)
        self.assertEqual([x[1] for x in self.all(u, cat)], [9] * 4)
        self.status(u("PUT", "settings", {"budget_cents": 1, "when": "never"}), 400)

    def test_new_and_removed_categories(self):
        u, cat = self.start("wes")
        new = self.category(u, limit_cents=800)
        self.assertEqual([self.see(u, m, new)[1] for m in (self.past, self.this)], [0, 800])
        self.status(u("DELETE", "categories/" + cat), 200)
        x = next(c for c in u.month()[1]["categories"] if c["id"] == cat)
        self.assertEqual((x["archived"], x["archived_m"]), (True, self.this))
        self.assertEqual(self.see(u, self.past, cat)[1], 400)

    def test_records_from_before_history(self):
        sys.path.insert(0, str(ROOT))
        sys.dont_write_bytecode = True
        import server as s
        day = dt.date(2026, 12, 5)
        old = {"name": "A", "limit_cents": 400}
        h = s.change_amount(s.history(old, "limits", "limit_cents"), 500, "now", day)
        self.assertEqual([s.amount_in(h, m) for m in ("2020-01", "2026-11", "2026-12", "2027-06")], [400, 400, 500, 500])
        h = s.change_amount(h, 600, "next", day)  # into a new year
        self.assertEqual([s.amount_in(h, m) for m in ("2026-12", "2027-01")], [500, 600])
        self.assertEqual(s.change_amount({s.ALWAYS: 5}, 5, "now", day), {s.ALWAYS: 5})
        self.assertEqual(s.settings_out({"budget_cents": 7, "onboarded": True}, "2026-01", day)["budget_cents"], 7)


class Merging(Base):
    def setup_user(self, name):
        u = self.register(name)
        u.a, u.b = self.category(u, name="Snacks", limit_cents=100), self.category(u, name="Groceries", limit_cents=400)
        return u

    def merge(self, u, a, b, code=200, **kw):
        return self.status(u("POST", f"categories/{a}/merge", {"into": b, **kw}), code)

    def test_everything_moves(self):
        u, today = self.setup_user("mae"), dt.date.today()
        day = today.isoformat()
        c = self.category(u, name="Home")
        keep = self.spend(u, c)
        moved, gone = self.spend(u, u.a, date="2024-01-05", note="old"), self.spend(u, u.a, note="binned")
        self.status(u("DELETE", "transactions/" + gone), 200)
        self.status(u("POST", "recurring", {"kind": "expense", "amount_cents": 7, "category_id": u.a, "note": "sub", "date": (today + dt.timedelta(days=2)).isoformat(), "freq": "monthly"}), 200)
        items = [{"k": -1, "name": n, "amount_cents": v, "category_id": k} for n, v, k in (("Chips", 333, u.a), ("Milk", 333, u.b), ("Soap", 334, c))]
        rid = self.status(u("POST", "receipts/manual", {"merchant": "Mart", "date": day, "extra_cents": 100, "items": items}), 200)["id"]
        binned = self.status(u("POST", "receipts/manual", {"merchant": "Mart", "date": day, "extra_cents": 0, "items": items[:2]}), 200)["id"]
        self.status(u("DELETE", "receipts/" + binned), 200)
        self.assertEqual(u("GET", f"categories/{u.a}/usage")[1], {"transactions": 2, "learned": 1, "recurring": 1})
        self.merge(u, u.a, u.b, add_budget=True)
        x = self.status(u("GET", "month?m=" + day[:7]), 200)
        self.assertNotIn(u.a, {k["id"] for k in x["categories"]})
        rec = {t["category_id"]: t for t in x["transactions"] if t.get("receipt") == rid}
        self.assertEqual(set(rec), {u.b, c})  # the two groups became one
        self.assertEqual((sum(t["amount_cents"] for t in rec.values()), [i["name"] for i in rec[u.b]["items"]]), (1100, ["Chips", "Milk"]))
        self.assertEqual({i["category_id"] for i in u("GET", "receipts/" + rid)[1]["items"]}, {u.b, c})
        self.assertEqual(x["recurring"][0]["category_id"], u.b)
        self.assertEqual(u("GET", "transactions/" + moved)[1]["category_id"], u.b)
        self.assertEqual(u("GET", "transactions/" + keep)[1]["category_id"], c)
        self.assertEqual({m["label"]: m["category_id"] for m in u("GET", "memory")[1]["items"]}, {"Chips": u.b, "Milk": u.b, "Soap": c})
        self.status(u("POST", "restore/transactions/" + gone), 200)  # deleted things moved too
        self.assertEqual(u("GET", "transactions/" + gone)[1]["category_id"], u.b)
        self.status(u("POST", "restore/receipts/" + binned), 200)
        got = [t for t in u("GET", "search?q=mart")[1]["transactions"] if t["receipt"] == binned]
        self.assertEqual([(t["category_id"], t["amount_cents"]) for t in got], [(u.b, 666)])
        self.status(u("PUT", "receipts/" + rid, {"merchant": "Mart", "date": day, "extra_cents": 0, "items": [{**i, "category_id": u.b} for i in items]}), 200)
        self.status(u("GET", f"categories/{u.a}/usage"), 404)
        self.merge(u, u.a, u.b, 404)

    def test_budgets_and_history(self):
        u = self.register("may")
        self.status(u("POST", "onboard", {"budget_cents": 1, "categories": [{"name": n, "icon": "", "limit_cents": v} for n, v in (("A", 100), ("B", 400))]}), 200)
        a, b = (x["id"] for x in u.month()[1]["categories"])
        self.status(u("PUT", "categories/" + a, {"name": "A", "limit_cents": 150}), 200)
        self.status(u("PUT", "categories/" + b, {"name": "B", "limit_cents": 700, "when": "next"}), 200)
        t = dt.date.today()
        months = [f"{(t.year * 12 + t.month - 1 + n) // 12:04}-{(t.year * 12 + t.month - 1 + n) % 12 + 1:02}" for n in (-1, 0, 1)]
        see = lambda: [next(x["limit_cents"] for x in u("GET", "month?m=" + m)[1]["categories"] if x["id"] == b) for m in months]
        self.assertEqual(see(), [400, 400, 700])
        self.merge(u, a, b, add_budget=True)
        self.assertEqual(see(), [500, 550, 850])
        u2 = self.setup_user("mel2")
        self.merge(u2, u2.a, u2.b)
        self.assertEqual([x["limit_now"] for x in u2.month()[1]["categories"]], [400])

    def test_sub_categories(self):
        u = self.setup_user("meg")
        a1, a2, b1 = self.category(u, name="a1", parent=u.a, limit_cents=80), self.category(u, name="a2", parent=u.a, limit_cents=70), self.category(u, name="b1", parent=u.b)
        tx = self.spend(u, a1)
        self.merge(u, u.a, a1, 400)  # into its own child
        self.merge(u, u.a, b1, 400)  # can't nest children two deep
        self.merge(u, a1, u.a, add_budget=True)  # child into parent: covered already, so the real total stays
        cats = {x["id"]: x for x in u.month()[1]["categories"]}
        self.assertEqual((cats[u.a]["limit_now"], u("GET", "transactions/" + tx)[1]["category_id"]), (150, u.a))
        self.merge(u, u.a, u.b, add_budget=True)
        cats = {x["id"]: x for x in u.month()[1]["categories"]}
        self.assertEqual((cats[a2]["parent"], cats[u.b]["limit_now"]), (u.b, 550))
        self.merge(u, a2, b1)  # child into a sibling

    def test_refusals(self):
        u, v = self.setup_user("mia2"), self.setup_user("mo2")
        for into in (u.a, v.b, "0" * 16, "", None, 5):
            self.merge(u, u.a, into, 400)
        self.merge(v, u.a, v.b, 404)
        self.status(u("DELETE", "categories/" + u.b), 200)
        self.merge(u, u.a, u.b, 400)


class Shared(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ben, cls.cara = cls.register("ben"), cls.register("cara", encrypt=True)

    def test_joining(self):
        a, b, c = self.admin, self.ben, self.cara
        s = self.new_shared(a)
        self.status(b.month(s), 410)
        code = a("POST", f"shared/{s}/invites")[1]["code"]
        self.status(b("POST", "shared/join", {"code": code}), 200)
        self.status(c("POST", "shared/join", {"code": code}), 403)  # one use
        self.spend(b, b.month(s)[1]["categories"][0]["id"], s)
        self.assertEqual({t["by"] for t in a.month(s)[1]["transactions"]}, {"Anna", "Ben"})
        self.status(b("POST", f"shared/{s}/invites"), 403)
        self.status(b("PUT", f"shared/{s}", {"name": "x"}), 403)
        self.assertEqual(b.month()[1]["transactions"], [])

    def test_removing_a_member(self):
        a, b, c = self.admin, self.ben, self.cara
        s = self.new_shared(a, b, c)
        pending = a("POST", f"shared/{s}/invites")[1]["code"]
        self.status(b("DELETE", f"shared/{s}/members/{c.id}"), 403)
        self.status(a("DELETE", f"shared/{s}/members/{a.id}"), 404)
        self.status(a("DELETE", f"shared/{s}/members/{b.id}"), 200)
        self.assertNotIn(s, b.shared())
        self.status(b.month(s), 410)
        self.status(b("POST", f"categories?b={s}", {"name": "x"}), 410)
        self.status(b("POST", "shared/join", {"code": pending}), 403)
        self.assertEqual(len(c.month(s)[1]["transactions"]), 1)

    def test_leaving_passes_ownership(self):
        a, b, c = self.admin, self.ben, self.cara
        s = self.new_shared(a, b, c)
        self.status(a("POST", f"shared/{s}/leave"), 200)
        self.assertEqual((b.shared()[s]["is_owner"], c.shared()[s]["is_owner"]), (True, False))
        self.assertEqual(len(c.month(s)[1]["transactions"]), 1)
        self.status(c("POST", f"shared/{s}/leave"), 200)
        self.status(b("POST", f"shared/{s}/leave"), 200)
        self.assertEqual(self.rows(s), [0, 0, 0, 0])

    def test_deleting(self):
        a, b = self.admin, self.ben
        s = self.new_shared(a, b)
        self.status(b("DELETE", f"shared/{s}"), 403)
        pending = a("POST", f"shared/{s}/invites")[1]["code"]
        self.status(a("DELETE", f"shared/{s}"), 200)
        self.status(b.month(s), 410)
        self.status(a.month(s), 410)
        self.status(self.cara("POST", "shared/join", {"code": pending}), 403)
        # the owner, and only the owner, can bring it back
        self.status(b("POST", f"shared/{s}/restore"), 403)
        self.status(self.cara("POST", f"shared/{s}/restore"), 410)
        self.assertIn(s, [x["id"] for x in a("GET", "trash")[1]["budgets"]])
        self.assertEqual(b("GET", "trash")[1]["budgets"], [])
        self.status(a("POST", f"shared/{s}/restore"), 200)
        self.assertEqual(len(b.month(s)[1]["transactions"]), 1)
        self.status(a("POST", f"shared/{s}/restore"), 410)
        self.status(a("DELETE", f"shared/{a.id}"), 404)  # never a personal budget
        self.status(a.month(), 200)

    def test_deleting_an_account(self):
        a, c, d = self.admin, self.cara, self.register("dan")
        kept, alone = self.new_shared(d, c), self.new_shared(d)
        self.category(d)
        self.status(c("DELETE", f"people/{d.id}"), 403)
        self.status(a("DELETE", f"people/{a.id}"), 400)
        self.status(a("DELETE", f"people/{d.id}"), 200)
        self.status(d.month(), 401)
        self.status(d.login("dan"), 403)
        self.assertEqual((self.rows(d.id), self.rows(alone)), ([0] * 4, [0] * 4))
        self.assertTrue(c.shared()[kept]["is_owner"])
        self.assertEqual(self.db("PRAGMA foreign_key_check"), [])


class Connections(Base):
    def test_browser_protections(self):
        c = Client(self.port)
        r, _ = c.raw("POST", "/api/login", "{}", {"X-Ledger": "0"})
        self.assertEqual(r.status, 403)
        self.assertEqual(c.raw("GET", "/", headers={"Host": "evil.example"})[0].status, 403)
        self.assertEqual(c.raw("GET", "/../server.py")[0].status, 401)  # not served; unknown paths need a sign-in
        r, _ = c.raw("GET", "/")
        self.assertIn("default-src 'self'", r.getheader("Content-Security-Policy"))

    def raw_responses(self, data):
        s = socket.create_connection(("127.0.0.1", self.port))
        s.settimeout(5)
        s.sendall(data)
        got = b""
        try:
            while x := s.recv(65536):
                got += x
        except TimeoutError:
            pass
        s.close()
        return got

    def test_hidden_second_requests_are_ignored(self):
        hidden = b"GET /api/health HTTP/1.1\r\nHost: localhost\r\n\r\n"
        for head in (b"POST /api/login HTTP/1.1\r\nHost: localhost\r\nX-Ledger: 1\r\nTransfer-Encoding: chunked\r\n\r\n",
                     b"GET /api/health HTTP/1.1\r\nHost: localhost\r\nContent-Length: %d\r\n\r\n" % len(hidden),
                     b"POST /api/login HTTP/1.1\r\nHost: localhost\r\nX-Ledger: 1\r\nContent-Length: 1_0\r\n\r\n",
                     b"POST /api/login HTTP/1.1\r\nHost: localhost\r\nContent-Length: %d\r\n\r\n" % len(hidden),
                     b"PATCH /api/login HTTP/1.1\r\nHost: localhost\r\nContent-Length: %d\r\n\r\n" % len(hidden)):
            got = self.raw_responses(head + hidden)
            self.assertEqual(got.count(b"HTTP/1."), 1, head)
        # ordinary requests still share a connection
        ok = b"GET /api/health HTTP/1.1\r\nHost: localhost\r\n\r\n"
        bad = b"POST /api/login HTTP/1.1\r\nHost: localhost\r\nX-Ledger: 1\r\nContent-Length: 2\r\n\r\n{}"
        got = self.raw_responses(ok + bad + ok.replace(b"\r\n\r\n", b"\r\nConnection: close\r\n\r\n"))
        self.assertEqual(got.count(b"HTTP/1."), 3)

    def test_every_static_file_is_served(self):
        for f in (ROOT / "static").iterdir():
            got = Client(self.port).raw("GET", "/" if f.name == "index.html" else "/" + f.name)
            self.assertEqual((got[0].status, got[1]), (200, f.read_bytes()), f.name)

    def test_source_is_offered(self):
        r, data = Client(self.port).raw("GET", "/source.tar.gz")
        names = tarfile.open(fileobj=io.BytesIO(data)).getnames()
        self.assertIn("ledger/server.py", names)
        self.assertIn("ledger/LICENSE", names)
        for f in ROOT.glob("*.py"):  # all of them, so it runs on its own
            self.assertIn("ledger/" + f.name, names)
        self.assertFalse([n for n in names if ".db" in n or ".git" in n])

    def test_requiring_https(self):
        plain, secure = Client(self.port), Client(self.port, https=True)
        self.status(plain.login("anna"), 200)
        self.status(secure.login("anna"), 200)
        self.assertNotIn("Secure", plain.set_cookie)
        self.assertTrue(secure.set_cookie.startswith("__Host-") and "Secure" in secure.set_cookie)
        stolen = Client(self.port, https=True)
        stolen.cookie = "__Host-" + plain.cookie
        self.assertIsNone(stolen.me())  # a plain-HTTP session never works over HTTPS
        want = {"required": True, "current": "anna-password-1"}
        self.status(plain("PUT", "https", want), 400)
        self.status(secure("PUT", "https", want), 200)
        self.assertEqual(plain.raw("GET", "/")[0].status, 307)
        self.status(plain.login("anna"), 403)
        self.status(secure("PUT", "https", {**want, "required": False}), 200)
        self.status(plain.month(), 401)  # the old plain session was revoked


class Undo(Base):
    def test_transactions(self):
        a, u = self.admin, self.register("una")
        cat = self.category(u)
        tx = self.spend(u, cat)
        self.status(u("DELETE", "transactions/" + tx), 200)
        self.assertEqual(u.month()[1]["transactions"], [])
        self.assertEqual(u("GET", "search?q=lunch")[1]["count"], 0)
        self.assertEqual(u("GET", "trends")[1]["months"][-1]["by"].get(cat, 0), 0)
        self.status(u("DELETE", "transactions/" + tx), 404)
        self.assertEqual([x["id"] for x in u("GET", "trash")[1]["items"]], [tx])
        self.assertEqual(a("GET", "trash")[1]["items"], [])
        self.status(a("POST", "restore/transactions/" + tx), 404)
        self.status(u("POST", "restore/transactions/" + tx), 200)
        self.assertEqual([t["id"] for t in u.month()[1]["transactions"]], [tx])
        self.status(u("POST", "restore/transactions/" + tx), 404)
        self.status(u("DELETE", "transactions/" + tx), 200)
        self.status(u("DELETE", "trash"), 200)
        self.status(u("POST", "restore/transactions/" + tx), 404)
        self.assertEqual(self.db("SELECT count(*) FROM transactions WHERE id=?", tx), [(0,)])

    def test_categories(self):
        u = self.register("uri")
        cat = self.category(u)
        early, kid = self.category(u, parent=cat), self.category(u, parent=cat)
        self.status(u("DELETE", "categories/" + early), 200)
        self.status(u("DELETE", "categories/" + cat), 200)
        self.status(u("POST", "restore/categories/" + cat), 200)
        live = {c["id"] for c in u.month()[1]["categories"] if not c["archived"]}
        self.assertEqual(live, {cat, kid})  # not the one removed separately before
        self.status(u("DELETE", "categories/" + cat), 200)
        self.status(u("POST", "restore/categories/" + early), 200)  # brings its parent back too
        live = {c["id"] for c in u.month()[1]["categories"] if not c["archived"]}
        self.assertEqual(live, {cat, early})

    def test_deleted_items_expire(self):
        with tempfile.TemporaryDirectory() as d:
            p, port = start(d + "/x.db")
            c = Client(port)
            c("POST", "register", {"username": "pat", "name": "Pat", "password": "pat-password-1"})
            cat = self.category(c)
            old, new = self.spend(c, cat), self.spend(c, cat)
            for t in (old, new):
                self.status(c("DELETE", "transactions/" + t), 200)
            p.terminate()
            p.wait()
            x = sqlite3.connect(d + "/x.db")
            x.execute("UPDATE transactions SET deleted=deleted-31*86400 WHERE id=?", (old,))
            x.commit()
            x.close()
            p, c.port = start(d + "/x.db")
            try:
                self.assertEqual([i["id"] for i in c("GET", "trash")[1]["items"]], [new])
            finally:
                p.terminate()
                p.wait()


class Recurring(Base):
    def rule(self, u, start, freq="monthly", **kw):
        cat = self.category(u)
        body = {"kind": "expense", "amount_cents": 1500, "category_id": cat, "note": "gym", "date": start.isoformat(), "freq": freq, **kw}
        return self.status(u("POST", "recurring", body), 200)["id"], body

    def all(self, u):
        return sorted(t["date"] for t in u("GET", "search")[1]["transactions"])

    def test_catches_up_once(self):
        u, today = self.register("rob"), dt.date.today()
        start = today - dt.timedelta(days=15)
        rid, _ = self.rule(u, start, "weekly")
        want = [(start + dt.timedelta(days=7 * i)).isoformat() for i in range(3)]
        self.assertEqual(self.all(u), want)
        self.assertEqual(self.all(u), want)
        rule = u.month()[1]["recurring"][0]
        self.assertEqual((rule["next"], rule["id"]), ((start + dt.timedelta(days=21)).isoformat(), rid))
        # deleting one added entry doesn't bring it back
        tx = u("GET", "search")[1]["transactions"][0]
        self.assertEqual((tx["recurring"], tx["by"]), (rid, "Rob"))
        self.status(u("DELETE", "transactions/" + tx["id"]), 200)
        self.assertEqual(self.all(u), want[:2])

    def test_simultaneous_opens_add_once(self):
        u = self.register("rex")
        self.rule(u, dt.date.today() - dt.timedelta(days=70), "weekly")
        threads = [threading.Thread(target=u.month) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(self.all(u)), 11)

    def test_future_end_pause_and_edit(self):
        u, today = self.register("ria"), dt.date.today()
        rid, body = self.rule(u, today + dt.timedelta(days=3), "weekly")
        self.assertEqual(self.all(u), [])
        # moved into the past but paused: nothing is added, and resuming doesn't backfill
        moved = {**body, "date": (today - dt.timedelta(days=14)).isoformat()}
        self.status(u("PUT", "recurring/" + rid, {**moved, "paused": True}), 200)
        self.assertEqual((self.all(u), u.month()[1]["recurring"][0]["next"]), ([], None))
        self.status(u("PUT", "recurring/" + rid, moved), 200)
        self.assertEqual(self.all(u), [today.isoformat()])
        self.status(u("PUT", "recurring/" + rid, {**moved, "amount_cents": 9900}), 200)
        self.assertEqual(u("GET", "search")[1]["transactions"][0]["amount_cents"], 1500)  # past entries stay
        self.status(u("PUT", "recurring/" + rid, {**moved, "end": today.isoformat()}), 200)
        self.assertIsNone(u.month()[1]["recurring"][0]["next"])
        self.status(u("DELETE", "recurring/" + rid), 200)
        self.assertEqual(u.month()[1]["recurring"], [])
        self.status(u("POST", "restore/recurring/" + rid), 200)
        self.assertEqual(len(u.month()[1]["recurring"]), 1)

    def test_bad_input(self):
        u, today = self.register("ron"), dt.date.today()
        _, body = self.rule(u, today + dt.timedelta(days=1))
        for bad in ({"freq": "hourly"}, {"end": "soon"}, {"end": today.isoformat()}, {"date": "2001-01-01"}, {"date": "9999-12-31"}, {"amount_cents": 0}):
            self.status(u("POST", "recurring", {**body, **bad}), 400)

    def test_month_ends_and_leap_years(self):
        sys.path.insert(0, str(ROOT))
        sys.dont_write_bytecode = True
        import server
        get = lambda freq, date, n, after="": [d for d, _ in zip(server.occurrences({"date": date, "freq": freq, "end": ""}, after), range(n))]
        self.assertEqual(get("monthly", "2027-01-31", 4), ["2027-01-31", "2027-02-28", "2027-03-31", "2027-04-30"])
        self.assertEqual(get("yearly", "2028-02-29", 2), ["2028-02-29", "2029-02-28"])
        self.assertEqual(get("quarterly", "2026-11-30", 2), ["2026-11-30", "2027-02-28"])
        self.assertEqual(get("biweekly", "2026-12-25", 2, "2026-12-25"), ["2027-01-08", "2027-01-22"])

    def test_encrypted_and_shared(self):
        a, b = self.admin, self.register("enc", encrypt=True)
        s, today = self.new_shared(a, b), dt.date.today()
        cat = a.month(s)[1]["categories"][0]["id"]
        self.status(b("POST", f"recurring?b={s}", {"kind": "expense", "amount_cents": 1, "category_id": cat, "note": "Xylophone",
                                                   "date": today.isoformat(), "freq": "yearly"}), 200)
        got = a("GET", f"search?q=xylo&b={s}")[1]["transactions"]  # another member opening it adds the entry
        self.assertEqual([(t["by"], t["date"]) for t in got], [("Enc", today.isoformat())])
        self.assertEqual(a("GET", "search?q=xylo")[1]["count"], 0)


class SearchAndTrends(Base):
    def test_filters(self):
        u = self.register("sia")
        food = self.category(u, name="Food")
        fruit, fun = self.category(u, name="Fruit", parent=food), self.category(u, name="Fun")
        self.spend(u, food, note="Corner shop", amount_cents=1250, date="2026-01-31")
        self.spend(u, fruit, note="Apples & pears", amount_cents=300, date="2026-02-01")
        self.spend(u, fun, note="Cinema", amount_cents=2000, date="2026-03-05")
        self.status(u("POST", "transactions", {"kind": "income", "amount_cents": 100000, "date": "2026-02-10", "note": "Pay"}), 200)
        find = lambda q: [t["note"] for t in self.status(u("GET", "search?" + q), 200)["transactions"]]
        self.assertEqual(find(""), ["Cinema", "Pay", "Apples & pears", "Corner shop"])
        self.assertEqual(find("q=SHOP"), ["Corner shop"])
        self.assertEqual(find("q=apples+%26"), ["Apples & pears"])
        self.assertEqual(find("q=food"), ["Apples & pears", "Corner shop"])
        self.assertEqual(find("q=12.50"), ["Corner shop"])
        self.assertEqual(find("cat=" + food), ["Apples & pears", "Corner shop"])
        self.assertEqual(find("cat=" + fruit), ["Apples & pears"])
        self.assertEqual(find("kind=income"), ["Pay"])
        self.assertEqual(find("min=1250&max=2000"), ["Cinema", "Corner shop"])
        self.assertEqual(find("from=2026-02-01&to=2026-02-28"), ["Pay", "Apples & pears"])
        self.assertEqual(find("from=2026-02-02&kind=expense"), ["Cinema"])
        self.assertEqual(find("q=x&min=abc&from=%27"), [])
        r = u("GET", "search?q=")[1]
        self.assertEqual((r["count"], r["expense"], r["income"]), (4, 3550, 100000))
        self.assertEqual(self.admin("GET", "search")[1]["count"], 0)

    def test_trends(self):
        u, today = self.register("tom"), dt.date.today()
        cat = self.category(u)
        self.spend(u, cat, amount_cents=700, date=today.replace(day=1).isoformat())
        last = today.replace(day=1) - dt.timedelta(days=1)
        self.spend(u, cat, amount_cents=900, date=last.isoformat())
        self.spend(u, cat, amount_cents=5, date=(today - dt.timedelta(days=900)).isoformat())
        for n in (6, 12, 24):
            m = self.status(u("GET", f"trends?n={n}"), 200)["months"]
            self.assertEqual((len(m), m[-1]["m"], m[-1]["by"], m[-2]["by"]), (n, today.isoformat()[:7], {cat: 700}, {cat: 900}))
            self.assertEqual(sum(sum(x["by"].values()) for x in m), 1600)


class FakeOllama(http.server.BaseHTTPRequestHandler):
    """Answers like Ollama. `reply` is a list of functions taking the request body."""
    seen, reply, delay, drip, pulling, hung_up = [], {}, 0, 0, [], False

    def log_message(self, *a):
        pass

    def answer(self, obj, code=200):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.answer({"models": [{"name": "eyes:7b"}, {"name": "words:3b"}, {"name": "embed"}]})

    def do_POST(self):
        b = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/pull":
            if b["model"] == "nope":
                return self.answer({"error": "pull model manifest: file does not exist"}, 500)
            self.send_response(200)
            self.end_headers()
            try:
                for part in type(self).pulling:
                    self.wfile.write(json.dumps(part).encode() + b"\n")
                    self.wfile.flush()
                    time.sleep(type(self).drip)
            except (BrokenPipeError, ConnectionResetError):
                type(self).hung_up = True
            return
        if self.path == "/api/show":
            return self.answer({"capabilities": {"eyes:7b": ["completion", "vision"], "words:3b": ["completion"], "embed": ["embedding"]}[b["model"]]})
        type(self).seen.append(b)
        time.sleep(type(self).delay)
        if b["model"] == "gone":
            return self.answer({"error": "model 'gone' not found"}, 404)
        pump = "fuel pump" in b["messages"][0]["content"]
        got = type(self).reply["pump" if pump else "read" if "images" in b["messages"][0] else "sort2" if b["model"] == "eyes:7b" and "sort2" in self.reply else "sort"](b)
        if "error" in got:
            return self.answer(got, 500)
        text = got if isinstance(got, str) else json.dumps(got)
        try:
            self.send_response(200)
            self.end_headers()
            for i in range(0, len(text), 40):
                self.wfile.write(json.dumps({"message": {"content": text[i:i + 40]}, "done": False}).encode() + b"\n")
                self.wfile.flush()
                time.sleep(type(self).drip)
            self.wfile.write(json.dumps({"message": {"content": ""}, "done": True}).encode() + b"\n")
        except (BrokenPipeError, ConnectionResetError):
            pass  # Ledger stopped listening


class FakeCloud(http.server.BaseHTTPRequestHandler):
    """Answers like an OpenAI-compatible service (Gemini, OpenAI, ...), using FakeOllama's replies."""
    seen, key, busy = [], "sk-test-123", False

    def log_message(self, *a):
        pass

    def answer(self, obj, code=200):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def allowed(self):
        if self.headers.get("Authorization") != "Bearer " + type(self).key:
            self.answer({"error": {"message": "API key not valid."}}, 401)
            return False
        if type(self).busy:
            self.answer({"error": {"message": "Quota exceeded."}}, 429)
            return False
        return True

    def do_GET(self):
        if self.path == "/moved/models":  # somewhere else, which must never be told the key
            self.send_response(302)
            self.send_header("Location", "/v1/models")
            self.send_header("Content-Length", "0")
            self.end_headers()
        if self.path == "/v1/models" and self.allowed():
            self.answer({"data": [{"id": "models/gemini-2.5-flash"}, {"id": "gpt-5-mini"}, {"id": "text-embedding-3-small"}, {"id": "gpt-4o-mini-tts"}]})

    def do_POST(self):
        b = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path != "/v1/chat/completions" or not self.allowed():
            return
        type(self).seen.append(b)
        parts = b["messages"][0]["content"]
        like = {"model": b["model"], "messages": [{"content": parts[0]["text"], **({"images": [p["image_url"]["url"] for p in parts[1:]]} if len(parts) > 1 else {})}]}
        pump = "fuel pump" in parts[0]["text"]
        got = FakeOllama.reply["pump" if pump else "read" if len(parts) > 1 else "sort"](like)
        text = "```json\n" + json.dumps(got) + "\n```"  # some services wrap it
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for i in range(0, len(text), 40):
            self.wfile.write(b"data: " + json.dumps({"choices": [{"delta": {"content": text[i:i + 40]}}]}).encode() + b"\n\n")
        self.wfile.write(b"data: [DONE]\n\n")


class Receipts(Base):
    JPEG = base64.b64encode(b"\xff\xd8\xff" + b"SECRETPHOTO" * 20).decode()
    RECEIPT = {"merchant": "Corner Mart #1234", "date": "", "discounts": 0, "tax": 0.75, "tip_and_fees": 0, "total": 15.75,
               "items": [{"name": "MILK 1GAL 00412345", "amount": 4.0}, {"name": "PAPER TWL", "amount": 6.0}, {"name": "XQZ 9", "amount": 5.0}]}

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ollama = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
        threading.Thread(target=cls.ollama.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.ollama.server_close)
        cls.addClassCleanup(cls.ollama.shutdown)
        cls.url = f"http://127.0.0.1:{cls.ollama.server_port}"
        st, out = cls.admin("PUT", "scanning", {"url": cls.url, "model": "eyes:7b", "text_model": "words:3b"})
        assert st == 200, out

    def setUp(self):
        FakeOllama.seen, FakeOllama.delay, FakeOllama.drip = [], 0, 0
        FakeOllama.reply = {"read": lambda b: self.RECEIPT, "sort": self.sort}

    def sort(self, b):
        """Milk is food, towels might be home, and it has no idea about the rest."""
        text = b["messages"][0]["content"]
        number = {m[2]: int(m[1]) for m in re.finditer(r"(?m)^(\d+)\. (.+)$", text)}
        out = []
        for k, name in re.findall(r"(?m)^(\d+): (.+)$", text):
            c, sure = (number["Food"], True) if "MILK" in name else (number["Home"], False) if "PAPER" in name else (0, False)
            out.append({"item": int(k), "means": name.lower(), "category": c, "understood": "clear", "other": 0 if sure else number["Food"]})
        return {"items": out}

    def user(self, name, **kw):
        u = self.register(name, **kw)
        u.food, u.home = self.category(u, name="Food"), self.category(u, name="Home")
        return u

    def scan(self, u, bid="", images=None):
        q = f"?b={bid}" if bid else ""
        id_ = self.status(u("POST", "receipts" + q, {"images": images or [self.JPEG]}), 200)["id"]
        return id_, self.ready(u, id_, q)

    def ready(self, u, id_, q=""):
        for _ in range(100):
            x = self.status(u("GET", f"receipts/{id_}{q}"), 200)
            if x["status"] != "reading":
                return x
            time.sleep(.05)
        self.fail("still reading")

    def body(self, x, *cats):
        return {"merchant": x["merchant"], "date": x["date"], "extra_cents": x["extra_cents"],
                "items": [{**i, "category_id": c} for i, c in zip(x["items"], cats)]}

    def test_setup_is_admin_only(self):
        u = self.register("abe")
        self.status(u("GET", "scanning"), 403)
        self.status(u("PUT", "scanning", {"url": ""}), 403)
        got = self.status(self.admin("POST", "scanning/models", {"url": self.url}), 200)["models"]
        self.assertEqual([(m["name"], m["vision"]) for m in got], [("eyes:7b", True), ("words:3b", False)])
        for bad in ("file:///etc/passwd", "http://u:p@host", "http://host/path", "", "http://127.0.0.1:1"):
            self.status(self.admin("POST", "scanning/models", {"url": bad}), 400)

    def test_scan_review_save_and_split(self):
        u = self.user("bo")
        id_, x = self.scan(u)
        self.assertEqual((x["status"], x["merchant"], x["date_sure"], x["extra_cents"]), ("review", "Corner Mart", False, 75))
        self.assertEqual([(i["category_id"], i["guess"]) for i in x["items"]], [(u.food, None), (None, u.home), (None, None)])
        self.assertEqual([b["model"] for b in FakeOllama.seen], ["eyes:7b", "words:3b"])
        self.assertEqual(u.month(m=NOW)[1]["transactions"], [])  # nothing until confirmed
        self.assertEqual([r["status"] for r in u.month(m=NOW)[1]["receipts"]], ["review"])
        r, img = u.raw("GET", f"/api/receipts/{id_}/image/0")
        self.assertEqual((r.getheader("Content-Type").split(";")[0], img), ("image/jpeg", base64.b64decode(self.JPEG)))
        self.status(u("PUT", "receipts/" + id_, self.body(x, u.food, None, u.home)), 400)  # unsure items must be chosen
        self.status(u("PUT", "receipts/" + id_, self.body(x, u.food, u.home, u.home)), 200)
        tx = {t["category_id"]: t for t in u.month(m=NOW)[1]["transactions"]}
        self.assertEqual((tx[u.food]["amount_cents"], tx[u.home]["amount_cents"]), (420, 1155))  # tax shared, adds up to 15.75
        self.assertEqual([i["name"] for i in tx[u.home]["items"]], ["PAPER TWL", "XQZ 9"])
        self.assertEqual(u("GET", "search?q=xqz")[1]["count"], 1)
        self.assertEqual(u.month(m=NOW)[1]["receipts"], [])
        self.assertEqual(u.raw("GET", f"/api/receipts/{id_}/image/0")[0].status, 200)  # kept for a while

    def test_accounts_on_receipts(self):
        u = self.user("pia")
        visa = self.status(u("POST", "accounts", {"name": "Visa", "type": "credit", "last4": "4242"}), 200)["id"]
        cash = self.status(u("POST", "accounts", {"name": "Cash", "type": "cash", "default": True}), 200)["id"]
        for shown, want in (("VISA ****4242", visa), ("XXXX-XXXX-XXXX-4242", visa), ("9999", None), ("", cash), (5, cash)):
            FakeOllama.reply["read"] = lambda b: {**self.RECEIPT, "card_last4": shown}
            id_, x = self.scan(u)
            self.assertEqual(x["account_id"], want, shown)
            self.status(u("DELETE", "receipts/" + id_), 200)
        # chosen up front beats what's printed, and stays through a retry
        id_ = self.status(u("POST", "receipts", {"images": [self.JPEG], "account_id": visa}), 200)["id"]
        self.assertEqual(self.ready(u, id_)["account_id"], visa)
        self.status(u("POST", f"receipts/{id_}/scan"), 200)
        x = self.ready(u, id_)
        self.assertEqual(x["account_id"], visa)
        self.status(u("POST", "receipts", {"images": [self.JPEG], "account_id": "0" * 16}), 400)
        body = {**self.body(x, u.food, u.home, u.home), "account_id": cash}
        self.status(u("PUT", "receipts/" + id_, body), 200)
        got = u("GET", "search?account=" + cash)[1]["transactions"]
        self.assertEqual((len(got), u("GET", "receipts/" + id_)[1]["account_id"]), (2, cash))

    def test_memory(self):
        u = self.user("cy")
        id_, x = self.scan(u)
        self.status(u("PUT", "receipts/" + id_, self.body(x, u.food, u.home, u.home)), 200)
        kept = {m["label"]: m["category_id"] for m in u("GET", "memory")[1]["items"]}
        self.assertEqual(kept, {"MILK 1GAL 00412345": u.food, "PAPER TWL": u.home, "XQZ 9": u.home})  # every line, confirmed by saving
        FakeOllama.seen = []
        id2, x = self.scan(u)
        self.assertEqual([(i["category_id"], i["by"]) for i in x["items"]], [(u.food, "memory"), (u.home, "memory"), (u.home, "memory")])
        self.assertEqual(len(FakeOllama.seen), 1)  # nothing new, so no need to ask about categories at all
        # moving an item, even after saving, is remembered too
        self.status(u("PUT", "receipts/" + id2, self.body(x, u.food, u.home, u.home)), 200)
        x = u("GET", "receipts/" + id2)[1]
        self.status(u("PUT", "receipts/" + id2, self.body(x, u.home, u.home, u.food)), 200)
        tx = {t["category_id"]: t["amount_cents"] for t in u.month(m=NOW)[1]["transactions"] if t["receipt"] == id2}
        self.assertEqual(sum(tx.values()), 1575)
        _, x = self.scan(u)
        self.assertEqual([i["category_id"] for i in x["items"]], [u.home, u.home, u.food])
        # forgetting, and removed categories, are respected
        forget = next(m["id"] for m in u("GET", "memory")[1]["items"] if m["label"] == "XQZ 9")
        self.status(self.admin("DELETE", "memory/" + forget), 200)  # someone else's: no effect
        self.assertEqual(len(u("GET", "memory")[1]["items"]), 3)
        self.status(u("DELETE", "memory/" + forget), 200)
        self.status(u("DELETE", "categories/" + u.home), 200)
        FakeOllama.reply["sort"] = lambda b: {"items": []}
        _, x = self.scan(u)
        self.assertEqual([i["category_id"] for i in x["items"]], [None, None, None])

    def test_mixed_items_keep_being_asked(self):
        u = self.user("kat")
        # the same item in two categories on one receipt: keep asking
        FakeOllama.reply["read"] = lambda b: {**self.RECEIPT, "items": [{"name": "GIFT", "amount": 4}, {"name": "GIFT", "amount": 4}]}
        id_, x = self.scan(u)
        self.status(u("PUT", "receipts/" + id_, self.body(x, u.food, u.home)), 200)
        x = self.scan(u)[1]
        self.assertEqual([i["category_id"] for i in x["items"]], [None, None])
        # settled next time
        self.status(u("PUT", "receipts/" + x["id"], self.body(x, u.home, u.home)), 200)
        self.assertEqual([i["category_id"] for i in self.scan(u)[1]["items"]], [u.home, u.home])

    def test_duplicates_are_flagged(self):
        u = self.user("moe")
        id_, x = self.scan(u)
        self.assertFalse(x["duplicate"])
        self.status(u("PUT", "receipts/" + id_, self.body(x, u.food, u.home, u.home)), 200)
        self.assertTrue(self.scan(u)[1]["duplicate"])
        FakeOllama.reply["read"] = lambda b: {**self.RECEIPT, "tax": 0.76}
        self.assertFalse(self.scan(u)[1]["duplicate"])
        FakeOllama.reply["read"] = lambda b: self.RECEIPT
        self.status(u("DELETE", "receipts/" + id_), 200)
        self.assertFalse(self.scan(u)[1]["duplicate"])

    def test_earlier_receipts_teach_once(self):
        u = self.user("lex", encrypt=True)
        id_, x = self.scan(u)
        self.status(u("PUT", "receipts/" + id_, self.body(x, u.food, u.home, u.home)), 200)
        bid = u.id
        self.stop()  # as if saved by a version that didn't remember every line
        c = sqlite3.connect(self.path)
        c.execute("DELETE FROM memory WHERE budget_id=?", (bid,))
        c.execute("DELETE FROM config WHERE key=?", ("learned:" + bid,))
        c.commit()
        c.close()
        type(self).proc, type(self).port = start(self.path)
        u.port = self.admin.port = self.port
        x = self.scan(u)[1]
        self.assertEqual([i["by"] for i in x["items"]], ["memory"] * 3)
        for m in u("GET", "memory")[1]["items"]:
            self.status(u("DELETE", "memory/" + m["id"]), 200)
        self.assertEqual([i["by"] for i in self.scan(u)[1]["items"]][1:], [None, None])  # forgotten stays forgotten

    def test_bad_answers_are_contained(self):
        u = self.user("di")
        FakeOllama.reply["sort"] = lambda b: {"items": [{"item": 0, "category": 99, "understood": "clear", "other": 0}, {"item": "1", "category": 1, "understood": "clear", "other": 0},
                                                         {"item": 2, "category": True, "understood": "clear", "other": 0}, 7]}
        self.assertEqual([i["category_id"] for i in self.scan(u)[1]["items"]], [None] * 3)
        FakeOllama.reply["sort"] = lambda b: {"error": "boom"}
        self.assertEqual(self.scan(u)[1]["status"], "review")  # still usable by hand
        for bad in ("not json", {"items": []}, {"items": [{"name": 5, "amount": "x"}]}, {"error": "model not found"}):
            FakeOllama.reply["read"] = lambda b, bad=bad: bad
            id_, x = self.scan(u)
            self.assertEqual(x["status"], "failed")
            self.status(u("PUT", "receipts/" + id_, {"items": []}), 400)
        FakeOllama.reply["read"] = lambda b: self.RECEIPT
        self.status(u("POST", f"receipts/{id_}/scan"), 200)
        self.assertEqual(self.ready(u, id_)["status"], "review")

    def test_discount_listed_twice(self):
        u = self.user("hal")
        twice = {**self.RECEIPT, "discounts": 2, "items": self.RECEIPT["items"] + [{"name": "CARD DISC", "amount": -2.0}]}
        FakeOllama.reply["read"] = lambda b: twice
        x = self.scan(u)[1]
        self.assertEqual((len(x["items"]), x["extra_cents"]), (3, -125))

    def test_progress_and_cancel(self):
        u = self.user("ivy")
        FakeOllama.delay, FakeOllama.drip = .2, .06
        id_ = u("POST", "receipts", {"images": [self.JPEG]})[1]["id"]
        seen = []
        for _ in range(200):
            x = u("GET", "receipts/" + id_)[1]
            if x["status"] != "reading":
                break
            seen.append(x["progress"])
            time.sleep(.02)
        stages = [p["stage"] for p in seen]
        self.assertEqual(list(dict.fromkeys(s for s in stages if s != "queued")), ["looking", "reading", "sorting"])
        percents = [p["percent"] for p in seen]
        self.assertEqual(percents, sorted(percents))
        self.assertGreater(max(p["n"] for p in seen if p["stage"] == "reading"), 1)
        self.assertIsNone(x["progress"])
        # discarding stops the work, so the next receipt doesn't wait behind it
        FakeOllama.drip = .5
        id_ = u("POST", "receipts", {"images": [self.JPEG]})[1]["id"]
        time.sleep(.5)
        self.status(u("DELETE", "receipts/" + id_), 200)
        time.sleep(1.2)
        FakeOllama.drip = 0
        self.assertEqual(self.scan(u)[1]["status"], "review")
        self.status(u("POST", "restore/receipts/" + id_), 200)
        self.assertEqual(u("GET", "receipts/" + id_)[1]["status"], "failed")  # can be tried again
        self.status(u("POST", f"receipts/{id_}/scan"), 200)
        self.assertEqual(self.ready(u, id_)["status"], "review")

    def test_photos_expire_but_contents_stay(self):
        with tempfile.TemporaryDirectory() as d:
            p, port = start(d + "/x.db")
            u = Client(port)
            u("POST", "register", {"username": "pat", "name": "Pat", "password": "pat-password-1"})
            u("PUT", "scanning", {"url": self.url, "model": "eyes:7b", "text_model": "words:3b"})
            u.food, u.home = self.category(u, name="Food"), self.category(u, name="Home")
            saved, x = self.scan(u)
            self.status(u("PUT", "receipts/" + saved, self.body(x, u.food, u.home, u.home)), 200)
            waiting, _ = self.scan(u)
            FakeOllama.reply["read"] = lambda b: "nonsense"
            failed, _ = self.scan(u)
            p.terminate()
            p.wait()
            c = sqlite3.connect(d + "/x.db")
            self.assertEqual(c.execute("SELECT count(*) FROM receipt_images").fetchone()[0], 3)
            c.execute("UPDATE receipts SET created=created-61*86400")
            c.commit()
            c.close()
            p, u.port = start(d + "/x.db")
            try:
                got = u("GET", "receipts/" + saved)[1]
                self.assertEqual((got["images"], len(got["items"])), (0, 3))
                got = u("GET", "receipts/" + waiting)[1]
                self.assertEqual((got["status"], got["images"], len(got["items"])), ("review", 0, 3))
                self.status(u("GET", "receipts/" + failed), 404)
                self.status(u("POST", f"receipts/{waiting}/scan"), 400)
                self.assertEqual(len(u.month(m=NOW)[1]["transactions"]), 2)
            finally:
                p.terminate()
                p.wait()

    def test_by_hand_without_ai(self):
        with tempfile.TemporaryDirectory() as d:
            p, port = start(d + "/x.db")
            try:
                u = Client(port)
                u("POST", "register", {"username": "pat", "name": "Pat", "password": "pat-password-1"})
                self.assertFalse(u("GET", "state")[1]["scanning"])
                food, home = self.category(u, name="Food"), self.category(u, name="Home")
                body = {"merchant": "Mart", "date": "2026-11-10", "extra_cents": 100, "items": [
                    {"k": -1, "name": "Milk", "amount_cents": 300, "category_id": food}, {"k": -1, "name": "Soap", "amount_cents": 700, "category_id": home}]}
                self.status(u("POST", "receipts/manual", {**body, "items": []}), 400)
                self.assertEqual(u("GET", "receipts")[1]["receipts"], [])  # a refused one leaves nothing behind
                id_ = self.status(u("POST", "receipts/manual", body), 200)["id"]
                self.assertEqual(sorted(t["amount_cents"] for t in u.month()[1]["transactions"]), [330, 770])
                self.assertEqual(u("POST", "receipts/suggest", {"store": "Mart", "name": "SOAP"})[1], {"category_id": home, "guess": None})
                self.assertEqual(u("POST", "receipts/suggest", {"store": "Mart", "name": "Rope"})[1], {"category_id": None, "guess": None})
                self.status(u("POST", "receipts", {"images": [self.JPEG]}), 400)
                self.assertEqual(u("GET", "receipts/" + id_)[1]["images"], 0)
            finally:
                p.terminate()
                p.wait()

    def test_online_orders(self):
        u = self.user("ord")
        # an order paid partly with a gift card: counted at full price, with the gift card noted
        FakeOllama.reply["read"] = lambda b: {**self.RECEIPT, "kind": "online order", "merchant": "Amazon", "gift_cards_and_credits": 5, "total": 15.75}
        id_, x = self.scan(u, images=[self.JPEG] * 6)  # a long screenshot, in pieces
        self.assertEqual((x["status"], x["online"], x["credit_cents"], x["total_cents"]), ("review", True, 500, 1575))
        self.assertEqual(len(FakeOllama.seen[-2]["messages"][0]["images"]), 6)
        self.assertIn("online order", FakeOllama.seen[-2]["messages"][0]["content"])
        self.assertEqual(self.status(u("POST", "receipts", {"images": [self.JPEG] * 7}), 400)["error"], "Add between 1 and 6 photos, or fewer long screenshots.")
        # an order history: one order at a time
        FakeOllama.reply["read"] = lambda b: {**self.RECEIPT, "kind": "several orders", "items": []}
        x = self.scan(u)[1]
        self.assertEqual((x["status"], x["error"]), ("failed", "This shows several orders. Open one order, then scan a screenshot of its details."))
        FakeOllama.reply["read"] = lambda b: {**self.RECEIPT, "kind": "not a purchase", "items": []}
        self.assertEqual(self.scan(u)[1]["error"], "This doesn't look like a receipt or an order.")
        # the items agree with the printed subtotal: the rest is worked out exactly, whatever the fee lines said
        FakeOllama.reply["read"] = lambda b: {**self.RECEIPT, "kind": "online order", "subtotal": 15, "tax": .75, "tip_and_fees": 6.99, "discounts": 1.5, "total": 15.75}
        x = self.scan(u)[1]
        self.assertEqual((x["extra_cents"], x["total_cents"]), (75, 1575))
        # the grand total after a gift card, given as the total: the gift card goes back on, and nothing is invented
        FakeOllama.reply["read"] = lambda b: {**self.RECEIPT, "subtotal": 15, "gift_cards_and_credits": 5, "total": 10.75}
        x = self.scan(u)[1]
        self.assertEqual((x["extra_cents"], x["total_cents"], x["credit_cents"]), (75, 1575, 500))
        FakeOllama.reply["read"] = lambda b: {**self.RECEIPT, "subtotal": 15, "total": 10.75}  # misread, and it shows
        x = self.scan(u)[1]
        self.assertEqual((x["extra_cents"], x["total_cents"]), (75, 1075))
        # a missed quantity: short of the subtotal by exactly one more of a single item
        FakeOllama.reply["read"] = lambda b: {**self.RECEIPT, "subtotal": 21, "total": 21.75}
        x = self.scan(u)[1]
        self.assertEqual(([i["amount_cents"] for i in x["items"]], x["extra_cents"]), ([400, 1200, 500], 75))
        self.assertEqual(x["checks"], ["PAPER TWL was counted 2 times, to match the order's subtotal. Check the quantity."])
        FakeOllama.reply["read"] = lambda b: {**self.RECEIPT, "subtotal": 27, "total": 27.75}  # 12 short: three more at 4 or two more at 6, so no guess
        x = self.scan(u)[1]
        self.assertEqual(([i["amount_cents"] for i in x["items"]], x.get("checks")), ([400, 600, 500], None))
        # a refund for an item that was already left out isn't taken off again
        FakeOllama.reply["read"] = lambda b: {**self.RECEIPT, "items": self.RECEIPT["items"] + [{"name": "Eggs refunded", "amount": -3.99}]}
        x = self.scan(u)[1]
        self.assertEqual([i["amount_cents"] for i in x["items"]], [400, 600, 500])
        FakeOllama.reply["read"] = lambda b: {**self.RECEIPT, "tax": .65, "items": self.RECEIPT["items"] + [{"name": "Eggs refunded", "amount": -3.99}]}  # tax misread too
        self.assertEqual([i["amount_cents"] for i in self.scan(u)[1]["items"]], [400, 600, 500])
        # a subtotal that still includes a refunded item: the items already add up, so no quantity is guessed
        FakeOllama.reply["read"] = lambda b: {**self.RECEIPT, "subtotal": 21, "total": 15.75}
        x = self.scan(u)[1]
        self.assertEqual(([i["amount_cents"] for i in x["items"]], x.get("checks")), ([400, 600, 500], None))
        # the subtotal includes the refunded item, and a fee is a cent off: the subtotal still settles it
        FakeOllama.reply["read"] = lambda b: {**self.RECEIPT, "subtotal": 18.99, "tax": .74, "items": self.RECEIPT["items"] + [{"name": "Eggs refunded", "amount": -3.99}]}
        x = self.scan(u)[1]
        self.assertEqual(([i["amount_cents"] for i in x["items"]], x["extra_cents"]), ([400, 600, 500], 75))
        # a date without a year: the latest one that isn't in the future, whatever year the model guessed
        today = dt.date.today()
        for back, guess in ((0, 2001), (1, today.year)):
            day = today - dt.timedelta(days=back * 3)
            FakeOllama.reply["read"] = lambda b: {**self.RECEIPT, "date": day.replace(year=guess).isoformat() if not (day.month == 2 and day.day == 29) else "", "year_shown": False}
            self.assertEqual(self.scan(u)[1]["date"], day.isoformat())
        FakeOllama.reply["read"] = lambda b: {**self.RECEIPT, "date": (today + dt.timedelta(days=5)).replace(year=today.year).isoformat(), "year_shown": False}
        self.assertEqual(self.scan(u)[1]["date"], (soon := today + dt.timedelta(days=5)).replace(year=soon.year - 1).isoformat())
        # a coupon inside the subtotal that wasn't counted: items over both the subtotal and the total by the same amount
        FakeOllama.reply["read"] = lambda b: {**self.RECEIPT, "subtotal": 13.50, "total": 14.25}
        x = self.scan(u)[1]
        self.assertEqual((x["extra_cents"], x["total_cents"]), (-75, 1425))
        # a refund for a left-out item given as a discount: the subtotal shows what it really is
        FakeOllama.reply["read"] = lambda b: {**self.RECEIPT, "subtotal": 18.99, "discounts": 3.99, "tax": .74, "total": 15.75}
        x = self.scan(u)[1]
        self.assertEqual((x["extra_cents"], x["total_cents"]), (75, 1575))
        # a real return on a store receipt stays
        FakeOllama.reply["read"] = lambda b: {**self.RECEIPT, "items": self.RECEIPT["items"] + [{"name": "RETURN LAMP", "amount": -3.99}], "total": 11.76}
        x = self.scan(u)[1]
        self.assertEqual([i["amount_cents"] for i in x["items"]], [400, 600, 500, -399])
        # older answers without the new fields still work
        FakeOllama.reply["read"] = lambda b: self.RECEIPT
        x = self.scan(u)[1]
        self.assertEqual((x["status"], x["online"], x["credit_cents"]), ("review", False, 0))

    def test_costco_quantity_line(self):
        """A real receipt that went wrong: "3 @ 7.99" listed as an item beside ORG STACY28Z, and hidden as a discount."""
        u = self.user("costco")
        names = [("SPORTSRESORT", 54.99), ("ORG AVOCADO", 13.99), ("QBR LENTILS", 12.99), ("BRN RICE RMN", 9.39), ("PIZZA KIT", 9.59),
                 ("CF ORG BLBRY", 14.29), ("DAVE'S WHITE", 9.69), ("3 @ 7.99", 23.97), ("ORG STACY28Z", 23.97), ("JIF CRUNCHY", 11.99), ("ORANGE JUICE", 14.99)]
        answer = {"kind": "receipt", "merchant": "Riverside Market #112", "date": "2026-11-10", "year_shown": True, "discounts": 0, "tax": 10.55, "tip_and_fees": 0,
                  "gift_cards_and_credits": 0, "subtotal": 175.88, "total": 186.43, "card_last4": "4242", "items": [{"name": n, "amount": a} for n, a in names]}
        FakeOllama.reply["read"] = lambda b: answer
        x = self.scan(u)[1]
        self.assertEqual((x["merchant"], x["extra_cents"], x["total_cents"], len(x["items"])), ("Riverside Market", 1055, 18643, 10))
        self.assertNotIn("3 @ 7.99", [i["name"] for i in x["items"]])
        # the same mistake with a name that isn't a quantity line: it shows as not adding up, never as a discount
        answer["items"][7]["name"] = "ORG STACY 3PK"
        x = self.scan(u)[1]
        self.assertEqual((x["extra_cents"], sum(i["amount_cents"] for i in x["items"]) + x["extra_cents"] - x["total_cents"]), (1055, 2397))

    def test_tax_fees_and_discounts_apart(self):
        u = self.user("parts")
        # Amazon's free shipping, read as a $6.99 fee: the subtotal settles it, and the fee is what gives way, not the tax
        FakeOllama.reply["read"] = lambda b: {**self.RECEIPT, "kind": "online order", "subtotal": 15, "tax": .75, "tip_and_fees": 6.99, "discounts": 1, "total": 14.75}
        id_, x = self.scan(u)
        self.assertEqual((x["tax_cents"], x["fees_cents"], x["discount_cents"], x["extra_cents"]), (75, 0, 100, -25))
        # a "you saved" note read as a discount: the discount goes
        FakeOllama.reply["read"] = lambda b: {**self.RECEIPT, "subtotal": 15, "tax": .75, "discounts": 15, "total": 15.75}
        x = self.scan(u)[1]
        self.assertEqual((x["tax_cents"], x["fees_cents"], x["discount_cents"]), (75, 0, 0))
        # saved as three amounts, shared out between categories, and shown again as three
        body = {k: v for k, v in self.body(x, u.food, u.home, u.food).items() if k != "extra_cents"}
        self.status(u("PUT", "receipts/" + x["id"], {**body, "tax_cents": 120, "fees_cents": 500, "discount_cents": 200}), 200)
        self.assertEqual(sum(t["amount_cents"] for t in u.month(m=NOW)[1]["transactions"]), 1500 + 120 + 500 - 200)
        y = u("GET", "receipts/" + x["id"])[1]
        self.assertEqual((y["tax_cents"], y["fees_cents"], y["discount_cents"], y["extra_cents"]), (120, 500, 200, 420))
        for bad in ({"fees_cents": -1}, {"discount_cents": -5}, {"tax_cents": "1"}, {"tax_cents": 10**12}):
            self.status(u("PUT", "receipts/" + x["id"], {**body, "tax_cents": 0, **bad}), 400)
        # a negative tax, on a return
        self.status(u("PUT", "receipts/" + x["id"], {**body, "tax_cents": -50}), 200)
        self.assertEqual(sum(t["amount_cents"] for t in u.month(m=NOW)[1]["transactions"]), 1450)
        # one combined amount, as sent before, still works
        self.status(u("PUT", "receipts/" + x["id"], {**body, "extra_cents": 75}), 200)
        y = u("GET", "receipts/" + x["id"])[1]
        self.assertEqual((y["extra_cents"], "tax_cents" in y), (75, False))

    def test_gift_card_choice(self):
        u = self.user("gift")
        FakeOllama.reply["read"] = lambda b: {**self.RECEIPT, "kind": "online order", "gift_cards_and_credits": 5}
        id_, x = self.scan(u)
        self.assertEqual(x["credit_cents"], 500)
        spent = lambda: sum(t["amount_cents"] for t in u.month(m=NOW)[1]["transactions"])
        body = self.body(x, u.food, u.home, u.food)
        # only what was charged: the gift card part is shared out between the categories
        self.status(u("PUT", "receipts/" + id_, {**body, "credit_cents": 500, "count_credit": False}), 200)
        self.assertEqual(spent(), 1075)
        x = u("GET", "receipts/" + id_)[1]
        self.assertEqual((x["credit_cents"], x["count_credit"], x["extra_cents"]), (500, False, 75))
        self.assertIs(u("GET", "state")[1]["user"]["settings"]["count_gift_cards"], False)  # the next one starts the same way
        # changed later: the full price; a body without the choice keeps what was saved
        self.status(u("PUT", "receipts/" + id_, {**body, "credit_cents": 500, "count_credit": True}), 200)
        self.assertEqual(spent(), 1575)
        self.status(u("PUT", "receipts/" + id_, body), 200)
        self.assertEqual(spent(), 1575)
        self.assertIs(u("GET", "state")[1]["user"]["settings"]["count_gift_cards"], True)
        for bad in ({"credit_cents": -1}, {"credit_cents": "5"}, {"count_credit": "no"}):
            self.status(u("PUT", "receipts/" + id_, {**body, **bad}), 400)
        self.assertEqual(self.status(u("PUT", "receipts/" + id_, {**body, "credit_cents": 2000, "count_credit": False}), 400)["error"],
                         "Without the gift card part, each category must still add up to more than zero.")
        self.assertEqual(spent(), 1575)

    def test_failed_scan_can_be_entered_by_hand(self):
        u = self.user("jo")
        FakeOllama.reply["read"] = lambda b: "nonsense"
        id_, x = self.scan(u)
        self.assertEqual((x["status"], x["images"]), ("failed", 1))
        body = {"merchant": "Mart", "date": "2026-11-10", "extra_cents": 0, "items": [{"k": -1, "name": "Milk", "amount_cents": 300, "category_id": u.food}]}
        self.status(u("PUT", "receipts/" + id_, body), 200)
        self.assertEqual([t["amount_cents"] for t in u.month()[1]["transactions"]], [300])

    def models(self, **kw):
        self.status(self.admin("PUT", "scanning", {"url": self.url, "model": "eyes:7b", "text_model": "words:3b", **kw}), 200)

    def test_costco_savings_lines(self):
        """Costco prints each instant saving under its item, the minus after the amount. Models list them as items,
        negative or with the minus lost, and may or may not also give them as the discount: never ask for a category.
        Items keep their printed price; the saving is in the discounts, and comes off that item's own category."""
        u = self.user("cora")
        lines = [{"name": "KS BUTTER 4PK", "amount": 13.49}, {"name": "TPD/1234567", "amount": -3.0}, {"name": "BOUNTY 12RL", "amount": 24.99},
                 {"name": "/1695735", "amount": 5.0}, {"name": "MILK", "amount": 4.0}, {"name": "STORE COUPON", "amount": -1.0}]  # as a real receipt was read
        for discounts in (0, 9.0, 8.5):
            FakeOllama.reply["read"] = lambda b, d=discounts: {"merchant": "COSTCO WHOLESALE", "date": "", "tax": 1.5, "tip_and_fees": 0, "discounts": d,
                                                                 "subtotal": 33.48, "total": 34.98, "items": lines}
            id_, x = self.scan(u)
            self.assertEqual([(i["name"], i["amount_cents"], i.get("off_cents")) for i in x["items"]],
                             [("KS BUTTER 4PK", 1349, 300), ("BOUNTY 12RL", 2499, 500), ("MILK", 400, None)], discounts)
            self.assertEqual((x["discount_cents"], x["tax_cents"], x["extra_cents"]), (900, 150, -750), discounts)
            self.assertNotIn("checks", x)
        # saved: each saving comes off its own item's category; the coupon and tax are shared
        body = {**self.body(x, u.food, u.home, u.food), "tax_cents": 150, "fees_cents": 0, "discount_cents": 900}
        body["items"] = [{**i, "off_cents": x["items"][n].get("off_cents", 0)} for n, i in enumerate(body["items"])]
        self.status(u("PUT", "receipts/" + id_, body), 200)
        spent = lambda: {t["category_id"]: t["amount_cents"] for t in u.month(m=NOW)[1]["transactions"] if t.get("receipt") == id_}
        self.assertEqual(spent(), {u.food: 1449 + 21, u.home: 1999 + 29})  # 50 of tax less the coupon, in proportion
        self.assertEqual(self.status(u("GET", "receipts/" + id_), 200)["items"][0]["off_cents"], 300)
        # discounts changed to less than the savings: everything is shared out in proportion instead
        self.status(u("PUT", "receipts/" + id_, {**body, "discount_cents": 500}), 200)
        self.assertEqual(sum(spent().values()), 4248 + 150 - 500)
        self.assertNotIn("off_cents", self.status(u("GET", "receipts/" + id_), 200)["items"][0])

    def test_online_service(self):
        cloud = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeCloud)
        threading.Thread(target=cloud.serve_forever, daemon=True).start()
        self.addCleanup(cloud.server_close)
        self.addCleanup(cloud.shutdown)
        self.addCleanup(self.models)
        FakeCloud.seen, FakeCloud.busy = [], False
        base = f"http://127.0.0.1:{cloud.server_port}/v1"
        a = self.admin
        self.assertIn("API key", self.status(a("POST", "scanning/models", {"provider": "gemini", "key": ""}), 400)["error"])
        self.assertIn("refused the API key", self.status(a("POST", "scanning/models", {"provider": "other", "url": base, "key": "wrong"}), 400)["error"])
        r = self.status(a("POST", "scanning/models", {"provider": "other", "url": base, "key": FakeCloud.key}), 200)
        self.assertEqual([m["name"] for m in r["models"]], ["gpt-5-mini", "gemini-2.5-flash"])  # no embeddings or speech
        self.status(a("PUT", "scanning", {"provider": "other", "url": base, "key": FakeCloud.key, "model": "gemini-2.5-flash"}), 200)
        got = self.status(a("GET", "scanning"), 200)
        self.assertEqual((got["provider"], got["url"], got["has_key"], "key" in got), ("other", base, True, False))  # the key stays on the server
        self.status(a("POST", "scanning/models", {"provider": "other", "url": base, "key": ""}), 200)  # an empty key keeps the saved one
        self.status(a("PUT", "scanning", {"provider": "other", "url": base, "key": "", "model": "gemini-2.5-flash"}), 200)
        # sent elsewhere: not followed, so the key stays with the address it was given for
        self.assertIn("has moved", self.status(a("POST", "scanning/models", {"provider": "other", "url": base.replace("/v1", "/moved"), "key": FakeCloud.key}), 400)["error"])
        # a receipt read and sorted by the service
        u = self.user("cleo")
        id_, x = self.scan(u)
        self.assertEqual((x["status"], [i["name"] for i in x["items"]]), ("review", ["MILK 1GAL 00412345", "PAPER TWL", "XQZ 9"]))
        self.assertEqual(x["items"][0]["category_id"], u.food)
        sent = FakeCloud.seen[0]
        self.assertEqual((sent["model"], sent["temperature"], sent["response_format"]["type"]), ("gemini-2.5-flash", 0, "json_schema"))
        self.assertTrue(sent["messages"][0]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,"))
        FakeCloud.busy = True
        _, x = self.scan(u)
        self.assertEqual(x["status"], "failed")
        self.assertIn("used up its limit", x["error"])
        FakeCloud.busy = False
        # switching back to Ollama forgets the key
        self.models()
        self.assertEqual(self.status(a("GET", "scanning"), 200)["has_key"], False)
        self.assertEqual(self.status(a("GET", "scanning"), 200)["provider"], "ollama")

    def test_second_opinion(self):
        u = self.user("kai")
        self.addCleanup(self.models)
        self.models(check_model="eyes:7b")
        self.assertEqual(self.admin("GET", "scanning")[1]["check_model"], "eyes:7b")

        def answers(milk, paper, other):
            def f(b):
                number = {m[2]: int(m[1]) for m in re.finditer(r"(?m)^(\d+)\. (.+)$", b["messages"][0]["content"])}
                return {"items": [{"item": k, "means": "x", "understood": "clear" if sure else "unknown", "category": number[c], "other": 0}
                                  for k, (c, sure) in enumerate((milk, paper, other))]}
            return f
        FakeOllama.reply["sort"] = answers(("Food", True), ("Food", True), ("Home", False))
        FakeOllama.reply["sort2"] = answers(("Food", True), ("Home", True), ("Home", False))
        x = self.scan(u)[1]
        self.assertEqual([i["category_id"] for i in x["items"]], [u.food, None, None])  # agree; disagree; both unsure
        self.assertEqual([(i["guess"], i.get("guess2")) for i in x["items"][1:]], [(u.food, u.home), (u.home, None)])
        self.assertEqual([b["model"] for b in FakeOllama.seen], ["eyes:7b", "words:3b", "eyes:7b"])
        self.models(check_model="gone")
        x = self.scan(u)[1]  # falls back to one opinion, and says so
        self.assertEqual((x["status"], x["items"][0]["category_id"]), ("review", u.food))
        self.assertIn("gone isn't on the Ollama server", x["note"])

    def test_missing_models(self):
        u = self.user("lou")
        self.addCleanup(self.models)
        self.models(text_model="gone")
        x = self.scan(u)[1]
        self.assertEqual((x["status"], [i["category_id"] for i in x["items"]]), ("review", [None] * 3))
        self.assertIn("gone isn't on the Ollama server", x["note"])
        self.models(model="gone")
        x = self.scan(u)[1]
        self.assertEqual(x["status"], "failed")
        self.assertIn("gone isn't on the Ollama server", x["error"])

    def pulls(self, model, want, stop=lambda p: False):
        for _ in range(200):
            p = next((p for p in self.admin("GET", "scanning/pulls")[1]["pulls"] if p["model"] == model), None)
            if (p["state"] if p else None) == want or (p and stop(p)):
                return p
            time.sleep(.03)
        self.fail(f"never {want}: {p}")

    def test_installing_models(self):
        u = self.register("oz")
        for method, path in (("GET", "pulls"), ("POST", "pull"), ("POST", "pull/cancel")):
            self.status(u(method, "scanning/" + path, {"url": self.url, "model": "x"}), 403)
        a = self.admin
        self.assertIn("qwen3.5:9b", [m["name"] for m in a("POST", "scanning/models", {"url": self.url})[1]["recommended"]])
        for bad in ("", "-x", "a b", "../x", "a;b", "x" * 130, 5):
            self.status(a("POST", "scanning/pull", {"url": self.url, "model": bad}), 400)
        layer = lambda d, n: {"status": "pulling " + d, "digest": d, "total": 100, "completed": n}
        FakeOllama.pulling = [{"status": "pulling manifest"}, layer("a", 50), layer("a", 100), layer("b", 10), layer("b", 100), {"status": "success"}]
        FakeOllama.drip = .1
        self.status(a("POST", "scanning/pull", {"url": self.url, "model": "good:1b"}), 200)
        p = self.pulls("good:1b", "", lambda p: p["of"] == 200)
        self.assertGreaterEqual(p["n"], 110)
        self.assertEqual(self.pulls("good:1b", "done")["n"], 200)
        # cancelling hangs up on Ollama, and it can be started again
        FakeOllama.pulling, FakeOllama.hung_up = [layer("a", i) for i in range(100)], False
        self.status(a("POST", "scanning/pull", {"url": self.url, "model": "slow:1b"}), 200)
        self.pulls("slow:1b", "", lambda p: p["n"] > 1)
        self.status(a("POST", "scanning/pull/cancel", {"url": self.url, "model": "slow:1b"}), 200)
        self.pulls("slow:1b", None)
        for _ in range(50):
            if FakeOllama.hung_up:
                break
            time.sleep(.1)
        self.assertTrue(FakeOllama.hung_up)
        FakeOllama.drip, FakeOllama.pulling = 0, [layer("a", 100), {"status": "success"}]
        self.status(a("POST", "scanning/pull", {"url": self.url, "model": "slow:1b"}), 200)
        self.pulls("slow:1b", "done")
        # failures: refused, reported midway, cut short
        self.status(a("POST", "scanning/pull", {"url": self.url, "model": "nope"}), 200)
        self.assertIn("file does not exist", self.pulls("nope", "failed")["error"])
        for n, parts in enumerate(([layer("a", 1), {"error": "no space left on device"}], [layer("a", 1)])):
            FakeOllama.pulling = parts
            self.status(a("POST", "scanning/pull", {"url": self.url, "model": f"bad{n}"}), 200)
            self.assertIn(("no space", "stopped early")[n], self.pulls(f"bad{n}", "failed")["error"])

    def pump(self, u, taken="", **kw):
        FakeOllama.reply["pump"] = lambda b: {"station": "", "total": 47.83, "quantity": 14.498, "unit": "gallons", "prices": [3.299], "grade": "87", **kw}
        id_ = self.status(u("POST", "receipts", {"images": [self.JPEG], "kind": "pump", "taken": taken}), 200)["id"]
        return id_, self.ready(u, id_)

    def test_gas_pump(self):
        u = self.user("mel")
        gas = self.category(u, name="Gas")
        yesterday = (dt.date.today() - dt.timedelta(days=1)).isoformat()
        id_, x = self.pump(u, yesterday)
        self.assertEqual((x["status"], x["kind"], x["date"], x["fuel"]["checked"]), ("review", "pump", yesterday, True))
        self.assertEqual([(i["name"], i["amount_cents"], i["category_id"], i["guess"]) for i in x["items"]], [("Fuel", 4783, None, gas)])
        self.assertEqual(len(FakeOllama.seen), 1)
        self.status(u("PUT", "receipts/" + id_, self.body(x, gas)), 200)
        t = u("GET", "search?q=fuel")[1]["transactions"][0]
        self.assertEqual((t["amount_cents"], t["note"], t["date"], t["fuel"]["quantity"]), (4783, "Gas", yesterday, 14.498))
        self.assertEqual(t["kind"], "expense")
        x = u("GET", "statistics")[1]  # it counts as spending, and as fuel
        self.assertEqual((x["total"], x["fuel"]), (4783, {"gallons": {"total": 4783, "quantity": 14.498, "count": 1}}))
        self.assertEqual(sum(u("GET", "trends")[1]["months"][-1]["by"].values()) + sum(u("GET", "trends")[1]["months"][-2]["by"].values()), 4783)
        id2, x = self.pump(u, "2999-01-01", station="FuelMart")  # impossible date: today
        self.assertEqual((x["items"][0]["category_id"], x["items"][0]["by"], x["date"]), (gas, "memory", dt.date.today().isoformat()))
        # editing keeps the fuel details; reading again keeps it a pump
        self.status(u("PUT", "receipts/" + id2, self.body(x, gas)), 200)
        self.status(u("PUT", "receipts/" + id2, self.body(x, gas)), 200)
        self.assertEqual(u("GET", "receipts/" + id2)[1]["fuel"]["price"], 3.299)
        id3, x = self.pump(u, total=0, quantity=0)
        self.assertEqual(x["status"], "failed")
        FakeOllama.reply["pump"] = lambda b: {"station": "", "total": 10, "quantity": 0, "unit": "unknown", "prices": [], "grade": ""}
        self.status(u("POST", f"receipts/{id3}/scan"), 200)
        x = self.ready(u, id3)
        self.assertEqual((x["kind"], x["fuel"]["checked"], x["items"][0]["amount_cents"]), ("pump", None, 1000))

    def test_pump_numbers_check_each_other(self):
        u = self.user("ned")
        for kw, checked, cents, price in (({"prices": [3.29]}, True, 4783, 3.299), ({"prices": [3.29, 3.49, 3.69]}, True, 4783, 3.299),
                                          ({"total": 41.83}, False, 4183, 3.299), ({"quantity": 14.408}, False, 4783, 3.299),
                                          ({"total": 0}, None, 4783, 3.299), ({"prices": []}, None, 4783, 0), ({"prices": [True, "x"]}, None, 4783, 0),
                                          ({"total": 38.06, "quantity": 11.905, "prices": [3.197]}, None, 3806, 3.197),  # divided, not read
                                          ({"prices": "3.299"}, None, 4783, 0)):
            x = self.pump(u, **kw)[1]
            self.assertEqual((x["fuel"]["checked"], x["items"][0]["amount_cents"], x["fuel"]["price"]), (checked, cents, price), kw)

    def test_category_merged_during_a_scan(self):
        u = self.user("pam")
        FakeOllama.delay = .4
        id_ = u("POST", "receipts", {"images": [self.JPEG]})[1]["id"]
        time.sleep(.5)
        self.status(u("POST", f"categories/{u.food}/merge", {"into": u.home}), 200)
        x = self.ready(u, id_)
        self.assertEqual([i["category_id"] for i in x["items"]], [None] * 3)
        FakeOllama.reply["sort"] = lambda b: {"items": [{"item": 0, "means": "x", "understood": "unknown", "category": 1, "other": 0}]}
        id2, x = self.scan(u)  # merging also fixes receipts waiting for review
        other = self.category(u, name="Other")
        self.status(u("POST", f"categories/{u.home}/merge", {"into": other}), 200)
        self.assertEqual([i["guess"] for i in u("GET", "receipts/" + id2)[1]["items"]], [other, None, None])

    def test_uploads(self):
        u = self.user("ed")
        for bad in ([], ["!!"], [base64.b64encode(b"<svg>").decode()], [self.JPEG] * 7, "x"):
            self.status(u("POST", "receipts", {"images": bad}), 400)
        big = json.dumps({"images": ["A" * 100_000]})
        self.assertEqual(Client(self.port).raw("POST", "/api/receipts", big)[0].status, 403)  # signed out: refused unread
        self.assertEqual(u.raw("POST", "/api/transactions", big)[0].status, 403)
        self.assertEqual(self.scan(u, images=[self.JPEG] * 4)[1]["images"], 4)

    def test_delete_and_undo(self):
        u = self.user("fay")
        id_, x = self.scan(u)
        self.status(u("PUT", "receipts/" + id_, self.body(x, u.food, u.home, u.home)), 200)
        tx = u.month(m=NOW)[1]["transactions"][0]["id"]
        self.status(u("DELETE", "transactions/" + tx), 400)
        self.status(u("DELETE", "receipts/" + id_), 200)
        self.assertEqual(u.month(m=NOW)[1]["transactions"], [])
        self.assertEqual([(i["table"], i["amount_cents"]) for i in u("GET", "trash")[1]["items"]], [("receipts", 1575)])
        self.status(u("POST", "restore/transactions/" + tx), 400)
        self.status(u("POST", "restore/receipts/" + id_), 200)
        self.assertEqual(len(u.month(m=NOW)[1]["transactions"]), 2)
        self.status(u("DELETE", "receipts/" + id_), 200)
        self.status(u("DELETE", "trash"), 200)
        self.assertEqual(self.db("SELECT count(*) FROM receipts WHERE id=?", id_), [(0,)])

    def test_private_shared_and_encrypted(self):
        a, u = self.admin, self.user("gil", encrypt=True)
        FakeOllama.delay = .3
        id_ = self.status(u("POST", "receipts", {"images": [self.JPEG]}), 200)["id"]
        self.status(a("GET", "receipts/" + id_), 404)
        self.status(a("DELETE", "receipts/" + id_), 404)
        self.ready(u, id_)
        raw = self.on_disk()
        self.assertNotIn(b"SECRETPHOTO", raw)
        self.assertNotIn(b"PAPER TWL", raw)
        FakeOllama.delay = 0
        s = self.new_shared(u, a)
        FakeOllama.reply["sort"] = lambda b: {"items": []}
        sid, x = self.scan(u, s)
        cat = u.month(s, NOW)[1]["categories"][0]["id"]
        self.status(a("PUT", f"receipts/{sid}?b={s}", self.body(x, cat, cat, cat)), 200)
        self.assertEqual([t["by"] for t in a.month(s, NOW)[1]["transactions"] if t.get("receipt")], ["Gil"])
        self.assertEqual((len(u("GET", f"memory?b={s}")[1]["items"]), a("GET", "memory")[1]["items"]), (3, []))

    def test_splitting_and_matching(self):
        sys.path.insert(0, str(ROOT))
        sys.dont_write_bytecode = True
        import receipts as m
        items = [{"category_id": c, "amount_cents": v} for c, v in (("a", 333), ("b", 333), ("c", 334))]
        for extra in (1, 2, 100, -1, -100, 0):
            self.assertEqual(sum(m.split(items, extra).values()), 1000 + extra)
        with self.assertRaises(m.ScanError):
            m.split([{"category_id": "a", "amount_cents": -5}], 3)
        self.assertEqual(m.norm("GV WHL-MILK 007874212345 2%"), "gv whl milk 2")
        mem = [{"store": "mart", "item": "whole milk", "category_id": "f", "at": 1}, {"store": "shop", "item": "bags", "category_id": "x", "at": 1},
               {"store": "mart", "item": "bags", "category_id": "y", "at": 2}]
        self.assertEqual(m.recall(mem, "Mart #22", "WHOLE MILK"), ("f", True))
        self.assertEqual(m.recall(mem, "Elsewhere", "Whole milk"), ("f", True))
        self.assertEqual(m.recall(mem, "Elsewhere", "Bags"), ("y", False))  # stores disagree
        self.assertEqual(m.recall(mem, "Mart", "Whole milks"), ("f", False))  # close, so only a suggestion
        self.assertEqual(m.recall(mem, "Mart", "Batteries"), (None, False))
        self.assertEqual(m.clean_url("192.168.1.50"), "http://192.168.1.50:11434")


class Repairs(Base):
    def test_gas_saved_by_earlier_builds_counts(self):
        sys.path.insert(0, str(ROOT))
        sys.dont_write_bytecode = True
        import server as s
        u = self.register("gil2")
        tx = self.spend(u, self.category(u), amount_cents=4783)
        self.stop()
        c = sqlite3.connect(self.path)
        key = c.execute("SELECT open_key FROM users WHERE id=?", (u.id,)).fetchone()[0]
        bd = {"id": u.id, "dek": key}
        x = s.open_json(key, c.execute("SELECT data FROM transactions WHERE id=?", (tx,)).fetchone()[0], s.aad("transactions", bd, tx))
        c.execute("UPDATE transactions SET data=? WHERE id=?", (s.seal_json(key, {**x, "kind": "pump"}, s.aad("transactions", bd, tx)), tx))
        c.commit()
        c.close()
        type(self).proc, type(self).port = start(self.path)
        u.port = self.admin.port = self.port
        self.assertEqual(u("GET", "transactions/" + tx)[1]["kind"], "expense")
        self.assertEqual((u("GET", "search")[1]["expense"], u("GET", "statistics")[1]["total"]), (4783, 4783))


class PaymentAccounts(Base):
    def account(self, u, name="Visa", **kw):
        return self.status(u("POST", "accounts", {"name": name, "type": "credit", "last4": "1111", **kw}), 200)["id"]

    def live(self, u):
        return {a["id"]: a for a in u.month()[1]["accounts"] if not a["archived"]}

    def test_managing(self):
        u = self.register("amy")
        for bad in ({"type": "x"}, {"last4": "12"}, {"last4": "12345"}, {"last4": 1111}, {"name": " "}):
            self.status(u("POST", "accounts", {"name": "A", "type": "credit", "last4": "", **bad}), 400)
        a, b = self.account(u, default=True), self.account(u, "Cash", type="cash", last4="", default=True)
        self.assertEqual({x["name"]: x["default"] for x in self.live(u).values()}, {"Visa": False, "Cash": True})  # one default
        self.status(u("PUT", "accounts/" + a, {"name": "Visa Gold", "type": "credit", "last4": "2222", "default": False}), 200)
        self.assertEqual(self.live(u)[a]["last4"], "2222")
        self.status(self.admin("PUT", "accounts/" + a, {"name": "x", "type": "cash"}), 404)
        self.status(self.admin("DELETE", "accounts/" + a), 404)
        cat = self.category(u)
        tx = self.spend(u, cat, account_id=a)
        self.status(u("DELETE", "accounts/" + a), 200)
        self.assertNotIn(a, self.live(u))
        body = {"kind": "expense", "amount_cents": 5, "category_id": cat, "date": "2026-11-01", "account_id": a}
        self.status(u("POST", "transactions", body), 400)  # not for new ones
        self.status(u("PUT", "transactions/" + tx, body), 200)  # but the old one can keep it
        self.assertEqual([x["id"] for x in u("GET", "trash")[1]["accounts"]], [a])
        self.status(u("POST", "restore/accounts/" + a), 200)
        self.assertIn(a, self.live(u))
        self.status(self.admin("POST", "transactions", {**body, "category_id": self.category(self.admin)}), 400)  # someone else's account

    def test_transactions_recurring_and_search(self):
        u, today = self.register("bud"), dt.date.today().isoformat()
        cat, a = self.category(u), self.account(u)
        self.spend(u, cat, account_id=a, note="card")
        self.spend(u, cat, note="none")
        self.status(u("POST", "transactions", {"kind": "income", "amount_cents": 9, "date": today, "account_id": a, "note": "pay"}), 200)
        self.status(u("POST", "recurring", {"kind": "expense", "amount_cents": 7, "category_id": cat, "note": "auto", "date": today, "freq": "monthly", "account_id": a}), 200)
        find = lambda q: {t["note"] for t in u("GET", "search?" + q)[1]["transactions"]}
        self.assertEqual(find("account=" + a), {"card", "pay", "auto"})
        self.assertEqual(find("account=none"), {"none"})


class Statistics(Base):
    def test_figures(self):
        u = self.register("cal")
        food = self.category(u, name="Food")
        fruit, home = self.category(u, name="Fruit", parent=food), self.category(u, name="Home")
        visa = self.status(u("POST", "accounts", {"name": "Visa", "type": "credit"}), 200)["id"]
        self.spend(u, food, amount_cents=1000, date="2026-03-02", note="Mart #12", account_id=visa)  # a Monday
        self.spend(u, fruit, amount_cents=500, date="2026-03-03", note="MART 34")
        self.spend(u, home, amount_cents=250, date="2026-02-10", note="Old")
        self.status(u("POST", "transactions", {"kind": "income", "amount_cents": 9000, "date": "2026-03-05", "note": "Pay", "account_id": visa}), 200)
        self.status(u("POST", "receipts/manual", {"merchant": "Mart", "date": "2026-03-31", "extra_cents": 100, "account_id": visa, "items": [
            {"k": -1, "name": "Milk", "amount_cents": 300, "category_id": food}, {"k": -1, "name": "MILK", "amount_cents": 350, "category_id": food},
            {"k": -1, "name": "Soap", "amount_cents": 350, "category_id": home}]}), 200)
        get = lambda q: self.status(u("GET", "statistics?" + q), 200)
        x = get("from=2026-03-01&to=2026-03-31")
        self.assertEqual((x["total"], x["count"], x["days"], x["previous"]), (2600, 3, 31, 250))  # the split receipt is one purchase
        self.assertEqual([(g["key"], g["total"]) for g in x["categories"]], [(food, 2215), (home, 385)])
        self.assertEqual([(g["label"], g["total"], g["count"]) for g in x["stores"]], [("Mart", 2600, 3)])
        self.assertEqual([(g["key"], g["total"], g["count"], g["price"]) for g in x["items"]], [("milk", 650, 2, 350), ("soap", 350, 1, 350)])
        self.assertEqual((x["weekday"][0], x["weekday"][1], sum(x["weekday"])), (1000, 1600, 2600))
        self.assertEqual([p["amount_cents"] for p in x["largest"]], [1100, 1000, 500])
        acc = {a["id"]: a for a in x["accounts"]}
        self.assertEqual((acc[visa]["spent"], acc[visa]["income"], acc[visa]["count"], acc[visa]["top"]), (2100, 9000, 2, food))
        self.assertEqual((acc["none"]["spent"], acc[visa]["months"]), (500, {"2026-03": 2100}))
        self.assertEqual(get(f"from=2026-03-01&to=2026-03-31&account={visa}")["total"], 2100)
        self.assertEqual(get("from=2026-03-01&to=2026-03-31&account=none")["total"], 500)
        self.assertEqual(get(f"from=2026-03-01&to=2026-03-31&cat={food}")["total"], 2215)
        self.assertEqual(get(f"from=2026-03-01&to=2026-03-31&cat={fruit}")["total"], 500)
        self.assertEqual(get("from=2025-01-01&to=2026-03-31")["days"], 59)  # from February 2026, the first month used
        x = get("to=2026-12-31")
        self.assertEqual((x["total"], x["previous"]), (2850, None))
        self.status(u("GET", "statistics?from=2026-05-01&to=2026-04-01"), 400)
        for odd in ("from=0001-01-01&to=9999-12-31", "from=0001-01-01&to=0001-01-02", "from=x&to=y", "", "account=zzz", "from=9999-12-31&to=9999-12-31"):
            get(odd)
        self.assertEqual(self.admin("GET", "statistics")[1]["total"], 0)

    def test_fuel(self):
        u = self.register("deb")
        cat = self.category(u)
        self.assertEqual(u("GET", "statistics")[1]["fuel"], {})
        x = self.status(u("POST", "receipts/manual", {"merchant": "", "date": "2026-03-01", "extra_cents": 0, "kind": "pump",
                                                     "items": [{"k": -1, "name": "Fuel", "amount_cents": 4783, "category_id": cat}]}), 200)
        self.assertEqual(u("GET", "statistics?from=2026-01-01")[1]["items"][0]["key"], "fuel")


class FakePush(http.server.BaseHTTPRequestHandler):
    got, code, delay = [], 201, 0

    def log_message(self, *a):
        pass

    def do_POST(self):
        type(self).got.append((self.path, {k.lower(): v for k, v in self.headers.items()}, self.rfile.read(int(self.headers["Content-Length"]))))
        time.sleep(type(self).delay)
        self.send_response(type(self).code)
        self.send_header("Content-Length", "0")
        self.end_headers()


class Notifications(Receipts):
    """Runs every receipt test with a device subscribed too."""

    @classmethod
    def setUpClass(cls):
        cls.service = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakePush)
        threading.Thread(target=cls.service.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.service.server_close)
        cls.addClassCleanup(cls.service.shutdown)
        os.environ["LEDGER_PUSH_TEST_HOST"] = f"127.0.0.1:{cls.service.server_port}"
        cls.addClassCleanup(os.environ.pop, "LEDGER_PUSH_TEST_HOST")
        super().setUpClass()
        sys.path.insert(0, str(ROOT))
        sys.dont_write_bytecode = True
        import push
        cls.push = push


    def test_try_again_straight_after_a_failure(self):
        """The result is shown while the device is still being told; trying again then must start a new scan."""
        u = self.user("tia")
        self.device(u, "tia")
        self.addCleanup(setattr, FakePush, "delay", 0)
        FakePush.delay = .6
        FakeOllama.reply["read"] = lambda b: "not json"
        id_, x = self.scan(u)
        self.assertEqual(x["status"], "failed")
        FakeOllama.reply["read"] = lambda b: self.RECEIPT
        self.status(u("POST", f"receipts/{id_}/scan"), 200)
        time.sleep(1)
        self.assertEqual(self.ready(u, id_)["status"], "review")

    def device(self, u, name):
        from cryptography.hazmat.primitives.asymmetric import ec
        key, auth = ec.generate_private_key(ec.SECP256R1()), os.urandom(16)
        p = self.push
        sub = {"endpoint": f"http://127.0.0.1:{self.service.server_port}/{name}", "keys": {"p256dh": p.b64(p.point(key.public_key())), "auth": p.b64(auth)}}
        self.status(u("POST", "push", {"subscription": sub}), 200)
        return key, auth, sub

    def read(self, key, auth, body):
        """Decrypt as a browser would."""
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        p, salt, n = self.push, body[:16], body[20]
        theirs, data = body[21:21 + n], body[21 + n:]
        ikm = p.hkdf(auth, key.exchange(ec.ECDH(), p.load_public(theirs)), b"WebPush: info\0" + p.point(key.public_key()) + theirs, 32)
        out = AESGCM(p.hkdf(salt, ikm, b"Content-Encoding: aes128gcm\0", 16)).decrypt(p.hkdf(salt, ikm, b"Content-Encoding: nonce\0", 12), data, None)
        return json.loads(out.rstrip(b"\x02"))

    def arrived(self, path, n=1):
        for _ in range(100):
            got = [x for x in FakePush.got if x[0] == path]
            if len(got) >= n:
                return got
            time.sleep(.05)
        self.fail("no notification")

    def test_standard_example(self):
        """RFC 8291, appendix A."""
        p = self.push
        out = p.encrypt(b"When I grow up, I want to be a watermelon",
                        "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4", "BTBZMqHH6r4Tts7J_aSIgg",
                        p.load_private(p.unb64("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw")), p.unb64("DGv6ra1nlYgDCS1FRnbzlw"))
        self.assertEqual(p.b64(out), "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_"
                                     "yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")

    def test_a_scan_notifies_its_owner(self):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
        u, other = self.user("nat"), self.register("nob")
        key, auth, _ = self.device(u, "nat")
        self.device(other, "nob")
        id_, x = self.scan(u)
        path, head, body = self.arrived("/nat")[0]
        m = self.read(key, auth, body)
        self.assertEqual((m["title"], m["body"], m["receipt"], m["b"]), ("Receipt ready: Corner Mart", "3 items to check.", id_, ""))
        self.assertNotIn(b"Corner", body)
        self.assertEqual((head["content-encoding"], head["ttl"]), ("aes128gcm", "86400"))
        # the signature proves it's from the key the browser subscribed with
        t, k = (v.split("=", 1)[1] for v in head["authorization"].removeprefix("vapid ").split(","))
        self.assertEqual(k, u("GET", "push")[1]["key"])
        h, c, sig = t.split(".")
        raw = self.push.unb64(sig)
        self.push.load_public(self.push.unb64(k)).verify(encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")),
                                                        f"{h}.{c}".encode(), ec.ECDSA(hashes.SHA256()))
        claims = json.loads(self.push.unb64(c))
        self.assertEqual(claims["aud"], f"http://127.0.0.1:{self.service.server_port}")
        self.assertLess(claims["exp"], time.time() + 86400)
        self.assertFalse([x for x in FakePush.got if x[0] == "/nob"])
        # all familiar, then a failure
        self.status(u("PUT", "receipts/" + id_, self.body(x, u.food, u.home, u.home)), 200)
        self.scan(u)
        self.assertEqual(self.read(key, auth, self.arrived("/nat", 2)[1][2])["body"], "Nothing new. Ready to save.")
        FakeOllama.reply["read"] = lambda b: "nonsense"
        self.scan(u)
        self.assertEqual(self.read(key, auth, self.arrived("/nat", 3)[2][2])["title"], "Receipt couldn't be read")

    def alerts(self, path, n):
        return [self.read(*k, b) for p, _, b in self.arrived(path, n) for k in [self.keys[path]]]

    def test_new_device_alerts(self):
        u = self.register("sid")
        self.keys = {}
        key, auth, _ = self.device(u, "sid")
        self.keys["/sid"] = (key, auth)
        phone = Client(self.port)
        phone.headers = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Mobile/15E148 Safari/604.1"}
        raw = phone.raw
        phone.raw = lambda m, p, b=None, h=None: raw(m, p, b, {**phone.headers, **(h or {})})
        self.status(phone.login("sid"), 200)
        m = self.alerts("/sid", 1)[0]
        self.assertEqual(m["title"], "New sign-in to Ledger")
        self.assertIn("Safari on iPhone signed in", m["body"])
        self.assertIn("If this wasn't you, change your password.", m["body"])
        device = [x for x in phone.set_cookie_all if "-device=" in x][0].split(";")[0]
        # the same browser again: no alert
        phone.cookie = device
        self.status(phone.login("sid"), 200)
        time.sleep(.5)
        self.assertEqual(len([x for x in FakePush.got if x[0] == "/sid"]), 1)
        # turned off: no alert for a new device; back on: alerts again
        self.status(u("PUT", "alerts", {"on": False}), 200)
        self.status(Client(self.port).login("sid"), 200)
        time.sleep(.5)
        self.assertEqual(len([x for x in FakePush.got if x[0] == "/sid"]), 1)
        self.status(u("PUT", "alerts", {"on": True}), 200)
        self.status(u("PUT", "alerts", {"on": "yes"}), 400)
        self.status(u("POST", "password", {"current": "sid-password-1", "password": "sid-password-2"}), 200)
        self.assertEqual(self.alerts("/sid", 2)[1]["title"], "Your Ledger password was changed")
        temp = self.status(self.admin("POST", f"people/{u.id}/reset", {"current": "anna-password-1"}), 200)["password"]
        self.assertEqual(self.alerts("/sid", 3)[2]["title"], "Your Ledger password was reset")

    def test_devices_come_and_go(self):
        u, v = self.register("opal"), self.register("otto")
        self.status(u("POST", "push/test"), 400)  # none yet
        _, _, sub = self.device(u, "opal")
        self.assertEqual(self.status(u("POST", "push/test"), 200)["sent"], 1)
        self.status(v("DELETE", "push", {"endpoint": sub["endpoint"]}), 200)  # someone else's: no effect
        self.assertEqual(self.status(u("POST", "push/test"), 200)["sent"], 1)
        FakePush.code = 410
        try:
            self.status(u("POST", "push/test"), 400)
        finally:
            FakePush.code = 201
        self.status(u("POST", "push/test"), 400)  # dropped after the service said it's gone
        self.device(u, "opal")
        self.device(v, "opal")  # someone else signs in on the same device
        self.status(u("POST", "push/test"), 400)
        self.assertEqual(self.status(v("POST", "push/test"), 200)["sent"], 1)
        self.status(self.admin("DELETE", "people/" + v.id), 200)
        self.assertEqual(self.db("SELECT count(*) FROM push WHERE user_id=?", v.id), [(0,)])

    def test_only_real_push_services(self):
        u = self.register("pru")
        _, _, good = self.device(u, "pru")
        for bad in ("http://fcm.googleapis.com/x", "https://example.com/x", "https://fcm.googleapis.com.evil.com/", "https://evil.com/.push.apple.com", "https://u:p@web.push.apple.com/",
                    "https://web.push.apple.com:8443/", "http://127.0.0.1:1/", "https://192.168.1.8/", "file:///etc/passwd", "https://push.apple.com.evil/", 5, "https://[::1/"):
            self.status(u("POST", "push", {"subscription": {**good, "endpoint": bad}}), 400)
        for ok in ("https://fcm.googleapis.com/fcm/send/x", "https://web.push.apple.com/x", "https://updates.push.services.mozilla.com/wpush/v2/x"):
            self.assertTrue(self.push.allowed(ok))
        for keys in ({}, {"p256dh": "AAAA", "auth": good["keys"]["auth"]}, {**good["keys"], "auth": "AAAA"}, None, "x"):
            self.status(u("POST", "push", {"subscription": {**good, "keys": keys}}), 400)
        self.status(u("POST", "push", {}), 400)
        self.status(Client(self.port)("GET", "push"), 401)


class Backups(Base):
    def cli(self, *args):
        return subprocess.run([sys.executable, str(ROOT / "server.py"), "restore", *args], capture_output=True, text=True,
                              env={**os.environ, "LEDGER_DB": self.path, "PYTHONDONTWRITEBYTECODE": "1"})

    def files(self):
        return sorted(os.listdir(self.tmp.name + "/backups"))

    def restart(self):
        type(self).proc, type(self).port = start(self.path)
        self.admin.port = self.port

    def wait_for(self, test):
        for _ in range(50):
            if test():
                return
            time.sleep(.1)
        self.fail("timed out")

    def test_daily_backup_pruning_and_restore(self):
        a, folder = self.admin, Path(self.tmp.name, "backups")
        u = self.register("bea")
        self.status(u("POST", "backup"), 403)
        self.status(u("GET", "backup"), 403)
        self.assertIsNone(u("GET", "state")[1]["backup"])

        # made automatically on start when today's is missing; only our own expired files are removed
        self.stop()
        folder.mkdir(exist_ok=True)
        keep = ["ledger-2020-01-01.db.txt", "ledger-notes.db", "photo.jpg"]
        for n in keep + ["ledger-2020-01-01.db", "ledger-2020-01-02-101010-before-upgrade.db"]:
            (folder / n).write_text("x")
            os.utime(folder / n, (1e9, 1e9))
        self.restart()
        today = time.strftime("ledger-%Y-%m-%d.db")
        self.wait_for(lambda: self.files() == sorted(keep + [today]))
        self.assertEqual(os.stat(folder / today).st_mode & 0o777, 0o600)

        # "back up now" refreshes today's copy
        tx = self.spend(a, self.category(a))
        s = self.status(a("POST", "backup"), 200)
        self.assertEqual((s["count"], s["error"], s["stale"]), (1, None, False))

        # lose data, then restore
        self.status(a("DELETE", "transactions/" + tx), 200)
        self.spend(a, self.category(a), note="after")
        self.assertIn(today, self.cli().stdout)
        self.stop()
        bad = Path(self.tmp.name, "bad.db")
        bad.write_text("not a database")
        self.assertNotEqual(self.cli(str(bad)).returncode, 0)
        done = self.cli(str(folder / today))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.restart()
        self.status(a.month(), 401)  # signed out
        self.status(a.login("anna"), 200)
        self.assertEqual([t["id"] for t in a.month()[1]["transactions"]], [tx])
        saved = [f for f in self.files() if "before-restore" in f]
        self.assertEqual(len(saved), 1)

        # and the restore itself can be undone
        self.stop()
        self.assertEqual(self.cli(str(folder / saved[0])).returncode, 0)
        self.restart()
        self.status(a.login("anna"), 200)
        self.assertEqual([t["note"] for t in a.month()[1]["transactions"]], ["after"])

    def test_failure_is_reported_and_keeps_old_backups(self):
        with tempfile.TemporaryDirectory() as d:
            blocked = d + "/file"
            Path(blocked).write_text("in the way")
            p, port = start(self.path.replace("test.db", "other.db"), LEDGER_BACKUP_DIR=blocked)
            try:
                c = Client(port)
                self.status(c("POST", "register", {"username": "pat", "name": "Pat", "password": "pat-password-1"}), 200)
                self.status(c("POST", "backup"), 500)
                self.status(c.month(), 200)  # the app keeps working
            finally:
                p.terminate()
                p.wait()

    def test_can_be_turned_off(self):
        with tempfile.TemporaryDirectory() as d:
            p, port = start(d + "/x.db", LEDGER_BACKUP_DAYS="0")
            try:
                c = Client(port)
                c("POST", "register", {"username": "pat", "name": "Pat", "password": "pat-password-1"})
                self.assertEqual(c("GET", "state")[1]["backup"], {"on": False})
                self.assertFalse(os.path.exists(d + "/backups"))
            finally:
                p.terminate()
                p.wait()


class Limits(Base):
    def test_own_sign_in_does_not_reset_guessing(self):
        self.register("pal")
        c = Client(self.port)
        codes = []
        for i in range(30):
            codes.append(c.login(f"victim{i}", "x" * 12)[0])
            c.login("pal")
        self.assertEqual(codes[0], 403)
        self.assertIn(429, codes)

    def test_many_good_sign_ins_are_fine(self):
        self.register("quin")
        self.assertEqual({Client(self.port).login("quin")[0] for _ in range(30)}, {200})


class Sessions(Base):
    def age(self, days, field="used"):
        self.stop()
        c = sqlite3.connect(self.path)
        c.execute(f"UPDATE sessions SET {field}={field}-?", (days * 86400,))
        c.commit()
        c.close()
        type(self).proc, type(self).port = start(self.path)
        for u in self.users:
            u.port = self.port

    def tearDown(self):
        self.admin.port = self.port
        self.admin.login("anna")  # it may have gone idle in the test

    def test_idle_devices_sign_in_again(self):
        a, b = self.register("ida"), Client(self.port)
        self.status(b.login("ida"), 200)
        self.users = [a, b, self.admin]
        self.age(13)
        self.status(a.month(), 200)  # used: the clock starts again
        self.age(2)
        self.status(a.month(), 200)
        self.status(b.month(), 401)  # 15 days unused
        self.status(b.login("ida"), 200)
        self.status(b.month(), 200)

    def test_thirty_days_at_most(self):
        a = self.register("ivo")
        self.users = [a, self.admin]
        self.age(31, "expires")
        self.status(a.month(), 401)

    def test_device_cookie(self):
        c = Client(self.port)
        self.register("ike")
        self.status(c.login("ike"), 200)
        got = [x for x in c.set_cookie_all if "-device=" in x][0]
        self.assertIn("HttpOnly", got)
        self.assertIn("Max-Age=31536000", got)
        self.assertIn("SameSite=Strict", got)
        sys.path.insert(0, str(ROOT))
        sys.dont_write_bytecode = True
        import server
        for agent, want in (("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Mobile/15E148 Safari/604.1", "Safari on iPhone"),
                            ("Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/130.0 Mobile Safari/537.36", "Chrome on Android"),
                            ("Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 Chrome/130.0 Safari/537.36 Edg/130.0", "Edge on Windows"),
                            ("Mozilla/5.0 (Macintosh) Gecko/20100101 Firefox/132.0", "Firefox on Mac"), ("", "A browser"), (None, "A browser")):
            self.assertEqual(server.device_name(agent), want)


class TwoFactor(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        sys.path.insert(0, str(ROOT))
        sys.dont_write_bytecode = True
        import twofactor
        cls.tf = twofactor

    def tearDown(self):
        self.admin.port = self.port
        self.admin.login("anna")
        if self.admin("GET", "state")[1].get("require_2fa"):
            c = sqlite3.connect(self.path)
            c.execute("DELETE FROM config WHERE key='require_2fa'")
            c.commit()
            c.close()

    def now_code(self, secret, ahead=0):
        return self.tf.code_at(self.tf.raw(secret), int(time.time() // 30) + ahead)

    def turn_on(self, u, password=None):
        r = self.status(u("POST", "2fa/start", {"current": password or u.name + "-password-1"}), 200)
        self.assertTrue(r["link"].startswith("otpauth://totp/Ledger%20%28dev%29%3A") and f"secret={r['secret']}" in r["link"])
        self.status(u("POST", "2fa/confirm", {"code": "000000" if self.now_code(r["secret"]) != "000000" else "111111"}), 403)
        step = int(time.time() // 30)  # the window the code is from, which can end during a test
        codes = self.status(u("POST", "2fa/confirm", {"code": self.tf.code_at(self.tf.raw(r["secret"]), step)}), 200)["backup"]
        self.assertEqual((len(codes), len(set(codes))), (10, 10))
        u.secret, u.backup, u.step = r["secret"], codes, step
        return u

    def user(self, name):
        u = self.register(name)
        u.name = name
        return u

    def sign_in(self, name, password=None, client=None):
        c = client or Client(self.port)
        r = self.status(c.login(name, password), 200)
        return c, r

    def test_standard_examples(self):
        """RFC 6238, appendix B (SHA-1, 8 digits)."""
        key = b"12345678901234567890"
        for t, want in ((59, "94287082"), (1111111109, "07081804"), (1111111111, "14050471"), (1234567890, "89005924"), (2000000000, "69279037"), (20000000000, "65353130")):
            self.assertEqual(self.tf.code_at(key, t // 30, 8), want)

    def test_signing_in(self):
        u = self.turn_on(self.user("tia"))
        self.assertTrue(u("GET", "state")[1]["user"]["totp_on"])
        c, r = self.sign_in("tia")
        self.assertEqual(set(r), {"two_factor", "ticket"})
        self.status(c.month(), 401)  # not signed in yet
        self.status(c("POST", "login/code", {"ticket": r["ticket"], "code": "12345"}), 403)
        self.status(c("POST", "login/code", {"ticket": "nope", "code": self.now_code(u.secret)}), 410)
        # the code just used to turn it on can't be used again; the next one can
        used, nxt = (self.tf.code_at(self.tf.raw(u.secret), u.step + n) for n in (0, 1))
        self.status(c("POST", "login/code", {"ticket": r["ticket"], "code": used}), 403)
        self.status(c("POST", "login/code", {"ticket": r["ticket"], "code": nxt}), 200)
        self.status(c.month(), 200)
        self.status(c("POST", "login/code", {"ticket": r["ticket"], "code": nxt}), 410)  # tickets work once
        # backup codes, once each, in any case and with or without the dash
        c2, r = self.sign_in("tia")
        self.status(c2("POST", "login/code", {"ticket": r["ticket"], "code": u.backup[0].upper().replace("-", "")}), 200)
        c3, r = self.sign_in("tia")
        self.status(c3("POST", "login/code", {"ticket": r["ticket"], "code": u.backup[0]}), 403)
        self.status(c3("POST", "login/code", {"ticket": r["ticket"], "code": u.backup[1]}), 200)
        # wrong password never gets as far as a code
        self.status(Client(self.port).login("tia", "wrong-password"), 403)

    def test_remembered_device(self):
        u = self.turn_on(self.user("ron2"))
        c, r = self.sign_in("ron2")
        self.status(c("POST", "login/code", {"ticket": r["ticket"], "code": self.now_code(u.secret, 1), "remember": True}), 200)
        self.status(c("POST", "logout"), 200)
        _, r = self.sign_in("ron2", client=c)
        self.assertEqual(r, {"ok": True})  # no code needed here
        _, r = self.sign_in("ron2")
        self.assertIn("ticket", r)  # but elsewhere it is
        self.status(u("POST", "password", {"current": "ron2-password-1", "password": "ron2-password-2"}), 200)
        _, r = self.sign_in("ron2", "ron2-password-2", client=c)
        self.assertIn("ticket", r)  # a password change forgets remembered devices

    def test_turning_off_and_new_backup_codes(self):
        u = self.turn_on(self.user("ula"))
        self.status(u("POST", "2fa/off", {"current": "wrong-pass-1", "code": u.backup[0]}), 403)
        self.status(u("POST", "2fa/off", {"current": "ula-password-1", "code": "123"}), 403)
        old = u.backup
        new = self.status(u("POST", "2fa/backup", {"current": "ula-password-1"}), 200)["backup"]
        self.status(u("POST", "2fa/off", {"current": "ula-password-1", "code": old[0]}), 403)
        self.status(u("POST", "2fa/off", {"current": "ula-password-1", "code": new[0]}), 200)
        self.assertFalse(u("GET", "state")[1]["user"]["totp_on"])
        self.assertEqual(self.sign_in("ula")[1], {"ok": True})
        self.status(u("POST", "2fa/backup", {"current": "ula-password-1"}), 400)

    def test_encrypted_account_and_recovery(self):
        u = self.register("val", encrypt=True)
        u.name = "val"
        self.turn_on(u)
        raw = self.on_disk()
        self.assertNotIn(u.secret.encode(), raw)
        self.assertNotIn(base64.b32decode(u.secret + "=" * (-len(u.secret) % 8)), raw)
        c = Client(self.port)
        self.status(c("POST", "recover", {"username": "val", "password": "val-password-2", "recovery": u.reg["recovery"]}), 200)
        self.assertFalse(c("GET", "state")[1]["user"]["totp_on"])  # lost phone: the recovery code gets you back in
        self.assertEqual(self.sign_in("val", "val-password-2")[1], {"ok": True})

    def test_required_for_everyone(self):
        a, u = self.admin, self.user("wyn")
        self.status(a("PUT", "2fa/require", {"required": True, "current": "anna-password-1"}), 400)  # admin first
        self.status(u("PUT", "2fa/require", {"required": True, "current": "wyn-password-1"}), 403)
        a.name = "anna"
        self.turn_on(a, "anna-password-1")
        self.status(a("PUT", "2fa/require", {"required": True, "current": "anna-password-1"}), 200)
        st = u("GET", "state")[1]
        self.assertEqual((st["require_2fa"], st["user"]["must_2fa"]), (True, True))
        self.status(u.month(), 428)
        self.status(u("POST", "transactions", {}), 428)
        self.turn_on(u)  # setting it up is allowed
        self.status(u.month(), 200)
        self.status(u("POST", "2fa/off", {"current": "wyn-password-1", "code": u.backup[0]}), 403)  # can't turn it off now
        # the administrator can turn it off for someone who's lost their phone
        self.status(u("DELETE", f"people/{a.id}/2fa", {"current": "wyn-password-1"}), 403)
        self.status(a("DELETE", f"people/{u.id}/2fa", {"current": "wrong-pass-1"}), 403)
        self.status(a("DELETE", f"people/{u.id}/2fa", {"current": "anna-password-1"}), 200)
        self.status(a("DELETE", f"people/{u.id}/2fa", {"current": "anna-password-1"}), 400)
        c, r = self.sign_in("wyn")
        self.assertEqual(r, {"ok": True})
        self.status(c.month(), 428)  # straight back to setting it up
        self.assertEqual([p["totp_on"] for p in a("GET", "people")[1]["people"] if p["id"] == u.id], [0])
        self.status(a("PUT", "2fa/require", {"required": False, "current": "anna-password-1"}), 200)
        self.status(c.month(), 200)

    def test_setup_needs_password_and_expires(self):
        u = self.user("xia")
        self.status(u("POST", "2fa/start", {"current": "wrong-pass-1"}), 403)
        self.status(u("POST", "2fa/confirm", {"code": "123456"}), 410)


class AccountThrottle(Base):
    def test_across_addresses_and_restarts(self):
        self.register("zed2")
        tries = [Client(self.port) for _ in range(14)]
        codes = []
        for n, c in enumerate(tries):
            c.headers = {"X-Forwarded-For": f"10.0.0.{n}"}
            raw = c.raw
            c.raw = lambda m, p, b=None, h=None, c=c, raw=raw: raw(m, p, b, {**c.headers, **(h or {})})
            codes.append(c.login("zed2", "wrong-password")[0])
        self.assertEqual(codes[:10], [403] * 10)
        self.assertEqual(set(codes[10:]), {429})  # ten free tries, then a wait, whatever the address
        self.assertEqual(tries[13].login("zed2")[0], 429)  # even with the right password, until the wait is over
        self.stop()
        type(self).proc, type(self).port = start(self.path)
        self.admin.port = self.port
        self.assertEqual(Client(self.port).login("zed2")[0], 429)  # kept across a restart
        c = sqlite3.connect(self.path)
        c.execute("UPDATE throttle SET last=last-3600")
        c.commit()
        c.close()
        self.assertEqual(Client(self.port).login("zed2")[0], 200)
        self.assertEqual(Client(self.port).login("zed2", "wrong-password")[0], 403)  # and a success starts afresh

    def test_unknown_names_behave_the_same(self):
        codes = []
        for n in range(12):
            c = Client(self.port)
            c.headers = {"X-Forwarded-For": f"10.1.0.{n}"}
            raw = c.raw
            c.raw = lambda m, p, b=None, h=None, c=c, raw=raw: raw(m, p, b, {**c.headers, **(h or {})})
            codes.append(c.login("nobody-at-all", "wrong-password")[0])
        self.assertEqual(codes[-1], 429)


class Upgrades(unittest.TestCase):
    def old_db(self, d, with_data):
        """A v0.1 database."""
        p = d + "/old.db"
        c = sqlite3.connect(p)
        c.executescript("""CREATE TABLE categories(id INTEGER PRIMARY KEY, name TEXT, icon TEXT, limit_cents INTEGER, archived INTEGER);
            CREATE TABLE transactions(id INTEGER PRIMARY KEY, date TEXT, kind TEXT, amount_cents INTEGER, category_id INTEGER REFERENCES categories(id), note TEXT);
            INSERT INTO categories VALUES(1,'Food','',0,0); PRAGMA user_version=1;""")
        if with_data:
            c.execute("INSERT INTO transactions VALUES(1,'2026-11-01','expense',5,1,'')")
        c.commit()
        c.close()
        return p

    def test_from_empty_v01(self):
        with tempfile.TemporaryDirectory() as d:
            p, port = start(self.old_db(d, False))
            try:
                self.assertTrue(Client(port)("GET", "state")[1]["first_run"])
                self.assertIn("before-upgrade", os.listdir(d + "/backups")[0])
            finally:
                p.terminate()
                p.wait()

    def test_refuses_to_discard_v01_data(self):
        with tempfile.TemporaryDirectory() as d:
            path = self.old_db(d, True)
            with self.assertRaises(RuntimeError):
                start(path)
            c = sqlite3.connect(path)
            self.assertEqual(c.execute("SELECT count(*) FROM transactions").fetchone()[0], 1)
            c.close()


if __name__ == "__main__":
    unittest.main()


class ProxyTrust(unittest.TestCase):
    """Forwarded headers count only from this machine or LEDGER_PROXY_IP; LEDGER_BIND opens Ledger to the network."""

    def via(self, proxy_ip):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # no packets are sent; this finds the machine's own network address
            me = s.getsockname()[0]
        if me.startswith("127."):
            self.skipTest("needs a network address")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p, port = start(tmp.name + "/t.db", LEDGER_BIND="0.0.0.0", LEDGER_PROXY_IP=proxy_ip)
        self.addCleanup(p.wait)
        self.addCleanup(p.terminate)
        c = http.client.HTTPConnection(me, port, timeout=10)
        c.request("GET", "/api/state", headers={"X-Ledger": "1", "Host": "localhost", "X-Forwarded-Proto": "https"})
        r = c.getresponse()
        body = json.loads(r.read())
        c.close()
        return me, body["https"]

    def test_stranger_is_not_trusted(self):
        self.assertFalse(self.via("")[1])

    def test_named_proxy_is_trusted(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            me = s.getsockname()[0]
        self.assertTrue(self.via(me)[1])


class Logs(unittest.TestCase):
    def test_request_log_keeps_searches_out(self):
        with tempfile.TemporaryDirectory() as d:
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            out = open(d + "/log", "w")
            DBS[port] = d + "/t.db"
            p = subprocess.Popen([sys.executable, str(ROOT / "server.py")], stdout=out, stderr=subprocess.STDOUT,
                                 env={**os.environ, "LEDGER_ENV": "dev", "LEDGER_PORT": str(port), "LEDGER_DB": d + "/t.db", "LEDGER_BACKUP_DAYS": "0", "PYTHONDONTWRITEBYTECODE": "1"})
            try:
                for _ in range(100):
                    try:
                        socket.create_connection(("127.0.0.1", port), 1).close()
                        break
                    except OSError:
                        time.sleep(.1)
                u = Client(port)
                u("POST", "register", {"username": "lou", "name": "Lou", "password": "lou-password-1"})
                u("GET", "search?q=secret+words+here")
                u("GET", "health")
                u.raw("GET", "/api/month?m=" + "9" * 9)  # a bad month: a 400, logged
                for _ in range(100):  # each line is written just after its answer is sent
                    with open(d + "/log") as f:
                        if all(x in f.read() for x in ("GET /api/search 200", "GET /api/month 400")):
                            break
                    time.sleep(.05)
            finally:
                p.terminate()
                p.wait()
                out.close()
            with open(d + "/log") as f:
                log = f.read()
            self.assertIn("GET /api/search 200", log)
            self.assertNotIn("secret", log)
            self.assertNotIn("/api/health", log)  # only when slow or failing
            self.assertRegex(log, r"POST /api/register 200 \d+ms [\d.]+KB 127\.0\.0\.1")
            self.assertNotIn("lou-password", log)
            self.assertRegex(log, r"No accounts yet\. Setup code for the first account: [A-Z2-9]{4}-[A-Z2-9]{4}-[A-Z2-9]{4}")


class SetupCode(unittest.TestCase):
    """The first account needs the code from the server's log, so a stranger can't claim a new server."""

    def test_first_account_needs_the_code(self):
        with tempfile.TemporaryDirectory() as d:
            p, port = start(d + "/x.db")
            try:
                code, u = setup_code(port), Client(port)
                self.assertRegex(code, r"^[A-Z2-9]{4}-[A-Z2-9]{4}-[A-Z2-9]{4}$")
                body = {"username": "pat", "name": "Pat", "password": "pat-password-1"}
                for wrong in ("", code[:-1], None):  # more would hit the sign-up throttle, which guards the code too
                    self.assertEqual(u("POST", "register", {**body, "setup": wrong})[0], 403, wrong)
                self.assertTrue(u("GET", "state")[1]["first_run"])
                # spaces, dashes and lower case are fine
                self.assertEqual(u("POST", "register", {**body, "setup": " " + code.lower().replace("-", " ") + " "})[0], 200)
                self.assertEqual(setup_code(port), "")  # used up
                self.assertTrue(u("GET", "state")[1]["user"]["is_admin"])
                # the command line says there are accounts now
                out = subprocess.run([sys.executable, str(ROOT / "server.py"), "setup-code"], capture_output=True, text=True,
                                     env={**os.environ, "LEDGER_ENV": "dev", "LEDGER_DB": d + "/x.db", "PYTHONDONTWRITEBYTECODE": "1"}).stdout
                self.assertIn("There are accounts already", out)
            finally:
                p.terminate()
                p.wait()

    def test_command_line_shows_the_same_code(self):
        with tempfile.TemporaryDirectory() as d:
            p, port = start(d + "/x.db")
            try:
                out = subprocess.run([sys.executable, str(ROOT / "server.py"), "setup-code"], capture_output=True, text=True,
                                     env={**os.environ, "LEDGER_ENV": "dev", "LEDGER_DB": d + "/x.db", "PYTHONDONTWRITEBYTECODE": "1"}).stdout
                self.assertEqual(out.strip(), "Setup code for the first account: " + setup_code(port))
            finally:
                p.terminate()
                p.wait()


class ProxyOnly(unittest.TestCase):
    """LEDGER_PROXY_ONLY and LEDGER_PROXY_SECRET. This machine's network address stands in for a stranger, or the proxy."""

    def setUp(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # no packets are sent; this finds the machine's own network address
            self.me = s.getsockname()[0]
        if self.me.startswith("127."):
            self.skipTest("needs a network address")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def serve(self, **env):
        p, port = start(self.tmp.name + f"/{len(env)}{id(env)}.db", **{"LEDGER_BIND": "0.0.0.0", **env})
        self.addCleanup(p.wait)
        self.addCleanup(p.terminate)
        return port

    def get(self, host, port, path="/api/state", **headers):
        c = http.client.HTTPConnection(host, port, timeout=10)
        c.request("GET", path, headers={"X-Ledger": "1", "Host": "localhost", **headers})
        r = c.getresponse()
        body = r.read().decode()
        c.close()
        return r.status, body

    def test_strangers_are_sent_to_the_web_address(self):
        port = self.serve(LEDGER_PROXY_ONLY="1", LEDGER_PROXY_IP="192.0.2.50", LEDGER_DOMAIN="budget.example.com")
        st, body = self.get(self.me, port, "/")
        self.assertEqual(st, 403)
        self.assertIn("Open Ledger at its web address", body)
        self.assertIn('href="https://budget.example.com/"', body)
        self.assertEqual(self.get(self.me, port, "/api/health")[0], 403)
        self.assertEqual(self.get("127.0.0.1", port, "/api/health")[0], 200)  # health checks run on the server itself

    def test_the_proxy_gets_through(self):
        port = self.serve(LEDGER_PROXY_ONLY="1", LEDGER_PROXY_IP=self.me)
        st, body = self.get(self.me, port, **{"X-Forwarded-Proto": "https"})
        self.assertEqual((st, json.loads(body)["https"]), (200, True))

    def test_shared_secret(self):
        secret = "s3cret-for-the-proxy-1234"
        port = self.serve(LEDGER_PROXY_ONLY="1", LEDGER_PROXY_IP=self.me, LEDGER_PROXY_SECRET=secret)
        self.assertEqual(self.get(self.me, port)[0], 403)
        self.assertEqual(self.get(self.me, port, **{"X-Ledger-Proxy": secret[:-1] + "x"})[0], 403)
        st, body = self.get(self.me, port, **{"X-Ledger-Proxy": secret, "X-Forwarded-Proto": "https"})
        self.assertEqual((st, json.loads(body)["https"]), (200, True))
        # without proxy-only, a wrong secret is served, but its forwarded headers aren't believed
        port = self.serve(LEDGER_PROXY_IP=self.me, LEDGER_PROXY_SECRET=secret)
        st, body = self.get(self.me, port, **{"X-Ledger-Proxy": "wrong-wrong-wrong-wrong", "X-Forwarded-Proto": "https"})
        self.assertEqual((st, json.loads(body)["https"]), (200, False))

    def test_settings_that_would_lock_everyone_out_stop_it_starting(self):
        for env, words in (({"LEDGER_PROXY_ONLY": "1", "LEDGER_BIND": "0.0.0.0"}, "needs LEDGER_PROXY_IP"),
                           ({"LEDGER_PROXY_IP": "proxy.lan"}, "should be the proxy's IP address"),
                           ({"LEDGER_PROXY_SECRET": "short"}, "at least 16 characters")):
            r = subprocess.run([sys.executable, str(ROOT / "server.py")], capture_output=True, text=True, timeout=30,
                               env={**os.environ, "LEDGER_ENV": "dev", "LEDGER_PORT": "1", "LEDGER_DB": self.tmp.name + "/x.db", "LEDGER_PROXY_IP": "", **env})
            self.assertNotEqual(r.returncode, 0, env)
            self.assertIn(words, r.stderr)
        # a proxy on this machine needs no address
        port = self.serve(LEDGER_PROXY_ONLY="1", LEDGER_BIND="127.0.0.1")
        self.assertEqual(self.get("127.0.0.1", port)[0], 200)


class AppLock(Base):
    def test_lock_and_unlock_with_password(self):
        u = self.register("lola")
        for bad in ("60", 61, -1, True):
            self.status(u("PUT", "lock", {"after": bad}), 400)
        self.status(u("POST", "lock"), 200)  # off: nothing happens
        self.status(u("GET", "month?m=2026-11"), 200)
        self.status(u("PUT", "lock", {"after": 0}), 200)
        self.assertEqual(u("GET", "state")[1]["user"]["lock_after"], 0)
        self.status(u("GET", "month?m=2026-11"), 200)  # just turned on: unlocked
        self.status(u("POST", "lock"), 200)
        self.assertEqual(self.status(u("GET", "month?m=2026-11"), 423)["error"], "Ledger is locked. Unlock it to carry on.")
        self.status(u("PUT", "settings", {"budget_cents": 1}), 423)
        self.status(u("PUT", "lock", {"after": None}), 423)  # the setting can't be turned off from a locked device
        me = u("GET", "state")[1]["user"]
        self.assertEqual((me["locked"], me["name"], me["passkeys"]), (True, "Lola", 0))
        self.assertNotIn("settings", me)  # nothing of the budget
        self.status(u("POST", "unlock", {"password": "wrong-password-1"}), 403)
        self.status(u("POST", "unlock", {"password": "lola-password-1"}), 200)
        self.status(u("GET", "month?m=2026-11"), 200)
        # another device of the same person has its own setting
        other = Client(self.port)
        self.status(other("POST", "login", {"username": "lola", "password": "lola-password-1"}), 200)
        self.status(other("POST", "lock"), 200)
        self.status(other("GET", "month?m=2026-11"), 200)
        # off again
        self.status(u("PUT", "lock", {"after": None}), 200)
        self.status(u("POST", "lock"), 200)
        self.status(u("GET", "month?m=2026-11"), 200)
        self.status(u("POST", "logout"), 200)

    def test_locked_after_a_restart(self):
        with tempfile.TemporaryDirectory() as d:
            p, port = start(d + "/x.db")
            u = Client(port)
            u("POST", "register", {"username": "rex", "name": "Rex", "password": "rex-password-1"})
            self.status(u("PUT", "lock", {"after": 300}), 200)
            self.status(u("GET", "month?m=2026-11"), 200)
            p.terminate()
            p.wait()
            p = subprocess.Popen([sys.executable, str(ROOT / "server.py")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 env={**os.environ, "LEDGER_ENV": "dev", "LEDGER_PORT": str(port), "LEDGER_DB": d + "/x.db", "LEDGER_BACKUP_DAYS": "0", "PYTHONDONTWRITEBYTECODE": "1"})
            try:
                for _ in range(100):
                    try:
                        socket.create_connection(("127.0.0.1", port), 1).close()
                        break
                    except OSError:
                        time.sleep(.1)
                self.status(u("GET", "month?m=2026-11"), 423)
                self.status(u("POST", "unlock", {"password": "rex-password-1"}), 200)
                self.status(u("GET", "month?m=2026-11"), 200)
            finally:
                p.terminate()
                p.wait()


class TemporaryCategories(unittest.TestCase):
    """A trip's category: gone after its last month, still there in the months it was used. Time passes between servers."""

    def test_a_trip(self):
        with tempfile.TemporaryDirectory() as d:
            db = d + "/x.db"
            p, port = start(db, LEDGER_TEST_TODAY="2026-11-15")
            u = Client(port)
            try:
                u("POST", "register", {"username": "tia", "name": "Tia", "password": "tia-password-1"})
                add = lambda **b: u("POST", "categories?today=2026-11-15", {"name": "x", "icon": "", "limit_cents": 0, **b})
                trip = self.ok(add(name="Maui", icon="🏖️", limit_cents=150000, until="2026-11"))["id"]
                kid = self.ok(add(name="Snorkel", parent=trip))["id"]
                for bad in ({"until": "2026-10"}, {"until": "soon"}, {"until": "2026-13"}, {"parent": trip, "until": "2026-12"}):
                    self.assertEqual(add(**bad)[0], 400, bad)
                food = self.ok(add(name="Food"))["id"]
                gone = self.ok(add(name="Old trip", until="2026-11"))["id"]
                self.ok(u("DELETE", f"categories/{gone}?today=2026-11-15"))  # removed by hand
                self.ok(u("POST", "transactions?today=2026-11-15", {"kind": "expense", "amount_cents": 42000, "category_id": trip, "date": "2026-11-10", "note": "Flights"}))
                cats = {c["id"]: c for c in u("GET", "month?m=2026-11&today=2026-11-15")[1]["categories"]}
                self.assertEqual((cats[trip]["until"], cats[trip]["archived"]), ("2026-11", False))
            finally:
                p.terminate()
                p.wait()
            # December
            p, port = start(db, LEDGER_TEST_TODAY="2026-12-03")
            cookie, u = u.cookie, Client(port)
            u.cookie = cookie
            try:
                cats = {c["id"]: c for c in u("GET", "month?m=2026-12&today=2026-12-03")[1]["categories"]}
                self.assertEqual((cats[trip]["archived"], cats[trip]["ended"], cats[trip]["archived_m"]), (True, True, "2026-12"))
                self.assertEqual((cats[kid]["archived"], cats[kid]["ended"]), (True, True))  # its sub-categories end with it
                self.assertFalse(cats[food]["archived"])
                nov = u("GET", "month?m=2026-11&today=2026-12-03")[1]
                self.assertEqual([t["amount_cents"] for t in nov["transactions"] if t["category_id"] == trip], [42000])  # still in its month
                # the trip runs long: extended, it's back, with its sub-category
                self.ok(u("PUT", f"categories/{trip}?today=2026-12-03", {"name": "Maui", "icon": "🏖️", "limit_cents": 150000, "until": "2027-01"}))
                cats = {c["id"]: c for c in u("GET", "month?m=2026-12&today=2026-12-03")[1]["categories"]}
                self.assertEqual((cats[trip]["archived"], cats[trip]["until"], "ended" in cats[trip]), (False, "2027-01", False))
                self.assertFalse(cats[kid]["archived"])
                self.assertTrue(cats[gone]["archived"])  # removed by hand: stays removed
                # and made ordinary again
                self.ok(u("PUT", f"categories/{trip}?today=2026-12-03", {"name": "Maui", "icon": "🏖️", "limit_cents": 150000, "until": None}))
                self.assertNotIn("until", {c["id"]: c for c in u("GET", "month?m=2026-12&today=2026-12-03")[1]["categories"]}[trip])
            finally:
                p.terminate()
                p.wait()

    def ok(self, r):
        self.assertEqual(r[0], 200, r[1])
        return r[1]
