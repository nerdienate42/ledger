# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 The Ledger authors
"""Server tests. Each class runs the real server on a free port with a throwaway database.

Run from the project folder: python3 -m unittest discover -s tests
"""
import http.client
import io
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def start(db, **env):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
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
        h = {"X-Ledger": "1", "Cookie": self.cookie, **({"X-Forwarded-Proto": "https"} if self.https else {}), **(headers or {})}
        c.request(method, path, body, h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r, data

    def __call__(self, method, path, body=None):
        r, data = self.raw(method, "/api/" + path, json.dumps(body or {}))
        if r.getheader("Set-Cookie"):
            self.set_cookie = r.getheader("Set-Cookie")
            self.cookie = self.set_cookie.split(";")[0]
        return r.status, json.loads(data) if data else {}

    def me(self):
        return self("GET", "state")[1]["user"]

    def shared(self):
        return {x["id"]: x for x in self("GET", "state")[1]["shared"]}

    def month(self, bid=""):
        return self("GET", "month?m=2026-11" + (f"&b={bid}" if bid else ""))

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
        raw = b"".join(Path(self.path + x).read_bytes() for x in ("", "-wal") if os.path.exists(self.path + x))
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
        self.assertEqual(u.month()[1]["settings"], {"budget_cents": 1000, "onboarded": True})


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
        self.status(a("DELETE", f"shared/{s}"), 200)
        self.status(b.month(s), 410)
        self.assertEqual(self.rows(s), [0, 0, 0, 0])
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

    def test_source_is_offered(self):
        r, data = Client(self.port).raw("GET", "/source.tar.gz")
        names = tarfile.open(fileobj=io.BytesIO(data)).getnames()
        self.assertIn("ledger/server.py", names)
        self.assertIn("ledger/LICENSE", names)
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
