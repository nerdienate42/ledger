#!/usr/bin/env python3
"""Ledger: an open-source personal budgeting app.

Everything personal is encrypted at rest. Each account has a random data key,
stored only wrapped: by the password, by the recovery code, and by each live
session token (which only the browser holds).
"""
import datetime as dt
import hashlib
import ipaddress
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ROOT = Path(__file__).resolve().parent
ENV = os.environ.get("LEDGER_ENV", "dev")
PORT = int(os.environ.get("LEDGER_PORT", "8081"))
DB = os.environ.get("LEDGER_DB", str(ROOT / "dev.db"))
HOSTS = set(os.environ.get("LEDGER_HOSTS", "localhost,ledger,ledger.local,ledger.lan").split(","))
COOKIE = f"__Host-ledger-{ENV}"
SESSION_DAYS = 30
INVITE_DAYS = 7
MAX_CENTS = 10**11


# ---------- database ----------
def connect():
    c = sqlite3.connect(DB, timeout=10, isolation_level=None)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA secure_delete=ON")
    return c


@contextmanager
def writing(c):
    c.execute("BEGIN IMMEDIATE")
    try:
        yield
        c.execute("COMMIT")
    except BaseException:
        c.execute("ROLLBACK")
        raise


def m1(c):
    """v0.1 schema; superseded by m2."""


def m2(c):
    has = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "transactions" in has:  # unencrypted v0.1 tables: only drop them if nothing was entered
        if c.execute("SELECT 1 FROM transactions UNION SELECT 1 FROM categories WHERE limit_cents>0").fetchone():
            raise SystemExit("v0.1 data present; refusing to discard it")
        c.execute("DROP TABLE transactions")
        c.execute("DROP TABLE categories")
    for sql in (
        """CREATE TABLE users(id TEXT PRIMARY KEY, username TEXT NOT NULL UNIQUE, is_admin INTEGER NOT NULL,
             created TEXT NOT NULL, salt BLOB NOT NULL, wrapped BLOB NOT NULL,
             rsalt BLOB NOT NULL, rwrapped BLOB NOT NULL, settings BLOB NOT NULL)""",
        """CREATE TABLE sessions(hash BLOB PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
             wrapped BLOB NOT NULL, expires INTEGER NOT NULL)""",
        """CREATE TABLE invites(id TEXT PRIMARY KEY, hash BLOB NOT NULL UNIQUE, expires INTEGER NOT NULL)""",
        """CREATE TABLE categories(id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
             data BLOB NOT NULL)""",
        """CREATE TABLE transactions(id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
             month TEXT NOT NULL, data BLOB NOT NULL)""",
        "CREATE INDEX cat_user ON categories(user_id)",
        "CREATE INDEX tx_user_month ON transactions(user_id, month)",
    ):
        c.execute(sql)


# Append new migrations; never edit one that has been deployed.
MIGRATIONS = [m1, m2]


def init_db():
    with closing(connect()) as c:
        c.execute("PRAGMA journal_mode=WAL")
        with writing(c):
            v = c.execute("PRAGMA user_version").fetchone()[0]
            for i, fn in enumerate(MIGRATIONS[v:], v + 1):
                fn(c)
                c.execute(f"PRAGMA user_version={i}")
            c.execute("DELETE FROM sessions WHERE expires<?", (int(time.time()),))


# ---------- crypto ----------
KDF_SLOTS = threading.BoundedSemaphore(2)  # each derivation uses ~64 MB


def kdf(secret, salt):
    with KDF_SLOTS:
        return hashlib.scrypt(secret.encode(), salt=salt, n=2**16, r=8, p=1, maxmem=2**27, dklen=32)


def seal(key, raw, aad):
    nonce = os.urandom(12)
    return nonce + AESGCM(key).encrypt(nonce, raw, aad.encode())


def unseal(key, blob, aad):
    return AESGCM(key).decrypt(blob[:12], blob[12:], aad.encode())


def seal_json(key, obj, aad):
    return seal(key, json.dumps(obj).encode(), aad)


def open_json(key, blob, aad):
    return json.loads(unseal(key, blob, aad))


def sha(s):
    return hashlib.sha256(s.encode()).digest()


def new_id():
    return secrets.token_hex(8)


def new_recovery():
    s = "".join(secrets.choice("ABCDEFGHJKMNPQRSTUVWXYZ23456789") for _ in range(24))
    return "-".join(s[i:i + 4] for i in range(0, 24, 4))


def norm_recovery(s):
    return re.sub(r"[^A-Z0-9]", "", s.upper())


# ---------- validation ----------
class Bad(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.code = code


def cents(v, minimum=0):
    if type(v) is not int or not minimum <= v <= MAX_CENTS:
        raise Bad("Enter a valid amount.")
    return v


def text(v, limit, required=False):
    v = v.strip() if isinstance(v, str) else ""
    if not v and required:
        raise Bad("Enter a name.")
    if len(v) > limit:
        raise Bad("That text is too long.")
    return v


def username(b):
    u = b.get("username")
    u = u.strip().lower() if isinstance(u, str) else ""
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{1,31}", u):
        raise Bad("Usernames are 2 to 32 letters, numbers, dots or dashes.")
    return u


def secret(b, key):
    v = b.get(key)
    if not isinstance(v, str) or not 0 < len(v) <= 200:
        raise Bad("Check the form and try again.")
    return v


def new_password(b):
    p = secret(b, "password")
    if len(p) < 10:
        raise Bad("Use a password of at least 10 characters.")
    return p


# ---------- rate limiting ----------
class Limiter:
    def __init__(self):
        self.lock, self.d = threading.Lock(), {}

    def attempt(self, *keys):
        """Count an attempt up front, so parallel guesses can't slip through."""
        now = time.time()
        with self.lock:
            if len(self.d) > 5000:
                self.d = {k: v for k, v in self.d.items() if v[1] > now - 3600}
            for key, _ in keys:
                n, at = self.d.get(key, (0, 0))
                free = dict(keys)[key]
                if n >= free and now - at < min(900, 15 * 2 ** min(n - free, 6)):
                    raise Bad("Too many attempts. Wait a few minutes and try again.", 429)
            for key, _ in keys:
                n, at = self.d.get(key, (0, 0))
                self.d[key] = (1 if now - at > 3600 else n + 1, now)

    def clear(self, *keys):
        with self.lock:
            for key, _ in keys:
                self.d.pop(key, None)


LIMIT = Limiter()


def limit_keys(ip, name):
    return [((ip, name), 5), ((ip,), 25)]


# ---------- accounts ----------
def start_session(c, uid, dek):
    token = secrets.token_urlsafe(32)
    c.execute("INSERT INTO sessions VALUES(?,?,?,?)",
              (sha("id:" + token), uid, seal(sha("key:" + token), dek, "session:" + uid),
               int(time.time()) + SESSION_DAYS * 86400))
    return token


def wrap(secret_, uid, kind, dek):
    salt = os.urandom(16)
    return salt, seal(kdf(secret_, salt), dek, f"{kind}:{uid}")


def unwrap(secret_, salt, blob, uid, kind):
    try:
        return unseal(kdf(secret_, salt), blob, f"{kind}:{uid}")
    except InvalidTag:
        return None


def register(h, c, b):
    name, pw = username(b), new_password(b)
    invite = b.get("invite") if isinstance(b.get("invite"), str) else ""
    keys = limit_keys(h.ip(), "register")
    LIMIT.attempt(*keys)

    def check():
        first = not c.execute("SELECT 1 FROM users").fetchone()
        if not first and not c.execute("SELECT 1 FROM invites WHERE hash=? AND expires>?",
                                       (sha(invite), int(time.time()))).fetchone():
            raise Bad("That invitation is invalid or has expired.", 403)
        if c.execute("SELECT 1 FROM users WHERE username=?", (name,)).fetchone():
            raise Bad("That username is taken.")
        return first
    check()
    uid, dek, code = new_id(), os.urandom(32), new_recovery()
    salt, wrapped = wrap(pw, uid, "password", dek)
    rsalt, rwrapped = wrap(norm_recovery(code), uid, "recovery", dek)
    with writing(c):
        first = check()
        c.execute("INSERT INTO users VALUES(?,?,?,?,?,?,?,?,?)",
                  (uid, name, int(first), dt.date.today().isoformat(), salt, wrapped, rsalt, rwrapped,
                   seal_json(dek, {"budget_cents": 0, "onboarded": False}, "settings:" + uid)))
        c.execute("DELETE FROM invites WHERE hash=?", (sha(invite),))
        h.set_token = start_session(c, uid, dek)
    LIMIT.clear(*keys)
    return {"recovery": code}


def login(h, c, b):
    name, pw = username(b), secret(b, "password")
    keys = limit_keys(h.ip(), name)
    LIMIT.attempt(*keys)
    u = c.execute("SELECT * FROM users WHERE username=?", (name,)).fetchone()
    dek = unwrap(pw, u["salt"], u["wrapped"], u["id"], "password") if u else kdf(pw, b"0" * 16) and None
    if not dek:
        raise Bad("Wrong username or password.", 403)
    with writing(c):
        h.set_token = start_session(c, u["id"], dek)
    LIMIT.clear(*keys)
    return {"ok": True}


def recover(h, c, b):
    name, pw, code = username(b), new_password(b), norm_recovery(secret(b, "recovery"))
    keys = limit_keys(h.ip(), name)
    LIMIT.attempt(*keys)
    u = c.execute("SELECT * FROM users WHERE username=?", (name,)).fetchone()
    dek = unwrap(code, u["rsalt"], u["rwrapped"], u["id"], "recovery") if u else kdf(code, b"0" * 16) and None
    if not dek:
        raise Bad("That username and recovery code don't match.", 403)
    new = new_recovery()
    salt, wrapped = wrap(pw, u["id"], "password", dek)
    rsalt, rwrapped = wrap(norm_recovery(new), u["id"], "recovery", dek)
    with writing(c):
        c.execute("UPDATE users SET salt=?,wrapped=?,rsalt=?,rwrapped=? WHERE id=?",
                  (salt, wrapped, rsalt, rwrapped, u["id"]))
        c.execute("DELETE FROM sessions WHERE user_id=?", (u["id"],))
        h.set_token = start_session(c, u["id"], dek)
    LIMIT.clear(*keys)
    return {"recovery": new}


def recheck(h, c, u, pw):
    keys = limit_keys(h.ip(), "recheck:" + u["id"])
    LIMIT.attempt(*keys)
    row = c.execute("SELECT salt,wrapped FROM users WHERE id=?", (u["id"],)).fetchone()
    dek = unwrap(pw, row["salt"], row["wrapped"], u["id"], "password")
    if not dek:
        raise Bad("Your current password is wrong.", 403)
    LIMIT.clear(*keys)
    return dek


def session_user(h, c):
    token = h.token()
    if not token:
        return None
    r = c.execute("""SELECT u.id,u.username,u.is_admin,u.settings,s.wrapped FROM sessions s JOIN users u ON u.id=s.user_id
                     WHERE s.hash=? AND s.expires>?""", (sha("id:" + token), int(time.time()))).fetchone()
    if not r:
        return None
    dek = unseal(sha("key:" + token), r["wrapped"], "session:" + r["id"])
    return {"id": r["id"], "username": r["username"], "is_admin": bool(r["is_admin"]), "dek": dek,
            "settings": open_json(dek, r["settings"], "settings:" + r["id"])}


# ---------- budget data ----------
def aad(table, u, id_):
    return f"{table}:{u['id']}:{id_}"


def get_row(c, u, table, id_):
    r = c.execute(f"SELECT * FROM {table} WHERE id=? AND user_id=?", (id_, u["id"])).fetchone()
    if not r:
        raise Bad("Not found.", 404)
    return open_json(u["dek"], r["data"], aad(table, u, id_))


def list_rows(c, u, table, where="", args=()):
    return [{"id": r["id"], **open_json(u["dek"], r["data"], aad(table, u, r["id"]))} for r in c.execute(
        f"SELECT * FROM {table} WHERE user_id=? {where} ORDER BY rowid", (u["id"], *args))]


def put_cat(c, u, obj, id_=None):
    new = id_ is None
    id_ = id_ or new_id()
    blob = seal_json(u["dek"], obj, aad("categories", u, id_))
    if new:
        c.execute("INSERT INTO categories VALUES(?,?,?)", (id_, u["id"], blob))
    else:
        c.execute("UPDATE categories SET data=? WHERE id=? AND user_id=?", (blob, id_, u["id"]))
    return id_


def parse_cat(b, parent):
    return {"name": text(b.get("name"), 40, True), "icon": text(b.get("icon"), 16),
            "limit_cents": cents(b.get("limit_cents", 0)), "parent": parent, "archived": False}


def add_cat(c, u, b):
    parent = b.get("parent")
    if parent is not None:
        p = get_row(c, u, "categories", parent if isinstance(parent, str) else "")
        if p["parent"] or p["archived"]:
            raise Bad("Sub-categories can't be nested further.")
    return put_cat(c, u, parse_cat(b, parent))


def parse_tx(c, u, b, current=None):
    kind = b.get("kind")
    if kind not in ("expense", "income"):
        raise Bad("Choose expense or income.")
    try:
        date = dt.date.fromisoformat(b["date"]).isoformat()
    except (KeyError, TypeError, ValueError):
        raise Bad("Choose a valid date.")
    cat = None
    if kind == "expense":
        cat = b.get("category_id")
        try:
            row = get_row(c, u, "categories", cat if isinstance(cat, str) else "")
        except Bad:
            raise Bad("Choose a category.")
        if row["archived"] and cat != current:
            raise Bad("Choose a category.")
    return {"date": date, "kind": kind, "amount_cents": cents(b.get("amount_cents"), 1),
            "category_id": cat, "note": text(b.get("note"), 120)}


def save_settings(c, u, **changes):
    u["settings"].update(changes)
    c.execute("UPDATE users SET settings=? WHERE id=?",
              (seal_json(u["dek"], u["settings"], "settings:" + u["id"]), u["id"]))


def route(h, c, method, path, q, b):
    key = (method, path)
    if key == ("GET", "/api/health"):
        c.execute("SELECT 1 FROM users")
        return {"ok": True, "env": ENV, "version": version()}
    if key == ("POST", "/api/register"):
        return register(h, c, b)
    if key == ("POST", "/api/login"):
        return login(h, c, b)
    if key == ("POST", "/api/recover"):
        return recover(h, c, b)

    u = session_user(h, c)
    if key == ("GET", "/api/state"):
        return {"env": ENV, "version": version(),
                "first_run": not c.execute("SELECT 1 FROM users").fetchone(),
                "user": u and {k: u[k] for k in ("id", "username", "is_admin", "settings")}}
    if not u:
        raise Bad("Please sign in.", 401)

    if key == ("POST", "/api/logout"):
        with writing(c):
            c.execute("DELETE FROM sessions WHERE hash=?", (sha("id:" + h.token()),))
        h.set_token = ""
        return {"ok": True}
    if key == ("POST", "/api/password"):
        pw = new_password(b)
        dek = recheck(h, c, u, secret(b, "current"))
        salt, wrapped = wrap(pw, u["id"], "password", dek)
        with writing(c):
            c.execute("UPDATE users SET salt=?,wrapped=? WHERE id=?", (salt, wrapped, u["id"]))
            c.execute("DELETE FROM sessions WHERE user_id=? AND hash<>?", (u["id"], sha("id:" + h.token())))
        return {"ok": True}
    if key == ("POST", "/api/recovery-code"):
        dek, code = recheck(h, c, u, secret(b, "current")), new_recovery()
        rsalt, rwrapped = wrap(norm_recovery(code), u["id"], "recovery", dek)
        with writing(c):
            c.execute("UPDATE users SET rsalt=?,rwrapped=? WHERE id=?", (rsalt, rwrapped, u["id"]))
        return {"recovery": code}
    if key == ("GET", "/api/month"):
        m = q.get("m", "")
        if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", m):
            raise Bad("Invalid month.")
        txs = list_rows(c, u, "transactions", "AND month=?", (m,))
        return {"settings": u["settings"], "categories": list_rows(c, u, "categories"),
                "transactions": sorted(txs[::-1], key=lambda t: t["date"], reverse=True)}
    if key == ("PUT", "/api/settings"):
        with writing(c):
            u = session_user(h, c)
            save_settings(c, u, budget_cents=cents(b.get("budget_cents")))
        return {"ok": True}
    if key == ("POST", "/api/onboard"):
        cats = b.get("categories")
        if not isinstance(cats, list) or len(cats) > 60 or not all(isinstance(x, dict) for x in cats):
            raise Bad("Invalid categories.")
        with writing(c):
            u = session_user(h, c)
            if u["settings"]["onboarded"]:
                raise Bad("Setup is already complete.")
            for x in cats:
                put_cat(c, u, parse_cat(x, None))
            save_settings(c, u, budget_cents=cents(b.get("budget_cents")), onboarded=True)
        return {"ok": True}
    if key == ("POST", "/api/transactions"):
        with writing(c):
            t, id_ = parse_tx(c, u, b), new_id()
            c.execute("INSERT INTO transactions VALUES(?,?,?,?)",
                      (id_, u["id"], t["date"][:7], seal_json(u["dek"], t, aad("transactions", u, id_))))
        return {"id": id_}
    if key == ("POST", "/api/categories"):
        with writing(c):
            return {"id": add_cat(c, u, b)}

    m = re.fullmatch(r"/api/(transactions|categories)/([0-9a-f]{16})", path)
    if m and method in ("PUT", "DELETE"):
        table, id_ = m.groups()
        with writing(c):
            old = get_row(c, u, table, id_)
            if table == "transactions" and method == "PUT":
                t = parse_tx(c, u, b, old["category_id"])
                c.execute("UPDATE transactions SET month=?,data=? WHERE id=?",
                          (t["date"][:7], seal_json(u["dek"], t, aad(table, u, id_)), id_))
            elif table == "transactions":
                c.execute("DELETE FROM transactions WHERE id=?", (id_,))
            elif method == "PUT":
                put_cat(c, u, {**parse_cat(b, old["parent"]), "archived": old["archived"]}, id_)
            else:  # archive, so past transactions keep their category
                for x in list_rows(c, u, "categories"):
                    if id_ in (x["id"], x["parent"]):
                        put_cat(c, u, {**{k: v for k, v in x.items() if k != "id"}, "archived": True}, x["id"])
        return {"ok": True}

    if path.startswith(("/api/people", "/api/invites")):
        if not u["is_admin"]:
            raise Bad("Only the administrator can do that.", 403)
        if key == ("GET", "/api/people"):
            return {"people": [dict(r) for r in c.execute("SELECT id,username,is_admin,created FROM users ORDER BY rowid")],
                    "invites": [dict(r) for r in c.execute("SELECT id,expires FROM invites WHERE expires>?", (int(time.time()),))]}
        with writing(c):
            if key == ("POST", "/api/invites"):
                code = secrets.token_urlsafe(16)
                c.execute("DELETE FROM invites WHERE expires<?", (int(time.time()),))
                c.execute("INSERT INTO invites VALUES(?,?,?)", (new_id(), sha(code), int(time.time()) + INVITE_DAYS * 86400))
                return {"code": code, "days": INVITE_DAYS}
            m = re.fullmatch(r"/api/(people|invites)/([0-9a-f]{16})", path)
            if m and method == "DELETE":
                if m[2] == u["id"]:
                    raise Bad("You can't remove your own account.")
                table = "users" if m[1] == "people" else "invites"
                if not c.execute(f"DELETE FROM {table} WHERE id=?", (m[2],)).rowcount:
                    raise Bad("Not found.", 404)
                return {"ok": True}
    raise Bad("Not found.", 404)


def version():
    v = ROOT / "VERSION"
    return v.read_text().strip() if v.exists() else "dev"


# ---------- http ----------
STATIC = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/theme.js": ("theme.js", "text/javascript"), "/app.css": ("app.css", "text/css"),
          "/icon.svg": ("icon.svg", "image/svg+xml"), "/manifest.json": ("manifest.json", "application/manifest+json")}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60
    set_token = None

    def ip(self):  # Only Caddy on this machine can reach us; it sets X-Forwarded-For.
        return self.headers.get("X-Forwarded-For", self.client_address[0]).split(",")[-1].strip()

    def token(self):
        try:
            m = SimpleCookie(self.headers.get("Cookie", "")).get(COOKIE)
        except CookieError:
            return None
        return m.value if m and len(m.value) < 100 else None

    def host_ok(self):
        host = re.sub(r":\d+$", "", self.headers.get("Host", "")).strip("[]").lower()
        try:
            ipaddress.ip_address(host)
            return True
        except ValueError:
            return host in HOSTS

    def send(self, code, body, ctype="application/json", cache="no-store"):
        self.send_response(code)
        for k, v in {"Content-Type": ctype + "; charset=utf-8", "Content-Length": str(len(body)),
                     "Cache-Control": cache, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                     "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                                "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"}.items():
            self.send_header(k, v)
        if self.set_token is not None and code == 200:
            age = SESSION_DAYS * 86400 if self.set_token else 0
            self.send_header("Set-Cookie", f"{COOKIE}={self.set_token}; Path=/; Max-Age={age}; Secure; HttpOnly; SameSite=Strict")
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def handle_any(self):
        self.set_token = None
        path, _, qs = self.path.partition("?")
        try:
            body = {}
            if self.command != "GET":
                # A custom header forces a CORS preflight, which is never granted: blocks CSRF.
                n = self.headers.get("Content-Length") or "0"
                if self.headers.get("X-Ledger") != "1" or not n.isdigit() or int(n) > 30000:
                    self.close_connection = True
                    raise Bad("Request refused.", 403)
                try:
                    body = json.loads(self.rfile.read(int(n)) or b"{}")
                except ValueError:
                    raise Bad("Invalid request.")
                if not isinstance(body, dict):
                    raise Bad("Invalid request.")
            if not self.host_ok():
                raise Bad("Unknown host name. Add it to LEDGER_HOSTS.", 403)
            if self.command == "GET" and path in STATIC:
                f, ctype = STATIC[path]
                return self.send(200, (ROOT / "static" / f).read_bytes(), ctype, "no-cache")
            q = dict(p.split("=", 1) for p in qs.split("&") if "=" in p)
            with closing(connect()) as c:
                out = route(self, c, self.command, path, q, body)
            code = 200
        except Bad as e:
            out, code = {"error": str(e)}, e.code
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True
            return
        except Exception as e:
            self.log_error("%r", e)
            out, code = {"error": "Something went wrong on the server."}, 500
        self.send(code, json.dumps(out).encode())

    do_GET = do_POST = do_PUT = do_DELETE = handle_any


if __name__ == "__main__":
    init_db()
    print(f"Ledger [{ENV}] on 127.0.0.1:{PORT}, db {DB}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
