#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 The Ledger authors
"""Ledger: an open-source personal budgeting app.

Everything personal is encrypted at rest. Each account has a random data key,
stored only wrapped: by the password, by the recovery code, and by each live
session token (which only the browser holds). A personal budget uses the account's
data key; a shared budget has its own key, wrapped once per member. HTTPS is
separate, and optional. Someone who turns encryption off has their data key stored
beside their data (users.open_key), so the database file alone can be read.
"""
import calendar
import datetime as dt
import hashlib
import hmac
import io
import ipaddress
import json
import os
import re
import secrets
import sqlite3
import sys
import tarfile
import threading
import time
import traceback
from contextlib import closing, contextmanager
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import passkeys
import push
import receipts
import twofactor

ROOT = Path(__file__).resolve().parent
ENV = os.environ.get("LEDGER_ENV", "dev")
PORT = int(os.environ.get("LEDGER_PORT", "8081"))
DB = os.environ.get("LEDGER_DB", str(ROOT / "dev.db"))
HOSTS = set(os.environ.get("LEDGER_HOSTS", "localhost,ledger,ledger.local,ledger.lan").split(","))
HTTPS_PORT = os.environ.get("LEDGER_HTTPS_PORT", "443")
PROXY_IP = os.environ.get("LEDGER_PROXY_IP", "")  # an outer reverse proxy, if any
BIND = os.environ.get("LEDGER_BIND", "127.0.0.1")  # 0.0.0.0 when another machine's proxy connects directly
# Only serve the proxy: anyone else reaching Ledger directly, by IP address, gets a page pointing to its web address.
PROXY_ONLY = os.environ.get("LEDGER_PROXY_ONLY", "") == "1"
# Optional: the proxy also sends this in X-Ledger-Proxy, so its address alone isn't enough to be believed.
PROXY_SECRET = os.environ.get("LEDGER_PROXY_SECRET", "")


def check_proxy_settings():
    """Settings that would lock everyone out, or trust no one they meant to, stop Ledger from starting."""
    if PROXY_IP:
        try:
            ipaddress.ip_address(PROXY_IP)
        except ValueError:
            sys.exit(f"LEDGER_PROXY_IP should be the proxy's IP address, like 192.168.1.10, not {PROXY_IP!r}.")
    if PROXY_SECRET and len(PROXY_SECRET) < 16:
        sys.exit("LEDGER_PROXY_SECRET should be at least 16 characters; a random one: python3 -c 'import secrets; print(secrets.token_urlsafe(24))'")
    if PROXY_ONLY and not PROXY_IP and BIND not in ("127.0.0.1", "::1", "localhost"):
        sys.exit("LEDGER_PROXY_ONLY needs LEDGER_PROXY_IP, the proxy's address. For a proxy on this machine, set LEDGER_BIND=127.0.0.1 instead.")
UPDATES = Path(os.environ.get("LEDGER_UPDATES") or Path(DB).resolve().parent / "update.json")  # written by the `ledger` command
HOSTS |= {h for h in re.split(r"[ ,]+", os.environ.get("LEDGER_DOMAIN", "").lower()) if h}
VERSION, BUILD = "0.5.0", 54  # VERSION: the release being worked towards; BUILD: up by one for every build handed over
SESSION_DAYS = 30  # at most, however often it's used
IDLE_DAYS = 14  # a device unused this long signs in again
TRUST_DAYS = 30  # "don't ask for a code on this device"
ACCOUNT_FREE_FAILS, ACCOUNT_MAX_WAIT = 10, 3600  # per account, from anywhere: then waits double from a minute up to an hour
INVITE_DAYS = 7
TRASH_DAYS = 30
PHOTO_DAYS = 60  # receipt photos; the items read from them are kept
MAX_UPLOAD = 12_000_000
MAX_CENTS = 10**11
BACKUPS = Path(os.environ.get("LEDGER_BACKUP_DIR") or Path(DB).resolve().parent / "backups")
BACKUP_DAYS = int(os.environ.get("LEDGER_BACKUP_DAYS") or 30)  # 0 turns daily backups off


# ---------- database ----------
# ---------- logs, to the system journal (journalctl -u ledger) ----------
# requests: a line per request; slow: only slow requests and errors; off. Never query strings (searches), bodies or cookies.
LOG = os.environ.get("LEDGER_LOG", "requests")
SLOW = float(os.environ.get("LEDGER_SLOW", "10"))  # seconds before a request is reported as stuck, with what every thread is doing
ACTIVE, ACTIVE_LOCK = {}, threading.Lock()  # thread id -> request in progress


def log(*parts):
    if LOG != "off":
        print(*parts, flush=True)


def thread_dump():
    """What every thread is doing, to find what a stuck request is waiting for."""
    names = {t.ident: t.name for t in threading.enumerate()}
    with ACTIVE_LOCK:
        doing = {k: f"{v['method']} {v['path']}" for k, v in ACTIVE.items()}
    out = []
    for tid, frame in sys._current_frames().items():
        if tid == threading.get_ident():
            continue
        out.append(f"--- thread {names.get(tid, tid)}{' handling ' + doing[tid] if tid in doing else ''}\n" + "".join(traceback.format_stack(frame)[-20:]))
    return "\n".join(out)


def watchdog():
    while True:
        time.sleep(2)
        now = time.monotonic()
        with ACTIVE_LOCK:
            stuck = [v for v in ACTIVE.values() if not v["reported"] and now - v["start"] > SLOW]
            for v in stuck:
                v["reported"] = True
        for v in stuck:
            if LOG != "off":
                print(f"SLOW: {v['method']} {v['path']} from {v['ip']} still running after {now - v['start']:.0f}s. Every thread:\n{thread_dump()}", flush=True)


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
             wrapped BLOB NOT NULL, expires INTEGER NOT NULL, https INTEGER NOT NULL)""",
        """CREATE TABLE config(key TEXT PRIMARY KEY, value TEXT NOT NULL)""",
        # A personal budget has its owner's id; a shared one has rows in members.
        """CREATE TABLE budgets(id TEXT PRIMARY KEY, shared INTEGER NOT NULL, data BLOB)""",
        """CREATE TABLE members(budget_id TEXT NOT NULL REFERENCES budgets(id) ON DELETE CASCADE,
             user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, is_owner INTEGER NOT NULL,
             wrapped BLOB NOT NULL, PRIMARY KEY(budget_id, user_id))""",
        """CREATE TABLE share_invites(id TEXT PRIMARY KEY, budget_id TEXT NOT NULL REFERENCES budgets(id) ON DELETE CASCADE,
             hash BLOB NOT NULL UNIQUE, wrapped BLOB NOT NULL, expires INTEGER NOT NULL)""",
        """CREATE TABLE invites(id TEXT PRIMARY KEY, hash BLOB NOT NULL UNIQUE, expires INTEGER NOT NULL)""",
        """CREATE TABLE categories(id TEXT PRIMARY KEY, budget_id TEXT NOT NULL REFERENCES budgets(id) ON DELETE CASCADE,
             data BLOB NOT NULL)""",
        """CREATE TABLE transactions(id TEXT PRIMARY KEY, budget_id TEXT NOT NULL REFERENCES budgets(id) ON DELETE CASCADE,
             month TEXT NOT NULL, data BLOB NOT NULL)""",
        "CREATE INDEX cat_budget ON categories(budget_id)",
        "CREATE INDEX tx_budget_month ON transactions(budget_id, month)",
    ):
        c.execute(sql)


def m3(c):
    c.execute("ALTER TABLE users ADD COLUMN open_key BLOB")  # set only when encryption is off


def m4(c):
    c.execute("ALTER TABLE users ADD COLUMN name TEXT NOT NULL DEFAULT ''")  # shown in the app; falls back to username


def m5(c):
    c.execute("ALTER TABLE transactions ADD COLUMN deleted INTEGER")  # when it was deleted; erased after TRASH_DAYS
    c.execute("ALTER TABLE budgets ADD COLUMN deleted INTEGER")
    c.execute("""CREATE TABLE recurring(id TEXT PRIMARY KEY, budget_id TEXT NOT NULL REFERENCES budgets(id) ON DELETE CASCADE,
                 data BLOB NOT NULL, deleted INTEGER)""")
    c.execute("CREATE INDEX recurring_budget ON recurring(budget_id)")


def m6(c):
    # status: reading, failed, review, saved. Photos are erased after PHOTO_DAYS.
    c.execute("""CREATE TABLE receipts(id TEXT PRIMARY KEY, budget_id TEXT NOT NULL REFERENCES budgets(id) ON DELETE CASCADE,
                 status TEXT NOT NULL, created INTEGER NOT NULL, data BLOB NOT NULL, deleted INTEGER)""")
    c.execute("""CREATE TABLE receipt_images(receipt_id TEXT NOT NULL REFERENCES receipts(id) ON DELETE CASCADE, n INTEGER NOT NULL,
                 data BLOB NOT NULL, PRIMARY KEY(receipt_id, n))""")
    c.execute("""CREATE TABLE memory(id TEXT PRIMARY KEY, budget_id TEXT NOT NULL REFERENCES budgets(id) ON DELETE CASCADE,
                 data BLOB NOT NULL)""")
    for t in ("receipts", "memory"):
        c.execute(f"CREATE INDEX {t}_budget ON {t}(budget_id)")


def m7(c):
    c.execute("""CREATE TABLE accounts(id TEXT PRIMARY KEY, budget_id TEXT NOT NULL REFERENCES budgets(id) ON DELETE CASCADE,
                 data BLOB NOT NULL)""")
    c.execute("CREATE INDEX accounts_budget ON accounts(budget_id)")


def m8(c):
    c.execute("""CREATE TABLE push(endpoint TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                 p256dh TEXT NOT NULL, auth TEXT NOT NULL, created INTEGER NOT NULL)""")


def m9(c):
    c.execute("ALTER TABLE sessions ADD COLUMN used INTEGER")  # last use, to end idle sessions
    # Browsers that have signed in to an account, so a new one can be pointed out. Only a hash of a random id.
    c.execute("""CREATE TABLE devices(user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, hash BLOB NOT NULL,
                 first INTEGER NOT NULL, PRIMARY KEY(user_id, hash))""")


def m10(c):
    # Two-factor sign-in. The secret and backup codes are sealed with the account's data key; whether it's on is not.
    c.execute("ALTER TABLE users ADD COLUMN totp BLOB")
    c.execute("ALTER TABLE users ADD COLUMN totp_on INTEGER NOT NULL DEFAULT 0")
    c.execute("ALTER TABLE devices ADD COLUMN trusted INTEGER")  # until when this browser needn't give a code
    # Failed sign-ins per account, whatever the address, kept across restarts. The key is a hash of the username.
    c.execute("CREATE TABLE throttle(key BLOB PRIMARY KEY, fails INTEGER NOT NULL, last INTEGER NOT NULL)")


def m11(c):
    # Passkeys. key is the public key; wrapped is the account's data key sealed with what the passkey gives
    # back (PRF), so it can unlock an encrypted account. Without PRF, it can only sign in to an unencrypted one.
    c.execute("""CREATE TABLE passkeys(id BLOB PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                 key BLOB NOT NULL, count INTEGER NOT NULL, wrapped BLOB, name TEXT NOT NULL, created INTEGER NOT NULL, used INTEGER)""")


def m12(c):
    # App lock, chosen per device: lock after this many seconds away (0: whenever Ledger is closed or put away).
    c.execute("ALTER TABLE devices ADD COLUMN lock_after INTEGER")


# Append new migrations; never edit one that has been deployed.
MIGRATIONS = [m1, m2, m3, m4, m5, m6, m7, m8, m9, m10, m11, m12]


def init_db():
    with closing(connect()) as c:
        c.execute("PRAGMA journal_mode=WAL")
        v = c.execute("PRAGMA user_version").fetchone()[0]
        if 0 < v < len(MIGRATIONS) and BACKUP_DAYS:
            snapshot("before-upgrade")
        with writing(c):
            for i, fn in enumerate(MIGRATIONS[v:], v + 1):
                fn(c)
                c.execute(f"PRAGMA user_version={i}")
            for t in ("sessions", "invites", "share_invites"):
                c.execute(f"DELETE FROM {t} WHERE expires<?", (int(time.time()),))
            c.execute("DELETE FROM sessions WHERE used<?", (int(time.time()) - IDLE_DAYS * 86400,))
            c.execute("DELETE FROM throttle WHERE last<?", (int(time.time()) - 86400,))
        empty_expired_trash(c)


def empty_expired_trash(c):
    for t in ("transactions", "recurring", "receipts", "budgets"):
        c.execute(f"DELETE FROM {t} WHERE deleted<?", (int(time.time()) - TRASH_DAYS * 86400,))
    old = (int(time.time()) - PHOTO_DAYS * 86400,)
    c.execute("DELETE FROM receipt_images WHERE receipt_id IN (SELECT id FROM receipts WHERE created<?)", old)
    c.execute("DELETE FROM receipts WHERE status IN ('reading','failed') AND created<?", old)  # nothing left to read


def trash_loop():
    while True:
        time.sleep(3600)
        with LOCK_GUARD:  # app lock's last-active times: sessions idle for a day are locked anyway
            for k in [k for k, v in SEEN.items() if v < time.time() - 86400]:
                SEEN.pop(k)
                LOCKED.discard(k)
        try:
            with closing(connect()) as c:
                empty_expired_trash(c)
        except sqlite3.Error as e:
            print("Couldn't empty deleted items:", e, file=sys.stderr, flush=True)


# ---------- backups ----------
BACKUP_NAME = re.compile(r"ledger-(\d{4}-\d\d-\d\d)(-\d{6}-before-(upgrade|restore))?\.db")
BACKUP_LOCK = threading.Lock()
backup_error = None


def backups():
    """Our own backup files, oldest first. Anything else in the folder is ignored."""
    return sorted((f for f in BACKUPS.glob("ledger-*.db") if BACKUP_NAME.fullmatch(f.name)),
                  key=lambda f: f.stat().st_mtime) if BACKUPS.is_dir() else []


def verify(path):
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as c:
        if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise OSError("the backup failed its integrity check")
        return c.execute("PRAGMA user_version").fetchone()[0]


def snapshot(why=""):
    """Write a verified copy of the database; it only gets its real name once it's known good."""
    with BACKUP_LOCK:
        BACKUPS.mkdir(mode=0o700, parents=True, exist_ok=True)
        now = dt.datetime.now()
        name = f"ledger-{now:%Y-%m-%d}" + (f"-{now:%H%M%S}-{why}" if why else "") + ".db"
        while why and (BACKUPS / name).exists():  # safety copies never overwrite each other
            time.sleep(1)
            name = f"ledger-{dt.datetime.now():%Y-%m-%d-%H%M%S}-{why}.db"
        tmp = BACKUPS / "in-progress.tmp"
        os.close(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600))
        with closing(sqlite3.connect(DB, timeout=10)) as src, closing(sqlite3.connect(tmp)) as dst:
            src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")  # a single self-contained file
        verify(tmp)
        with open(tmp, "rb") as f:
            os.fsync(f.fileno())
        os.replace(tmp, BACKUPS / name)
        return BACKUPS / name


def prune():
    oldest = (dt.date.today() - dt.timedelta(days=BACKUP_DAYS)).isoformat()
    for f in backups()[:-1]:  # never the newest
        if BACKUP_NAME.fullmatch(f.name)[1] < oldest:
            f.unlink()


def daily_backup():
    """Back up if today's is missing. Old backups are only removed after a new one succeeds."""
    global backup_error
    try:
        if (BACKUPS / f"ledger-{dt.date.today():%Y-%m-%d}.db").exists():
            return
        with closing(connect()) as c:
            if not c.execute("SELECT 1 FROM users").fetchone():
                return
        began = time.monotonic()
        made = snapshot()
        prune()
        backup_error = None
        log(f"Backup made in {time.monotonic() - began:.1f}s: {made}")
    except Exception as e:
        backup_error = str(e) or repr(e)
        print("Backup failed:", backup_error, file=sys.stderr, flush=True)


def backup_loop():
    while True:
        daily_backup()
        time.sleep(600)


def backup_state():
    if not BACKUP_DAYS:
        return {"on": False}
    files = backups()
    last = files[-1].stat().st_mtime if files else None
    return {"on": True, "last": last, "count": len(files), "days": BACKUP_DAYS, "error": backup_error,
            "stale": bool(last and time.time() - last > 2 * 86400)}


def restore(path):
    """Replace the database's contents with a backup. The server must be stopped."""
    try:
        v = verify(path)
    except (sqlite3.Error, OSError) as e:
        sys.exit(f"Can't use {path}: {e}")
    if not 2 <= v <= len(MIGRATIONS):
        sys.exit("That backup is from an incompatible version of Ledger.")
    if Path(DB).exists():
        print("Current data saved as", snapshot("before-restore"))
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as src, closing(sqlite3.connect(DB)) as dst:
        src.backup(dst)
    with closing(connect()) as c:
        c.execute("DELETE FROM sessions")  # don't revive sessions ended since the backup
    print("Restored", path)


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
        """After a success: forget that name's attempts, but only this one for the address, so
        signing in to your own account doesn't buy fresh guesses at other people's."""
        with self.lock:
            for key, _ in keys:
                n, at = self.d.get(key, (0, 0))
                if len(key) > 1 or n <= 1:
                    self.d.pop(key, None)
                else:
                    self.d[key] = (n - 1, at)


LIMIT = Limiter()


def account_wait(c, name):
    """Seconds before this account may try again; 0 if it may now."""
    r = c.execute("SELECT fails,last FROM throttle WHERE key=?", (sha("account:" + name),)).fetchone()
    if not r or r["fails"] < ACCOUNT_FREE_FAILS or r["last"] < time.time() - 86400:
        return 0
    wait = min(ACCOUNT_MAX_WAIT, 60 * 2 ** min(r["fails"] - ACCOUNT_FREE_FAILS, 10))
    return max(0, int(r["last"] + wait - time.time()))


def account_check(c, name):
    wait = account_wait(c, name)
    if wait:
        raise Bad(f"Too many failed sign-ins for this account. Try again in {max(1, round(wait / 60))} minute{'s' if wait > 90 else ''}.", 429)


def account_failed(c, name):
    now, key = int(time.time()), sha("account:" + name)
    with writing(c):
        r = c.execute("SELECT fails,last FROM throttle WHERE key=?", (key,)).fetchone()
        fails = 1 if not r or r["last"] < now - 86400 else r["fails"] + 1
        c.execute("INSERT OR REPLACE INTO throttle VALUES(?,?,?)", (key, fails, now))


def account_ok(c, name):
    c.execute("DELETE FROM throttle WHERE key=?", (sha("account:" + name),))


def limit_keys(ip, name):
    return [((ip, name), 5), ((ip,), 25)]


# ---------- accounts ----------
def start_session(h, c, uid, dek):
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    unlock_session(sha("id:" + token))
    c.execute("INSERT INTO sessions(hash,user_id,wrapped,expires,https,used) VALUES(?,?,?,?,?,?)",
              (sha("id:" + token), uid, seal(sha("key:" + token), dek, "session:" + uid), now + SESSION_DAYS * 86400, int(h.https()), now))
    return token


# ---------- sign-in alerts ----------
def self_agent(h):
    return h.headers.get("User-Agent")


def device_name(agent):
    """A rough description from the browser's own label, like "Safari on iPhone"."""
    agent = agent or ""
    where = next((n for k, n in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("CrOS", "Chromebook"), ("Windows", "Windows"),
                                 ("Macintosh", "Mac"), ("Linux", "Linux")) if k in agent), "")
    what = next((n for k, n in (("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("FxiOS", "Firefox"), ("CriOS", "Chrome"),
                                ("Chrome/", "Chrome"), ("Safari/", "Safari")) if k in agent), "A browser")
    return f"{what} on {where}" if where else what


def alerts_on(c, uid, dek):
    r = c.execute("SELECT settings FROM users WHERE id=?", (uid,)).fetchone()
    return open_json(dek, r["settings"], "settings:" + uid).get("signin_alerts", True) if r else False


def alert(uid, title, body):
    """Tell this person's devices, in the background so signing in isn't slowed down."""
    def run():
        try:
            with closing(connect()) as c:
                notify(c, uid, {"title": title, "body": body + " If this wasn't you, change your password.", "tag": "security"})
        except Exception as e:
            print("Alert failed:", repr(e), file=sys.stderr, flush=True)
    threading.Thread(target=run, daemon=True).start()


def check_device(h, c, uid, dek, first=False):
    """Remember this browser for the account, and alert other devices if it's a new one."""
    raw = h.device_id()
    if not raw:
        raw = secrets.token_urlsafe(24)
        h.new_device = raw
    seen = c.execute("SELECT 1 FROM devices WHERE user_id=? AND hash=?", (uid, sha("device:" + raw))).fetchone()
    if not seen:
        c.execute("INSERT INTO devices(user_id,hash,first) VALUES(?,?,?)", (uid, sha("device:" + raw), int(time.time())))
        c.execute("DELETE FROM devices WHERE user_id=? AND hash NOT IN (SELECT hash FROM devices WHERE user_id=? ORDER BY first DESC LIMIT 50)", (uid, uid))
        if not first and alerts_on(c, uid, dek):
            when = dt.datetime.now().strftime("%b %-d at %-I:%M %p")
            alert(uid, "New sign-in to Ledger", f"{device_name(h.headers.get('User-Agent'))} signed in to your account on {when}, from {h.ip()}.")


def wrap(secret_, uid, kind, dek):
    salt = os.urandom(16)
    return salt, seal(kdf(secret_, salt), dek, f"{kind}:{uid}")


def unwrap(secret_, salt, blob, uid, kind):
    try:
        return unseal(kdf(secret_, salt), blob, f"{kind}:{uid}")
    except InvalidTag:
        return None


SETUP_LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def setup_code(c):
    """While there are no accounts, the code that creating the first one needs: whoever installed Ledger sees it
    in the log, or with `ledger setup-code`. Without it, the first stranger to find a new server would own it."""
    if c.execute("SELECT 1 FROM users").fetchone():
        return None
    with writing(c):
        r = c.execute("SELECT value FROM config WHERE key='setup_code'").fetchone()
        if r:
            return r["value"]
        code = "-".join("".join(secrets.choice(SETUP_LETTERS) for _ in range(4)) for _ in range(3))
        c.execute("INSERT INTO config VALUES('setup_code',?)", (code,))
        return code


def register(h, c, b):
    name, display, pw = username(b), text(b.get("name"), 40, True), new_password(b)
    invite = b.get("invite") if isinstance(b.get("invite"), str) else ""
    given = re.sub(r"[^A-Z0-9]", "", b.get("setup").upper()) if isinstance(b.get("setup"), str) else ""
    encrypt, want_https = b.get("encrypt") is True, b.get("require_https") is True
    if want_https and not h.https():
        raise Bad("Open Ledger over https:// to turn that on.")
    keys = limit_keys(h.ip(), "register")
    LIMIT.attempt(*keys)

    def check():
        first = not c.execute("SELECT 1 FROM users").fetchone()
        if first:
            r = c.execute("SELECT value FROM config WHERE key='setup_code'").fetchone()
            if not r or not hmac.compare_digest(given.encode(), r["value"].replace("-", "").encode()):
                raise Bad("That setup code isn't right. It's in the server's log, or run: sudo ledger setup-code", 403)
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
        c.execute("INSERT INTO users(id,username,is_admin,created,salt,wrapped,rsalt,rwrapped,settings,open_key,name) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                  (uid, name, int(first), dt.date.today().isoformat(), salt, wrapped, rsalt, rwrapped,
                   seal_json(dek, {"budget_cents": 0, "onboarded": False}, "settings:" + uid),
                   None if encrypt else dek, display))
        if first:
            set_https(c, want_https)
            c.execute("DELETE FROM config WHERE key='setup_code'")
        check_device(h, c, uid, dek, first=True)
        c.execute("INSERT INTO budgets(id,shared) VALUES(?,0)", (uid,))
        c.execute("DELETE FROM invites WHERE hash=?", (sha(invite),))
        h.set_token = start_session(h, c, uid, dek)
    LIMIT.clear(*keys)
    return {"recovery": code if encrypt else None}


def login(h, c, b):
    name, pw = username(b), secret(b, "password")
    keys = limit_keys(h.ip(), name)
    account_check(c, name)
    LIMIT.attempt(*keys)
    u = c.execute("SELECT * FROM users WHERE username=?", (name,)).fetchone()
    dek = unwrap(pw, u["salt"], u["wrapped"], u["id"], "password") if u else kdf(pw, b"0" * 16) and None
    if not dek:
        account_failed(c, name)
        raise Bad("Wrong username or password.", 403)
    LIMIT.clear(*keys)
    if u["totp_on"] and not trusted_device(h, c, u["id"]):
        # The password was right; hold on to it briefly while we wait for the code.
        ticket = secrets.token_urlsafe(24)
        with PENDING_LOCK:
            now = time.time()
            for k in [k for k, v in PENDING.items() if v["until"] < now]:
                PENDING.pop(k)
            if len(PENDING) > 500:
                raise Bad("Too many sign-ins at once. Try again in a minute.", 429)
            PENDING[sha("ticket:" + ticket)] = {"uid": u["id"], "name": name, "dek": dek, "until": now + 300}
        return {"two_factor": True, "ticket": ticket}
    with writing(c):
        account_ok(c, name)
        h.set_token = start_session(h, c, u["id"], dek)
        check_device(h, c, u["id"], dek)
    return {"ok": True}


# ---------- two-factor sign-in ----------
PENDING, PENDING_LOCK = {}, threading.Lock()  # sign-ins waiting for a code: ticket hash -> details
SETUP = {}  # user id -> (secret, until), between showing a new secret and the first good code


def totp_data(c, uid, dek):
    r = c.execute("SELECT totp FROM users WHERE id=?", (uid,)).fetchone()
    return open_json(dek, r["totp"], "totp:" + uid) if r and r["totp"] else None


def save_totp(c, uid, dek, data):
    c.execute("UPDATE users SET totp=?,totp_on=? WHERE id=?", (seal_json(dek, data, "totp:" + uid) if data else None, int(bool(data)), uid))
    c.execute("UPDATE devices SET trusted=NULL WHERE user_id=?", (uid,))


def use_code(c, uid, dek, code):
    """True if the code (from the app, or an unused backup code) is good; it then can't be used again."""
    data = totp_data(c, uid, dek)
    if not data:
        return False
    if twofactor.looks_like_backup(code):
        h_ = twofactor.backup_hash(uid, code)
        if h_ not in data["backup"]:
            return False
        data["backup"].remove(h_)
        save_totp(c, uid, dek, data)
        if alerts_on(c, uid, dek):
            left = len(data["backup"])
            alert(uid, "A backup code was used", f"Someone signed in to Ledger with one of your backup codes. {left} left.")
        return True
    step = twofactor.check(data["secret"], code, data.get("last"))
    if step is None:
        return False
    c.execute("UPDATE users SET totp=? WHERE id=?", (seal_json(dek, {**data, "last": step}, "totp:" + uid), uid))
    return True


def trusted_device(h, c, uid):
    raw = h.device_id()
    return bool(raw and c.execute("SELECT 1 FROM devices WHERE user_id=? AND hash=? AND trusted>?", (uid, sha("device:" + raw), int(time.time()))).fetchone())


def login_code(h, c, b):
    ticket, code = b.get("ticket"), b.get("code")
    if not isinstance(ticket, str) or not isinstance(code, str) or len(code) > 20:
        raise Bad("Enter the code from your authenticator app.")
    with PENDING_LOCK:
        p = PENDING.get(sha("ticket:" + ticket))
        if p and p["until"] < time.time():
            PENDING.pop(sha("ticket:" + ticket))
            p = None
    if not p:
        raise Bad("That took too long. Sign in again.", 410)
    account_check(c, p["name"])
    keys = limit_keys(h.ip(), "code:" + p["name"])
    LIMIT.attempt(*keys)
    with writing(c):
        good = use_code(c, p["uid"], p["dek"], code)
    if not good:
        account_failed(c, p["name"])
        raise Bad("That code didn't work. Check it, and that your phone's clock is right.", 403)
    with PENDING_LOCK:
        PENDING.pop(sha("ticket:" + ticket), None)
    LIMIT.clear(*keys)
    with writing(c):
        account_ok(c, p["name"])
        h.set_token = start_session(h, c, p["uid"], p["dek"])
        check_device(h, c, p["uid"], p["dek"])
        if b.get("remember") is True:
            c.execute("UPDATE devices SET trusted=? WHERE user_id=? AND hash=?",
                      (int(time.time()) + TRUST_DAYS * 86400, p["uid"], sha("device:" + (h.device_id() or h.new_device))))
    return {"ok": True}


# ---------- passkeys ----------
CHALLENGES, CHALLENGE_LOCK = {}, threading.Lock()  # challenge -> what it's for, until it's used or expires


def passkey_site(h):
    """(site, origin) for this request. Passkeys belong to a name, never an IP address, and need HTTPS or localhost."""
    host = h.headers.get("Host", "").strip().lower()
    name = re.sub(r":\d+$", "", host).strip("[]")
    try:
        ipaddress.ip_address(name)
        is_ip = True
    except ValueError:
        is_ip = False
    if is_ip or not name:
        raise Bad("Passkeys need Ledger's web address, such as ledger.example.com, not an IP address.")
    if not h.https() and name != "localhost":
        raise Bad("Passkeys need a secure connection (HTTPS).")
    return name, ("https://" if h.https() else "http://") + host


def new_challenge(what):
    raw = passkeys.b64u(os.urandom(32))
    with CHALLENGE_LOCK:
        now = time.time()
        for k in [k for k, v in CHALLENGES.items() if v["until"] < now]:
            CHALLENGES.pop(k)
        if len(CHALLENGES) > 1000:
            raise Bad("Too many sign-ins at once. Try again in a minute.", 429)
        CHALLENGES[raw] = {**what, "until": now + 300}
    return raw


def take_challenge(client_json, kind, **match):
    """The challenge the browser signed, used once."""
    try:
        got = json.loads(client_json).get("challenge")
    except (ValueError, AttributeError):
        got = None
    with CHALLENGE_LOCK:
        x = CHALLENGES.pop(got, None) if isinstance(got, str) else None
    if not x or x["until"] < time.time() or x["kind"] != kind or any(x.get(k) != v for k, v in match.items()):
        raise Bad("That took too long, or was already used. Try again.", 410)
    return got, x


def prf_key(b):
    raw = passkeys.unb64u(b["prf"]) if isinstance(b.get("prf"), str) else None
    return hashlib.sha256(b"Ledger passkey key" + raw).digest() if raw and len(raw) == 32 else None


def passkey_list(c, uid):
    return [{"id": passkeys.b64u(r["id"]), "name": r["name"], "created": r["created"], "used": r["used"], "unlocks": r["wrapped"] is not None}
            for r in c.execute("SELECT * FROM passkeys WHERE user_id=? ORDER BY created", (uid,))]


def route_passkeys(h, c, u, method, path, b):
    uid = u["id"]
    if (method, path) == ("GET", "/api/passkeys"):
        return {"passkeys": passkey_list(c, uid)}
    if (method, path) == ("POST", "/api/passkeys/new"):
        recheck(h, c, u, secret(b, "current"))
        site, origin = passkey_site(h)
        have = [passkeys.b64u(r[0]) for r in c.execute("SELECT id FROM passkeys WHERE user_id=?", (uid,))]
        if len(have) >= 20:
            raise Bad("That's the most passkeys an account can have. Remove one first.")
        return {"options": {
            "challenge": new_challenge({"kind": "create", "uid": uid, "site": site, "origin": origin}),
            "rp": {"id": site, "name": "Ledger"},
            "user": {"id": passkeys.b64u(uid.encode()), "name": u["username"], "displayName": u["name"]},
            "pubKeyCredParams": [{"type": "public-key", "alg": a} for a in passkeys.ALGORITHMS],
            "authenticatorSelection": {"residentKey": "required", "requireResidentKey": True, "userVerification": "required"},
            "attestation": "none", "timeout": 120000,
            "excludeCredentials": [{"type": "public-key", "id": x} for x in have],
            "extensions": {"credProps": True, "prf": {"eval": {"first": passkeys.b64u(passkeys.PRF_INPUT)}}}}}
    if (method, path) == ("POST", "/api/passkeys"):
        if not isinstance(b.get("attestation"), str) or not isinstance(b.get("client"), str):
            raise Bad("Invalid request.")
        client = passkeys.unb64u(b["client"])
        _, x = take_challenge(client, "create", uid=uid)
        try:
            got = passkeys.check_created(passkeys.unb64u(b["attestation"], 16384), client, json.loads(client)["challenge"], x["origin"], x["site"])
        except (passkeys.Invalid, ValueError, KeyError):
            raise Bad("That passkey couldn't be added. Try again.")
        key = prf_key(b)
        if u["encrypted"] and not key:
            raise Bad("This device can't use a passkey to unlock encrypted data. On an iPhone or iPad, that needs iOS 18 or later; "
                      "elsewhere, try Safari, Chrome or a password manager such as iCloud Keychain.")
        name = got["provider"] or device_name(self_agent(h))
        with writing(c):
            if c.execute("SELECT 1 FROM passkeys WHERE id=?", (got["id"],)).fetchone():
                raise Bad("That passkey is already added.")
            c.execute("INSERT INTO passkeys(id,user_id,key,count,wrapped,name,created) VALUES(?,?,?,?,?,?,?)",
                      (got["id"], uid, got["key"], got["count"], key and seal(key, u["dek"], f"passkey:{uid}:{passkeys.b64u(got['id'])}"), name, int(time.time())))
        if u["settings"].get("signin_alerts", True):
            alert(uid, "A passkey was added to Ledger", f"{name} can now sign in to your account, added on {device_name(self_agent(h))}.")
        return {"passkeys": passkey_list(c, uid)}
    m = re.fullmatch(r"/api/passkeys/([A-Za-z0-9_-]{16,1400})", path)
    if m and method == "DELETE":
        with writing(c):
            if not c.execute("DELETE FROM passkeys WHERE id=? AND user_id=?", (passkeys.unb64u(m[1]), uid)).rowcount:
                raise Bad("Not found.", 404)
        return {"passkeys": passkey_list(c, uid)}
    raise Bad("Not found.", 404)


def passkey_start(h):
    site, origin = passkey_site(h)
    return {"options": {"challenge": new_challenge({"kind": "get", "site": site, "origin": origin}), "rpId": site,
                        "userVerification": "required", "timeout": 120000, "allowCredentials": [],
                        "extensions": {"prf": {"eval": {"first": passkeys.b64u(passkeys.PRF_INPUT)}}}}}


def passkey_signin(h, c, b):
    keys = limit_keys(h.ip(), "passkey")
    LIMIT.attempt(*keys)
    if not all(isinstance(b.get(k), str) for k in ("id", "authenticator", "client", "signature")):
        raise Bad("Invalid request.")
    client = passkeys.unb64u(b["client"])
    challenge, x = take_challenge(client, "get")
    r = c.execute("SELECT p.*, u.username, u.open_key FROM passkeys p JOIN users u ON u.id=p.user_id WHERE p.id=?", (passkeys.unb64u(b["id"]),)).fetchone()
    if not r:
        raise Bad("This passkey isn't on this Ledger any more. Sign in with your password, then add it again.", 403)
    try:
        count = passkeys.check_used(r["key"], passkeys.unb64u(b["authenticator"]), client, passkeys.unb64u(b["signature"]), challenge, x["origin"], x["site"])
    except passkeys.Invalid:
        raise Bad("That passkey couldn't be checked. Try again.", 403)
    if count and r["count"] and count <= r["count"]:  # a copied security key; synced passkeys always say 0
        raise Bad("That passkey looks like a copy, so it can't be used. Sign in with your password.", 403)
    key, dek = prf_key(b), None
    if key and r["wrapped"]:
        try:
            dek = unseal(key, r["wrapped"], f"passkey:{r['user_id']}:{b['id']}")
        except InvalidTag:
            dek = None
    dek = dek or r["open_key"]
    if not dek:
        raise Bad("This passkey can't unlock your encrypted data on this device. Sign in with your password.", 403)
    account_check(c, r["username"])
    LIMIT.clear(*keys)
    with writing(c):
        c.execute("UPDATE passkeys SET count=?,used=? WHERE id=?", (count, int(time.time()), r["id"]))
        if key and not r["wrapped"] and r["open_key"]:  # learned to unlock, for if encryption is turned on later
            c.execute("UPDATE passkeys SET wrapped=? WHERE id=?", (seal(key, dek, f"passkey:{r['user_id']}:{b['id']}"), r["id"]))
        h.set_token = start_session(h, c, r["user_id"], dek)
        check_device(h, c, r["user_id"], dek)
    return {"ok": True}


def require_2fa(c):
    r = c.execute("SELECT value FROM config WHERE key='require_2fa'").fetchone()
    return bool(r and r["value"] == "1")


def route_2fa(h, c, u, method, path, b):
    uid = u["id"]
    if (method, path) == ("POST", "/api/2fa/start"):
        dek = recheck(h, c, u, secret(b, "current"))
        secret_ = twofactor.new_secret()
        with PENDING_LOCK:
            SETUP[uid] = (secret_, time.time() + 900)
        issuer = "Ledger" if ENV == "prod" else f"Ledger ({ENV})"
        return {"secret": secret_, "link": twofactor.link(secret_, u["username"], issuer)}
    if (method, path) == ("POST", "/api/2fa/confirm"):
        with PENDING_LOCK:
            secret_, until = SETUP.get(uid, (None, 0))
        if not secret_ or until < time.time():
            raise Bad("That took too long. Start again.", 410)
        LIMIT.attempt(((("setup", uid)), 10))
        step = twofactor.check(secret_, b.get("code") if isinstance(b.get("code"), str) else "", None)
        if step is None:
            raise Bad("That code didn't work. Check it, and that your phone's clock is right.", 403)
        codes = twofactor.new_backup_codes()
        with writing(c):
            save_totp(c, uid, u["dek"], {"secret": secret_, "last": step, "backup": [twofactor.backup_hash(uid, x) for x in codes]})
        with PENDING_LOCK:
            SETUP.pop(uid, None)
        if u["settings"].get("signin_alerts", True):
            alert(uid, "Two-factor sign-in turned on", "Your Ledger account now asks for a code when signing in.")
        return {"backup": codes}
    if (method, path) == ("POST", "/api/2fa/off"):
        if require_2fa(c):
            raise Bad("The administrator requires two-factor sign-in for everyone.", 403)
        recheck(h, c, u, secret(b, "current"))
        with writing(c):
            if not use_code(c, uid, u["dek"], b.get("code") if isinstance(b.get("code"), str) else ""):
                raise Bad("That code didn't work.", 403)
            save_totp(c, uid, u["dek"], None)
        if u["settings"].get("signin_alerts", True):
            alert(uid, "Two-factor sign-in turned off", "Your Ledger account no longer asks for a code.")
        return {"ok": True}
    if (method, path) == ("POST", "/api/2fa/backup"):
        dek = recheck(h, c, u, secret(b, "current"))
        data = totp_data(c, uid, dek)
        if not data:
            raise Bad("Two-factor sign-in isn't on.")
        codes = twofactor.new_backup_codes()
        with writing(c):
            c.execute("UPDATE users SET totp=? WHERE id=?", (seal_json(dek, {**data, "backup": [twofactor.backup_hash(uid, x) for x in codes]}, "totp:" + uid), uid))
        return {"backup": codes}
    if (method, path) == ("PUT", "/api/2fa/require"):
        if not u["is_admin"]:
            raise Bad("Only the administrator can do that.", 403)
        if type(b.get("required")) is not bool:
            raise Bad("Invalid request.")
        if b["required"] and not u["totp_on"]:
            raise Bad("Turn on two-factor sign-in for your own account first.")
        recheck(h, c, u, secret(b, "current"))
        with writing(c):
            c.execute("INSERT OR REPLACE INTO config VALUES('require_2fa',?)", (str(int(b["required"])),))
        return {"ok": True}
    raise Bad("Not found.", 404)


def recover(h, c, b):
    name, pw, code = username(b), new_password(b), norm_recovery(secret(b, "recovery"))
    keys = limit_keys(h.ip(), name)
    account_check(c, name)
    LIMIT.attempt(*keys)
    u = c.execute("SELECT * FROM users WHERE username=?", (name,)).fetchone()
    dek = unwrap(code, u["rsalt"], u["rwrapped"], u["id"], "recovery") if u else kdf(code, b"0" * 16) and None
    if not dek:
        account_failed(c, name)
        raise Bad("That username and recovery code don't match.", 403)
    new = new_recovery()
    salt, wrapped = wrap(pw, u["id"], "password", dek)
    rsalt, rwrapped = wrap(norm_recovery(new), u["id"], "recovery", dek)
    with writing(c):
        c.execute("UPDATE users SET salt=?,wrapped=?,rsalt=?,rwrapped=? WHERE id=?",
                  (salt, wrapped, rsalt, rwrapped, u["id"]))
        c.execute("DELETE FROM sessions WHERE user_id=?", (u["id"],))
        had_2fa = u["totp_on"]
        if had_2fa:  # a lost phone is a common reason for recovering
            save_totp(c, u["id"], dek, None)
        account_ok(c, name)
        h.set_token = start_session(h, c, u["id"], dek)
        check_device(h, c, u["id"], dek, first=True)
    if alerts_on(c, u["id"], dek):
        alert(u["id"], "Your Ledger password was reset", f"It was reset with your recovery code, on {device_name(h.headers.get('User-Agent'))}."
              + (" Two-factor sign-in was turned off." if had_2fa else ""))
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


def reset_password(c, uid):
    """Give an unencrypted account a temporary password."""
    r = c.execute("SELECT open_key FROM users WHERE id=?", (uid,)).fetchone()
    if not r:
        raise Bad("Not found.", 404)
    if not r["open_key"]:
        raise Bad("That account is encrypted. Only its recovery code can reset the password.")
    temp = new_recovery()[:19]
    salt, wrapped = wrap(temp, uid, "password", r["open_key"])
    with writing(c):
        if not c.execute("UPDATE users SET salt=?,wrapped=? WHERE id=? AND open_key IS NOT NULL", (salt, wrapped, uid)).rowcount:
            raise Bad("That account has just been encrypted.")
        c.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
    if alerts_on(c, uid, r["open_key"]):
        alert(uid, "Your Ledger password was reset", "The administrator gave your account a temporary password.")
    return temp


def set_encryption(h, c, u, b):
    if type(b.get("encrypted")) is not bool:
        raise Bad("Invalid request.")
    dek = recheck(h, c, u, secret(b, "current"))
    if not b["encrypted"]:
        with writing(c):
            c.execute("UPDATE users SET open_key=? WHERE id=?", (dek, u["id"]))
        return {"recovery": None}
    code = new_recovery()
    rsalt, rwrapped = wrap(norm_recovery(code), u["id"], "recovery", dek)
    with writing(c):
        c.execute("UPDATE users SET open_key=NULL,rsalt=?,rwrapped=? WHERE id=?", (rsalt, rwrapped, u["id"]))
        c.execute("DELETE FROM passkeys WHERE user_id=? AND wrapped IS NULL", (u["id"],))  # they couldn't unlock the data
    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # don't leave the key in the write-ahead log
    return {"recovery": code}


def session_user(h, c):
    token = h.token()
    if not token:
        return None
    r = c.execute("""SELECT u.id,u.username,COALESCE(NULLIF(u.name,''),u.username) AS name,u.is_admin,u.settings,u.open_key IS NULL AS encrypted,u.totp_on,s.wrapped,s.used FROM sessions s JOIN users u ON u.id=s.user_id
                     WHERE s.hash=? AND s.expires>? AND s.https=? AND (s.used IS NULL OR s.used>?)""",
                  (sha("id:" + token), int(time.time()), int(h.https()), int(time.time()) - IDLE_DAYS * 86400)).fetchone()
    if not r:
        return None
    if (r["used"] or 0) < time.time() - 3600:  # at most hourly, to keep writes rare
        c.execute("UPDATE sessions SET used=? WHERE hash=?", (int(time.time()), sha("id:" + token)))
    dek = unseal(sha("key:" + token), r["wrapped"], "session:" + r["id"])
    device = h.device_id()
    d = device and c.execute("SELECT lock_after FROM devices WHERE user_id=? AND hash=?", (r["id"], sha("device:" + device))).fetchone()
    return {"id": r["id"], "username": r["username"], "name": r["name"], "is_admin": bool(r["is_admin"]), "encrypted": bool(r["encrypted"]), "totp_on": bool(r["totp_on"]), "dek": dek,
            "settings": open_json(dek, r["settings"], "settings:" + r["id"]), "session": sha("id:" + token), "lock_after": d["lock_after"] if d else None}


# ---------- app lock ----------
# When each session last did something, and which were locked on purpose. In memory: after a restart, every session
# with app lock on starts locked, which is the safe way round.
SEEN, LOCKED, LOCK_GUARD = {}, set(), threading.Lock()
LOCK_CHOICES = (0, 60, 300, 900)
IDLE_LOCK = 900  # with "every time", also after this long untouched, in case closing the app didn't reach the server


def unlock_session(key):
    with LOCK_GUARD:
        LOCKED.discard(key)
        SEEN[key] = time.time()


def is_locked(u):
    if u["lock_after"] is None:
        return False
    with LOCK_GUARD:
        seen = SEEN.get(u["session"])
        return u["session"] in LOCKED or seen is None or time.time() - seen > (u["lock_after"] or IDLE_LOCK)


def route_lock(h, c, u, method, path, b):
    if (method, path) == ("POST", "/api/lock"):  # the app was put away
        if u["lock_after"] is not None:
            with LOCK_GUARD:
                LOCKED.add(u["session"])
        return {"ok": True}
    if (method, path) == ("PUT", "/api/lock"):
        after = b.get("after")
        if after is not None and (type(after) is not int or after not in LOCK_CHOICES):
            raise Bad("Invalid request.")
        device = h.device_id()
        with writing(c):
            if not device or not c.execute("UPDATE devices SET lock_after=? WHERE user_id=? AND hash=?", (after, u["id"], sha("device:" + device))).rowcount:
                raise Bad("Sign out and in again on this device first.")
        unlock_session(u["session"])
        return {"ok": True}
    if (method, path) == ("POST", "/api/unlock"):
        try:
            recheck(h, c, u, secret(b, "password"))
        except Bad as e:
            raise Bad("That password is wrong.", 403) if e.code == 403 else e
        unlock_session(u["session"])
        return {"ok": True}
    if (method, path) == ("POST", "/api/unlock/start"):
        site, origin = passkey_site(h)
        ids = [passkeys.b64u(r[0]) for r in c.execute("SELECT id FROM passkeys WHERE user_id=?", (u["id"],))]
        if not ids:
            raise Bad("This account has no passkeys. Unlock with your password.")
        return {"options": {"challenge": new_challenge({"kind": "unlock", "uid": u["id"], "site": site, "origin": origin}), "rpId": site,
                            "userVerification": "required", "timeout": 120000, "allowCredentials": [{"type": "public-key", "id": x} for x in ids]}}
    if (method, path) == ("POST", "/api/unlock/passkey"):
        keys = limit_keys(h.ip(), "unlock:" + u["id"])
        LIMIT.attempt(*keys)
        if not all(isinstance(b.get(k), str) for k in ("id", "authenticator", "client", "signature")):
            raise Bad("Invalid request.")
        client = passkeys.unb64u(b["client"])
        challenge, x = take_challenge(client, "unlock", uid=u["id"])
        r = c.execute("SELECT * FROM passkeys WHERE id=? AND user_id=?", (passkeys.unb64u(b["id"]), u["id"])).fetchone()
        if not r:
            raise Bad("That passkey isn't one of yours on this Ledger.", 403)
        try:
            count = passkeys.check_used(r["key"], passkeys.unb64u(b["authenticator"]), client, passkeys.unb64u(b["signature"]), challenge, x["origin"], x["site"])
        except passkeys.Invalid:
            raise Bad("That passkey couldn't be checked. Try again.", 403)
        if count and r["count"] and count <= r["count"]:
            raise Bad("That passkey looks like a copy, so it can't be used. Unlock with your password.", 403)
        with writing(c):
            c.execute("UPDATE passkeys SET count=?,used=? WHERE id=?", (count, int(time.time()), r["id"]))
        LIMIT.clear(*keys)
        unlock_session(u["session"])
        return {"ok": True}
    raise Bad("Not found.", 404)


# ---------- budget data ----------
def open_budget(c, u, bid, deleted=False):
    """The budget a request works on: the user's own by default, or a shared one they belong to."""
    if not bid or bid == u["id"]:
        return {"id": u["id"], "dek": u["dek"], "shared": False, "settings": u["settings"], "user": u}
    r = c.execute("""SELECT b.id,b.data,m.wrapped,m.is_owner FROM members m JOIN budgets b ON b.id=m.budget_id
                     WHERE m.budget_id=? AND m.user_id=? AND (b.deleted IS NOT NULL)=?""", (bid, u["id"], int(deleted))).fetchone()
    if not r:
        raise Bad("You don't have access to that budget.", 410)
    key = unseal(u["dek"], r["wrapped"], f"member:{bid}:{u['id']}")
    return {"id": bid, "dek": key, "shared": True, "is_owner": bool(r["is_owner"]), "user": u,
            "settings": open_json(key, r["data"], "budget:" + bid)}


def save_settings(c, b, **changes):
    b["settings"].update(changes)
    if b["shared"]:
        c.execute("UPDATE budgets SET data=? WHERE id=?", (seal_json(b["dek"], b["settings"], "budget:" + b["id"]), b["id"]))
    else:
        c.execute("UPDATE users SET settings=? WHERE id=?",
                  (seal_json(b["dek"], b["settings"], "settings:" + b["id"]), b["id"]))


def add_member(c, u, bid, key, owner):
    c.execute("INSERT INTO members VALUES(?,?,?,?)", (bid, u["id"], int(owner), seal(u["dek"], key, f"member:{bid}:{u['id']}")))


def shared_budgets(c, u):
    out = []
    for r in c.execute("""SELECT m.budget_id FROM members m JOIN budgets b ON b.id=m.budget_id
                           WHERE m.user_id=? AND b.deleted IS NULL ORDER BY m.rowid""", (u["id"],)).fetchall():
        b = open_budget(c, u, r[0])
        out.append({"id": b["id"], "name": b["settings"]["name"], "is_owner": b["is_owner"],
                    "onboarded": b["settings"]["onboarded"],
                    "members": [dict(x) for x in c.execute(
                        "SELECT u.id,COALESCE(NULLIF(u.name,''),u.username) AS name,m.is_owner,u.open_key IS NULL AS encrypted FROM members m JOIN users u ON u.id=m.user_id WHERE m.budget_id=? ORDER BY m.rowid", (b["id"],))]})
    return out


def deleted_budgets(c, u):
    """Deleted shared budgets this person owns and can still bring back."""
    out = []
    for x in c.execute("""SELECT b.id,b.deleted FROM members m JOIN budgets b ON b.id=m.budget_id
                          WHERE m.user_id=? AND m.is_owner=1 AND b.deleted IS NOT NULL ORDER BY b.deleted DESC""", (u["id"],)).fetchall():
        out.append({"id": x["id"], "deleted": x["deleted"], "name": open_budget(c, u, x["id"], True)["settings"]["name"]})
    return out


def leave(c, bid, uid):
    """Remove a member; pass ownership on, and delete a budget nobody is left in."""
    c.execute("DELETE FROM members WHERE budget_id=? AND user_id=?", (bid, uid))
    # Open links hold the budget key, and the leaver may have made them.
    c.execute("DELETE FROM share_invites WHERE budget_id=?", (bid,))
    left = c.execute("SELECT user_id,is_owner FROM members WHERE budget_id=? ORDER BY is_owner DESC,rowid", (bid,)).fetchone()
    if not left:
        c.execute("DELETE FROM budgets WHERE id=?", (bid,))
    elif not left["is_owner"]:
        c.execute("UPDATE members SET is_owner=1 WHERE budget_id=? AND user_id=?", (bid, left["user_id"]))


def route_shared(c, u, method, path, b):
    if (method, path) == ("POST", "/api/shared"):
        bid, key = new_id(), os.urandom(32)
        data = {"name": text(b.get("name"), 40, True), "budget_cents": 0, "onboarded": False}
        c.execute("INSERT INTO budgets(id,shared,data) VALUES(?,1,?)", (bid, seal_json(key, data, "budget:" + bid)))
        add_member(c, u, bid, key, True)
        return {"id": bid}
    if (method, path) == ("POST", "/api/shared/join"):
        code = b.get("code") if isinstance(b.get("code"), str) else ""
        r = c.execute("SELECT * FROM share_invites WHERE hash=? AND expires>?", (sha("id:" + code), int(time.time()))).fetchone()
        if not r:
            raise Bad("That link is invalid or has expired.", 403)
        if c.execute("SELECT 1 FROM members WHERE budget_id=? AND user_id=?", (r["budget_id"], u["id"])).fetchone():
            raise Bad("You're already in that budget.")
        add_member(c, u, r["budget_id"], unseal(sha("key:" + code), r["wrapped"], "share:" + r["budget_id"]), False)
        c.execute("DELETE FROM share_invites WHERE id=?", (r["id"],))
        return {"id": r["budget_id"]}
    m = re.fullmatch(r"/api/shared/([0-9a-f]{16})/restore", path)
    if m and method == "POST" and m[1] != u["id"]:
        if not open_budget(c, u, m[1], True)["is_owner"]:
            raise Bad("Only the budget's owner can do that.", 403)
        c.execute("UPDATE budgets SET deleted=NULL WHERE id=?", (m[1],))
        return {"ok": True}
    m = re.fullmatch(r"/api/shared/([0-9a-f]{16})(?:/(invites|leave|members)(?:/([0-9a-f]{16}))?)?", path)
    if not m or m[1] == u["id"]:
        raise Bad("Not found.", 404)
    bd, what, who = open_budget(c, u, m[1]), m[2], m[3]
    if (method, what, who) == ("POST", "leave", None):
        leave(c, bd["id"], u["id"])
        return {"ok": True}
    if not bd["is_owner"]:
        raise Bad("Only the budget's owner can do that.", 403)
    if (method, what, who) == ("POST", "invites", None):
        code = secrets.token_urlsafe(24)
        c.execute("INSERT INTO share_invites VALUES(?,?,?,?,?)",
                  (new_id(), bd["id"], sha("id:" + code), seal(sha("key:" + code), bd["dek"], "share:" + bd["id"]),
                   int(time.time()) + INVITE_DAYS * 86400))
        return {"code": code, "days": INVITE_DAYS}
    if (method, what) == ("DELETE", "members") and who and who != u["id"]:
        leave(c, bd["id"], who)
        return {"ok": True}
    if (method, what) == ("PUT", None):
        save_settings(c, bd, name=text(b.get("name"), 40, True))
        return {"ok": True}
    if (method, what) == ("DELETE", None):
        c.execute("UPDATE budgets SET deleted=? WHERE id=?", (int(time.time()), bd["id"]))
        c.execute("DELETE FROM share_invites WHERE budget_id=?", (bd["id"],))
        return {"ok": True}
    raise Bad("Not found.", 404)


# ---------- updates ----------
# Installs made with install.sh have a `ledger` command, run by root, that checks GitHub and updates. It writes
# what it finds to UPDATES; the app only reads that, and asks for a check or an update by leaving a request file.
def update_state():
    try:
        x = json.loads(UPDATES.read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(x, dict):
        return None
    out = {k: x.get(k) for k in ("current", "latest", "channel", "checked", "status", "message", "auto")}
    out["available"] = bool(x.get("latest") and x.get("latest") != x.get("current") and x.get("newer"))
    out["requested"] = (UPDATES.parent / "update-request").exists()
    return out


def request_update(action, channel=None):
    if action == "channel" and channel in ("main", "beta"):
        action = "channel " + channel
    elif action not in ("check", "update"):
        raise Bad("Invalid request.")
    if not update_state():
        raise Bad("Updates on this server are managed another way.", 404)
    tmp = UPDATES.parent / "update-request.tmp"
    tmp.write_text(action + "\n")
    os.replace(tmp, UPDATES.parent / "update-request")  # the `ledger` command acts on this, as root


def https_required(c):
    r = c.execute("SELECT value FROM config WHERE key='https_required'").fetchone()
    return bool(r and r["value"] == "1")


def set_https(c, on):
    c.execute("INSERT OR REPLACE INTO config VALUES('https_required',?)", (str(int(on)),))
    if on:  # these tokens have travelled unencrypted
        c.execute("DELETE FROM sessions WHERE https=0")


def source_archive():
    """This exact version's source, which the AGPL entitles users to."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as t:
        for f in sorted(p.name for p in ROOT.glob("*.py")) + ["install.sh", "static", "ops", "tests", "docs", "README.md", "CHANGELOG.md", "LICENSE"]:
            if not (ROOT / f).exists():
                continue
            t.add(ROOT / f, "ledger/" + f, filter=lambda i: i if i.isdir() or i.isfile() else None)
    return out.getvalue()


def aad(table, u, id_):
    return f"{table}:{u['id']}:{id_}"


NO_TRASH = ("categories", "memory", "accounts")


def get_row(c, u, table, id_, deleted=False):
    r = c.execute(f"SELECT * FROM {table} WHERE id=? AND budget_id=?", (id_, u["id"])).fetchone()
    if not r or (table not in NO_TRASH and (r["deleted"] is not None) != deleted):
        raise Bad("Not found.", 404)
    return opened(table, open_json(u["dek"], r["data"], aad(table, u, id_)))


def opened(table, x):
    """Builds 13 to 18 saved gas purchases as kind "pump", which left them out of spending."""
    return {**x, "kind": "expense"} if table == "transactions" and x["kind"] == "pump" else x


def list_rows(c, u, table, where="", args=(), deleted=False):
    if table not in NO_TRASH:
        where += f" AND deleted IS {'NOT ' if deleted else ''}NULL"
    rows = [{"id": r["id"], **opened(table, open_json(u["dek"], r["data"], aad(table, u, r["id"])))} for r in c.execute(
        f"SELECT * FROM {table} WHERE budget_id=? {where} ORDER BY rowid", (u["id"], *args))]
    if table == "categories":  # in the order people chose; ones added since come last, oldest first
        rows.sort(key=lambda x: x.get("pos", 1e9) if isinstance(x.get("pos"), int) else 1e9)
    return rows


def order_categories(c, bd, ids):
    """Number the categories in the order given. Any left out keep their place after them."""
    if not isinstance(ids, list) or len(ids) > 2000 or not all(isinstance(x, str) for x in ids) or len(set(ids)) != len(ids):
        raise Bad("Invalid order.")
    cats = {x["id"]: x for x in list_rows(c, bd, "categories")}
    if any(x not in cats for x in ids):
        raise Bad("A category in that list doesn't exist any more. Reload and try again.")
    for n, id_ in enumerate(ids + [x for x in cats if x not in ids]):
        if cats[id_].get("pos") != n:
            put_cat(c, bd, {**cats[id_], "pos": n}, id_)


def put_cat(c, u, obj, id_=None):
    new = id_ is None
    id_ = id_ or new_id()
    blob = seal_json(u["dek"], {k: v for k, v in obj.items() if k != "id"}, aad("categories", u, id_))
    if new:
        c.execute("INSERT INTO categories VALUES(?,?,?)", (id_, u["id"], blob))
    else:
        c.execute("UPDATE categories SET data=? WHERE id=? AND budget_id=?", (blob, id_, u["id"]))
    return id_


# ---------- budget history ----------
# Amounts are kept as {month: cents}, each applying from that month until the next entry.
# ALWAYS is the amount before any change. Records from before history existed hold one amount.
ALWAYS = "0000-00"


def history(x, key, old):
    return x[key] if isinstance(x.get(key), dict) else {ALWAYS: x.get(old, 0)}


def amount_in(h, month):
    return h[max((m for m in h if m <= month), default=None)] if any(m <= month for m in h) else 0


def next_month(month):
    y, m = map(int, month.split("-"))
    return f"{y + m // 12:04}-{m % 12 + 1:02}"


def change_amount(h, v, when, today):
    """when: now (this month on), next (next month on), or all (every month, past ones too)."""
    if when not in ("now", "next", "all"):
        raise Bad("Choose when the change applies.")
    this = today.isoformat()[:7]
    if when == "all":
        return {ALWAYS: v}
    start = this if when == "now" else next_month(this)
    if amount_in(h, start) == v and not any(m > start for m in h):
        return h
    h = {m: a for m, a in h.items() if m < start}
    return h if amount_in(h, start) == v else {**h, start: v}


def cat_out(x, month, today):
    h, this = history(x, "limits", "limit_cents"), today.isoformat()[:7]
    return {**{k: v for k, v in x.items() if k != "limits"}, "limit_cents": amount_in(h, month), "limit_now": amount_in(h, this),
            "limit_next": amount_in(h, next_month(this))}


def settings_out(v, month, today):
    h, this = history(v, "budgets", "budget_cents"), today.isoformat()[:7]
    return {**{k: x for k, x in v.items() if k != "budgets"}, "budget_cents": amount_in(h, month), "budget_now": amount_in(h, this),
            "budget_next": amount_in(h, next_month(this))}


def parse_cat(b, parent):
    return {"name": text(b.get("name"), 40, True), "icon": text(b.get("icon"), 16),
            "limits": {ALWAYS: cents(b.get("limit_cents", 0))}, "parent": parent, "archived": False}


def parse_until(b, this, parent=None):
    """The last month of a temporary category, such as a trip's; None for an ordinary one."""
    v = b.get("until")
    if v in (None, ""):
        return None
    if parent:
        raise Bad("Only a main category can be temporary. Its sub-categories end with it.")
    if not isinstance(v, str) or not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", v):
        raise Bad("Choose the month it ends after.")
    if v < this:
        raise Bad("A temporary category ends this month or later.")
    return v


def end_temporary(c, bd, today):
    """Temporary categories whose last month is over are archived from the month after, with their sub-categories.
    They stay in the months they were used, and can be brought back by giving them a later end."""
    this, cats = today.isoformat()[:7], list_rows(c, bd, "categories")
    done = {x["id"]: x["until"] for x in cats if x.get("until") and x["until"] < this and not x["archived"] and not x["parent"]}
    if not done:
        return
    now = time.time()
    with writing(c):
        for x in cats:
            until = done.get(x["id"]) or done.get(x["parent"])
            if until and not x["archived"]:
                put_cat(c, bd, {**x, "archived": True, "archived_at": now, "archived_m": next_month(until), "ended": True}, x["id"])


def add_cat(c, u, b, today):
    parent = b.get("parent")
    if parent is not None:
        p = get_row(c, u, "categories", parent if isinstance(parent, str) else "")
        if p["parent"] or p["archived"]:
            raise Bad("Sub-categories can't be nested further.")
    x, this = parse_cat(b, parent), today.isoformat()[:7]
    until = parse_until(b, this, parent)
    return put_cat(c, u, {**x, "limits": {this: x["limits"][ALWAYS]}, "created_m": this, **({"until": until} if until else {})})  # past months didn't have it


# ---------- payment accounts ----------
ACCOUNT_TYPES = ("credit", "debit", "bank", "cash", "other")


def parse_account(b):
    kind, digits = b.get("type"), b.get("last4") or ""
    if kind not in ACCOUNT_TYPES:
        raise Bad("Choose what kind of account it is.")
    if not isinstance(digits, str) or not re.fullmatch(r"(\d{4})?", digits):
        raise Bad("Enter just the last 4 digits, or leave them out.")
    return {"name": text(b.get("name"), 40, True), "type": kind, "last4": digits, "default": b.get("default") is True}


def put_account(c, bd, x, id_=None):
    blob_id = id_ or new_id()
    blob = seal_json(bd["dek"], {k: v for k, v in x.items() if k != "id"}, aad("accounts", bd, blob_id))
    if id_:
        c.execute("UPDATE accounts SET data=? WHERE id=?", (blob, id_))
    else:
        c.execute("INSERT INTO accounts VALUES(?,?,?)", (blob_id, bd["id"], blob))
    return blob_id


def save_account(c, bd, x, id_=None):
    if x["default"]:  # only one
        for y in list_rows(c, bd, "accounts"):
            if y["default"] and y["id"] != id_:
                put_account(c, bd, {**y, "default": False}, y["id"])
    return put_account(c, bd, x, id_)


def parse_account_id(c, bd, b, current=None):
    v = b.get("account_id")
    if v in (None, ""):
        return None
    try:
        x = get_row(c, bd, "accounts", v if isinstance(v, str) else "")
    except Bad:
        raise Bad("Choose an account from the list.")
    if x["archived"] and v != current:
        raise Bad("Choose an account from the list.")
    return v


def match_account(c, bd, digits):
    """The account a scanned receipt belongs to: by card digits if it shows any, else the default."""
    live = [x for x in list_rows(c, bd, "accounts") if not x["archived"]]
    found = [x["id"] for x in live if (x["last4"] == digits if digits else x["default"])]
    return found[0] if len(found) == 1 else None


def parse_tx(c, u, b, current=None, account=None):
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
            "category_id": cat, "note": text(b.get("note"), 120), "account_id": parse_account_id(c, u, b, account)}


def local_today(q):
    """The browser's date (time zones differ), kept within a day of ours."""
    now = dt.date.fromisoformat(os.environ["LEDGER_TEST_TODAY"]) if os.environ.get("LEDGER_TEST_TODAY") else dt.date.today()  # tests only
    try:
        d = dt.date.fromisoformat(q.get("today", ""))
    except ValueError:
        return now
    return max(now - dt.timedelta(days=1), min(now + dt.timedelta(days=1), d))


# ---------- recurring ----------
FREQ = {"weekly": (7, 0), "biweekly": (14, 0), "monthly": (0, 1), "quarterly": (0, 3), "yearly": (0, 12)}  # days, months


def occurrences(rule, after=""):
    """Dates of a rule later than `after`, in order. Short months use their last day."""
    start, (days, months) = dt.date.fromisoformat(rule["date"]), FREQ[rule["freq"]]
    for i in range(5000):
        if days:
            d = start + dt.timedelta(days=days * i)
        else:
            y, m = divmod(start.year * 12 + start.month - 1 + months * i, 12)
            d = dt.date(y, m + 1, min(start.day, calendar.monthrange(y, m + 1)[1]))
        if rule["end"] and d.isoformat() > rule["end"]:
            return
        if d.isoformat() > after:
            yield d.isoformat()


def next_date(rule):
    return None if rule["paused"] else next(occurrences(rule, rule["last"]), None)


def put_rule(c, bd, rule, id_=None):
    blob_id = id_ or new_id()
    blob = seal_json(bd["dek"], rule, aad("recurring", bd, blob_id))
    if id_:
        c.execute("UPDATE recurring SET data=? WHERE id=?", (blob, id_))
    else:
        c.execute("INSERT INTO recurring(id,budget_id,data) VALUES(?,?,?)", (blob_id, bd["id"], blob))
    return blob_id


def parse_rule(c, bd, b, today, old=None):
    t = parse_tx(c, bd, b, old and old["category_id"], old and old.get("account_id"))
    if b.get("freq") not in FREQ:
        raise Bad("Choose how often it repeats.")
    d = dt.date.fromisoformat(t["date"])
    if not (old and old["date"] == t["date"]) and not today - dt.timedelta(days=366) <= d <= today + dt.timedelta(days=3660):
        raise Bad("Start within the last year or the next ten.")
    end = b.get("end") or ""
    try:
        end = end and dt.date.fromisoformat(end).isoformat()
    except (TypeError, ValueError):
        raise Bad("Choose a valid end date.")
    if end and end < t["date"]:
        raise Bad("The end date is before the start.")
    return {**t, "freq": b["freq"], "end": end, "paused": b.get("paused") is True}


def skip_missed(c, bd, rule, id_, today):
    yesterday = (today - dt.timedelta(days=1)).isoformat()
    put_rule(c, bd, {**rule, "last": max(rule["last"], yesterday)}, id_)


def run_recurring(c, bd, today):
    """Add entries that have come due. Only possible while someone with the key is signed in."""
    today = today.isoformat()

    def due():
        return [x for x in list_rows(c, bd, "recurring") if (next_date(x) or "9999") <= today]
    if not due():
        return
    with writing(c):
        for rule in due():
            id_ = rule.pop("id")
            for d in occurrences(rule, rule["last"]):
                if d > today:
                    break
                # A fixed id per date means two people opening the budget at once can't add it twice.
                tid = hashlib.sha256(f"{id_}:{d}".encode()).hexdigest()[:16]
                t = {"date": d, **{k: rule[k] for k in ("kind", "amount_cents", "category_id", "note", "by", "by_id")}, "account_id": rule.get("account_id"), "recurring": id_}
                c.execute("INSERT OR IGNORE INTO transactions(id,budget_id,month,data) VALUES(?,?,?,?)",
                          (tid, bd["id"], d[:7], seal_json(bd["dek"], t, aad("transactions", bd, tid))))
                rule["last"] = d
            put_rule(c, bd, rule, id_)


# ---------- search and statistics ----------
def in_account(t, want):
    return not want or (t.get("account_id") or "none") == want


def statistics(c, bd, q, today):
    """Detailed figures for a period. A receipt split between categories is one purchase."""
    def day(k):
        try:
            return dt.date.fromisoformat(q.get(k, ""))
        except ValueError:
            return None
    start, end = day("from"), day("to") or today
    cats = {x["id"]: x for x in list_rows(c, bd, "categories")}
    top = lambda t: (cats.get(t["category_id"]) or {}).get("parent") or t["category_id"]
    acct, cat = q.get("account"), q.get("cat")
    if start and start > end:
        raise Bad("The start date is after the end date.")
    before = start - (end - start) - dt.timedelta(days=1) if start and start.year > 1 and (end - start).days < 36500 and start.toordinal() > (end - start).days + 2 else None
    where, args = " AND month<=?", [end.isoformat()[:7]]
    if before:
        where, args = where + " AND month>=?", args + [before.isoformat()[:7]]
    rows = [t for t in list_rows(c, bd, "transactions", where, args)
            if t["date"] <= end.isoformat() and (not cat or cat in (t["category_id"], top(t)))]
    now = [t for t in rows if not start or t["date"] >= start.isoformat()]
    spent_all = [t for t in now if t["kind"] == "expense"]
    spent = [t for t in spent_all if in_account(t, acct)]
    prev = [t for t in rows if before and before.isoformat() <= t["date"] < start.isoformat() and t["kind"] == "expense" and in_account(t, acct)]
    total = sum(t["amount_cents"] for t in spent)

    purchases = {}
    for t in spent:
        p = purchases.setdefault(t.get("receipt") or t["id"], {"id": t["id"], "receipt": t.get("receipt"), "date": t["date"], "note": t["note"],
                                                               "category_id": t["category_id"], "amount_cents": 0, "account_id": t.get("account_id")})
        p["amount_cents"] += t["amount_cents"]
    purchases = list(purchases.values())

    def group(items, key, label=lambda t: None):
        out = {}
        for t in items:
            k = key(t)
            if k is not None:
                g = out.setdefault(k, {"key": k, "total": 0, "count": 0, "last": "", "label": None})
                g["total"] += t["amount_cents"]
                g["count"] += 1
                if t["date"] >= g["last"]:
                    g["last"], g["label"] = t["date"], label(t)
        return sorted(out.values(), key=lambda g: -g["total"])

    lines = [{**i, "date": t["date"], "key": receipts.norm(i["name"])} for t in spent if not t.get("fuel") for i in t.get("items", ())]
    items = group([x for x in lines if x["key"]], lambda x: x["key"], lambda x: (x["name"], x["amount_cents"]))
    fuel = [t for t in spent if (t.get("fuel") or {}).get("quantity")]
    # Count days from the first month with any entries, so a long period isn't diluted by time before you started.
    oldest = c.execute("SELECT min(month) FROM transactions WHERE budget_id=? AND deleted IS NULL", (bd["id"],)).fetchone()[0]
    begin = max(start or dt.date.min, dt.date.fromisoformat((oldest or end.isoformat()[:7]) + "-01"))
    days = (end - begin).days + 1
    weekday = [0] * 7
    for p in purchases:
        weekday[dt.date.fromisoformat(p["date"]).weekday()] += p["amount_cents"]

    accounts = {}
    for t in now:
        a = accounts.setdefault(t.get("account_id") or "none", {"spent": 0, "income": 0, "buys": set(), "cats": {}, "months": {}, "last": ""})
        if t["kind"] == "income":
            a["income"] += t["amount_cents"]
            continue
        a["spent"] += t["amount_cents"]
        a["buys"].add(t.get("receipt") or t["id"])
        a["cats"][top(t)] = a["cats"].get(top(t), 0) + t["amount_cents"]
        a["months"][t["date"][:7]] = a["months"].get(t["date"][:7], 0) + t["amount_cents"]
        a["last"] = max(a["last"], t["date"])
    return {
        "total": total, "count": len(purchases), "days": max(days, 1),
        "previous": sum(t["amount_cents"] for t in prev) if before else None,
        "largest": sorted(purchases, key=lambda p: -p["amount_cents"])[:5],
        "categories": group(spent, top),
        "stores": group(purchases, lambda p: receipts.norm_store(p["note"]) or None, lambda p: p["note"])[:25],
        "store_count": len({receipts.norm_store(p["note"]) for p in purchases} - {""}),
        "items": [{**g, "label": g["label"][0], "price": g["label"][1]} for g in items[:25]], "item_count": len(items),
        "weekday": weekday,
        "fuel": {u: {"total": sum(t["amount_cents"] for t in f), "quantity": round(sum(t["fuel"]["quantity"] for t in f), 3), "count": len(f)}
                 for u in ("gallons", "liters") for f in [[t for t in fuel if t["fuel"]["unit"] == u]] if f},
        "accounts": sorted(({"id": k, "spent": a["spent"], "income": a["income"], "count": len(a["buys"]), "last": a["last"], "months": a["months"],
                             "top": max(a["cats"], key=a["cats"].get) if a["cats"] else None} for k, a in accounts.items()), key=lambda a: -a["spent"]),
        "all_spent": sum(t["amount_cents"] for t in spent_all)}


def search(c, bd, q):
    def number(k):
        v = q.get(k, "")
        return int(v) if re.fullmatch(r"\d{1,12}", v) else None

    def day(k):
        v = q.get(k, "")
        return v if re.fullmatch(r"\d{4}-\d\d-\d\d", v) else ""
    cats = {x["id"]: x for x in list_rows(c, bd, "categories")}
    words, kind, cat, who, acct = q.get("q", "").casefold().split(), q.get("kind"), q.get("cat"), q.get("who"), q.get("account")
    lo, hi, start, end = number("min"), number("max"), day("from"), day("to")
    where, args = "", []
    if start:
        where, args = where + " AND month>=?", args + [start[:7]]
    if end:
        where, args = where + " AND month<=?", args + [end[:7]]
    found = []
    for t in list_rows(c, bd, "transactions", where, args):
        x = cats.get(t["category_id"]) or {}
        parent = cats.get(x.get("parent")) or {}
        hay = " ".join((t["note"], *(i["name"] for i in t.get("items", ())), x.get("name", ""), parent.get("name", ""), "income" if t["kind"] == "income" else "",
                        f"{t['amount_cents'] / 100:.2f}")).casefold()
        if (all(w in hay for w in words) and (not kind or t["kind"] == kind) and (not who or t.get("by_id") == who) and in_account(t, acct)
                and (not cat or cat in (t["category_id"], x.get("parent"))) and (lo is None or t["amount_cents"] >= lo)
                and (hi is None or t["amount_cents"] <= hi) and (not start or t["date"] >= start) and (not end or t["date"] <= end)):
            found.append(t)
    found = sorted(found[::-1], key=lambda t: t["date"], reverse=True)
    return {"transactions": found[:300], "count": len(found),
            **{k: sum(t["amount_cents"] for t in found if t["kind"] == k) for k in ("expense", "income")}}


def trends(c, bd, q, today):
    n = {"6": 6, "12": 12, "24": 24}.get(q.get("n"), 6)
    last = today.year * 12 + today.month - 1
    months = {f"{i // 12:04}-{i % 12 + 1:02}": {"income": 0, "by": {}} for i in range(last - n + 1, last + 1)}
    for t in list_rows(c, bd, "transactions", "AND month BETWEEN ? AND ?", (min(months), max(months))):
        m = months[t["date"][:7]]
        if t["kind"] == "income":
            m["income"] += t["amount_cents"]
        else:
            m["by"][t["category_id"]] = m["by"].get(t["category_id"], 0) + t["amount_cents"]
    return {"months": [{"m": k, **v} for k, v in months.items()]}


# ---------- notifications ----------
def vapid_key(c):
    r = c.execute("SELECT value FROM config WHERE key='vapid'").fetchone()
    if not r:
        c.execute("INSERT OR IGNORE INTO config VALUES('vapid',?)", (push.b64(push.new_private()),))
        r = c.execute("SELECT value FROM config WHERE key='vapid'").fetchone()
    return push.unb64(r["value"])


def notify(c, uid, message):
    """Send to every device this person turned notifications on for. Returns how many accepted it."""
    sent, began, devices = 0, time.monotonic(), c.execute("SELECT * FROM push WHERE user_id=?", (uid,)).fetchall()
    for d in devices:
        try:
            ok = push.send(d["endpoint"], d["p256dh"], d["auth"], vapid_key(c), message)
        except Exception as e:
            print("Notification failed:", repr(e), file=sys.stderr, flush=True)
            continue
        sent += ok is True
        if ok is None:  # that browser unsubscribed
            c.execute("DELETE FROM push WHERE endpoint=?", (d["endpoint"],))
    if devices:
        log(f"Notification: {sent} of {len(devices)} device{'s' if len(devices) != 1 else ''} accepted it, in {time.monotonic() - began:.1f}s")
    return sent


def notify_scan(c, bd, id_, status, data, about):
    what = "Gas pump" if about.get("kind") == "pump" else "Receipt"
    if status == "failed":
        title, body = f"{what} couldn't be read", "Open Ledger to try again or enter it by hand."
    else:
        n = sum(not x["category_id"] or x.get("by") != "memory" for x in data["items"])
        title = f"{what} ready" + (f": {data['merchant']}" if data.get("merchant") else "")
        body = f"{n} item{'' if n == 1 else 's'} to check." if n else "Nothing new. Ready to save."
    notify(c, about["by_id"], {"title": title, "body": body, "tag": id_, "receipt": id_, "b": bd["id"] if bd["shared"] else ""})


def route_push(c, u, method, path, b):
    if (method, path) == ("GET", "/api/push"):
        return {"key": push.b64(push.point(push.load_private(vapid_key(c)).public_key()))}
    if (method, path) == ("POST", "/api/push"):
        sub = push.check(b.get("subscription"))
        if not sub:
            raise Bad("This browser's notification service isn't supported.")
        with writing(c):
            if c.execute("SELECT count(*) FROM push WHERE user_id=? AND endpoint<>?", (u["id"], sub[0])).fetchone()[0] >= 20:
                raise Bad("Turn notifications off on another device first.")
            c.execute("INSERT OR REPLACE INTO push VALUES(?,?,?,?,?)", (sub[0], u["id"], sub[1], sub[2], int(time.time())))
        return {"ok": True}
    if (method, path) == ("DELETE", "/api/push"):
        with writing(c):
            c.execute("DELETE FROM push WHERE endpoint=? AND user_id=?", (str(b.get("endpoint")), u["id"]))
        return {"ok": True}
    if (method, path) == ("POST", "/api/push/test"):
        LIMIT.attempt((("push", u["id"]), 10))
        n = notify(c, u["id"], {"title": "Ledger", "body": "Notifications are working.", "tag": "test"})
        if not n:
            raise Bad("The notification couldn't be sent. Turn notifications off and on again.")
        return {"sent": n}
    raise Bad("Not found.", 404)


# ---------- receipts ----------
SCANNING, SCAN_LOCK = {}, threading.Lock()  # receipt id -> progress
STAGES = {"looking": 60, "reading": 45, "sorting": 60, "checking": 70}  # seconds to expect until we've measured this server
OLLAMA_SLOT = threading.Semaphore(1)  # one photo at a time, so a home server isn't overwhelmed


def scan_config(c):
    r = c.execute("SELECT value FROM config WHERE key='scanning'").fetchone()
    return json.loads(r["value"]) if r else None


def scan_target(config):
    """Where receipts go to be read: an Ollama address, or an online service with its key."""
    p = config.get("provider", "ollama")
    return config["url"] if p == "ollama" else {"provider": p, "base": config["url"], "key": config.get("key", "")}


def category_choices(c, bd):
    live = {x["id"]: x for x in list_rows(c, bd, "categories") if not x["archived"]}
    return [(x["id"], (live[x["parent"]]["name"] + " > " if x["parent"] in live else "") + x["name"]) for x in live.values()]


def is_duplicate(c, bd, data):
    """Whether a receipt with the same store, date and total is already saved."""
    total = lambda x: sum(i["amount_cents"] for i in x.get("items", ())) + x.get("extra_cents", 0)
    for r in c.execute("SELECT * FROM receipts WHERE budget_id=? AND status='saved' AND deleted IS NULL", (bd["id"],)).fetchall():
        x = open_json(bd["dek"], r["data"], aad("receipts", bd, r["id"]))
        if x.get("date") == data["date"] and total(x) == total(data) and receipts.norm_store(x.get("merchant", "")) == receipts.norm_store(data["merchant"]):
            return True
    return False


def put_receipt(c, bd, id_, status, data):
    c.execute("UPDATE receipts SET status=?,data=? WHERE id=?", (status, seal_json(bd["dek"], data, aad("receipts", bd, id_)), id_))


def scan_times(c):
    r = c.execute("SELECT value FROM config WHERE key='scan_times'").fetchone()
    return {**STAGES, **(json.loads(r["value"]) if r else {})}


def stages_for(kind, config):
    return ["looking", "reading"] + (["sorting"] + (["checking"] if config.get("check_model") else []) if kind != "pump" else [])


def track(id_):
    """A progress callback that also measures stages, and stops the work if the receipt was discarded."""
    def progress(stage, n=0, of=0):
        with SCAN_LOCK:
            p = SCANNING.get(id_)
            if not p or p.get("cancel"):
                raise receipts.Cancelled
            now = time.monotonic()
            if p["stage"] != stage:
                if p["stage"] in STAGES:
                    p["took"][p["stage"]] = now - p["since"]
                p.update(stage=stage, since=now)
            p.update(n=n, of=of)
    return progress


def progress_out(id_, times):
    with SCAN_LOCK:
        p = dict(SCANNING.get(id_) or {})
    if not p:
        return None
    if p["stage"] == "queued":
        return {"stage": "queued", "percent": 0, "n": 0, "of": 0, "left": None, "kind": p["kind"]}
    order = p["stages"] if p["stage"] in p["stages"] else list(STAGES)
    total = sum(times[k] for k in order)
    before = sum(times[k] for k in order[:order.index(p["stage"])])
    here = min(time.monotonic() - p["since"], times[p["stage"]] * .95)
    if p["of"]:
        here = max(here, times[p["stage"]] * .95 * p["n"] / p["of"])
    return {"stage": p["stage"], "percent": round(100 * (before + here) / total), "n": p["n"], "of": p["of"], "left": round(total - before - here), "kind": p["kind"]}


def about_of(x):
    """What a receipt keeps when it's read again."""
    return {k: x[k] for k in ("by", "by_id", "kind", "taken", "account_id") if k in x}


def done_scanning(id_, mine):
    """This scan's mark goes, unless a newer scan of the same receipt has already taken its place."""
    with SCAN_LOCK:
        if SCANNING.get(id_) is mine:
            SCANNING.pop(id_)


def scan_job(bd, id_, config, today, about):
    """Runs in the background, holding the budget's key only until it finishes."""
    with SCAN_LOCK:
        mine = SCANNING.get(id_)
    try:
        with OLLAMA_SLOT, closing(connect()) as c:
            images = [unseal(bd["dek"], x["data"], f"image:{bd['id']}:{id_}:{x['n']}") for x in
                      c.execute("SELECT n,data FROM receipt_images WHERE receipt_id=? ORDER BY n", (id_,)).fetchall()]
            progress, began = track(id_), time.monotonic()
            try:
                if not images:
                    raise receipts.ScanError("The photo has been erased.")
                learn_from_past(c, bd)
                status, cats, memory = "review", category_choices(c, bd), list_rows(c, bd, "memory")
                if about.get("kind") == "pump":
                    data = receipts.read_pump(scan_target(config), config["model"], images, dt.date.fromisoformat(about["taken"]), progress)
                    receipts.fuel_category(data, cats, memory)
                else:
                    data = receipts.read(scan_target(config), config["model"], images, today, progress)
                    try:
                        receipts.categorize(scan_target(config), config["text_model"] or config["model"], data, cats, memory, progress, config.get("check_model", ""))
                    except receipts.ScanError as e:
                        data["note"] = f"Categories couldn't be suggested this time. {e}"
                data["duplicate"] = is_duplicate(c, bd, data)
                if not about.get("account_id"):
                    data["account_id"] = match_account(c, bd, data.get("last4", ""))
                with SCAN_LOCK:
                    p = SCANNING[id_]
                    p["took"][p["stage"]] = time.monotonic() - p["since"]
                    took = p["took"]
                old = scan_times(c)
                if about.get("kind") != "pump":  # quicker, so it would skew the estimates
                    c.execute("INSERT OR REPLACE INTO config VALUES('scan_times',?)",
                              (json.dumps({k: round((old[k] + took[k]) / 2 if k in took else old[k], 1) for k in STAGES}),))
            except receipts.Cancelled:
                return
            except receipts.ScanError as e:
                status, data = "failed", {"error": str(e)}
            except Exception:
                print(f"Scan {id_} failed:\n{traceback.format_exc()}", file=sys.stderr, flush=True)
                status, data = "failed", {"error": "Something went wrong reading the receipt."}
            log(f"Scan {id_}: {status} after {time.monotonic() - began:.0f}s" + (f" ({data.get('error')})" if status == "failed" else f", {len(data.get('items', ()))} items"))
            with writing(c):
                r = c.execute("SELECT data FROM receipts WHERE id=? AND deleted IS NULL AND status='reading'", (id_,)).fetchone()
                if r:
                    old = open_json(bd["dek"], r["data"], aad("receipts", bd, id_))
                    live = {x["id"] for x in list_rows(c, bd, "categories") if not x["archived"]}
                    for i in data.get("items", ()):  # categories may have been removed or merged meanwhile
                        for k in ("category_id", "guess", "guess2"):
                            if i.get(k) and i[k] not in live:
                                i[k] = None
                    put_receipt(c, bd, id_, status, {**about_of(old), **data})
                # Finished, though still marked until the result is saved for all to see: so the receipt never
                # shows as reading with no scan, and "Try again" straight after may already start a new one
                with SCAN_LOCK:
                    if mine:
                        mine["done"] = True
            done_scanning(id_, mine)
            if r:
                notify_scan(c, bd, id_, status, data, about)
    except Exception:
        print(f"Scan {id_} failed:\n{traceback.format_exc()}", file=sys.stderr, flush=True)
    finally:
        done_scanning(id_, mine)


@contextmanager
def scanning(bd, id_, config, today, about):
    """Around saving a receipt as "reading": its scan is marked as running before that is saved, so nobody sees it
    reading with no scan behind it (which shows as interrupted), and starts once it is. Already running: nothing new."""
    with SCAN_LOCK:
        mine = None if id_ in SCANNING and not SCANNING[id_].get("done") else {"stage": "queued", "since": time.monotonic(), "n": 0, "of": 0, "took": {},
                                             "kind": about.get("kind", ""), "stages": stages_for(about.get("kind"), config)}
        if mine:
            SCANNING[id_] = mine
    try:
        yield
    except BaseException:
        if mine:
            done_scanning(id_, mine)
        raise
    if mine:
        threading.Thread(target=scan_job, args=(bd, id_, config, today, about), daemon=True).start()


def scans_now():
    with SCAN_LOCK:
        return set(SCANNING)


def receipt_out(r, x, before):
    """before: the scans running before r was read. Reading, with no scan running either then or now: it was cut off,
    e.g. the server restarted. (A scan finishing between the two is in before; one starting is in SCANNING.)"""
    status = r["status"]
    if status == "reading" and r["id"] not in before and r["id"] not in scans_now():
        status, x = "failed", {**x, "error": "Reading was interrupted."}
    return {"id": r["id"], "status": status, "created": r["created"], **x}


def pending_receipts(c, bd):
    times, before = scan_times(c), scans_now()
    return [{**{k: x.get(k) for k in ("id", "status", "created", "merchant", "by", "kind")}, "progress": progress_out(x["id"], times)} for x in (
        receipt_out(r, open_json(bd["dek"], r["data"], aad("receipts", bd, r["id"])), before) for r in c.execute(
            "SELECT * FROM receipts WHERE budget_id=? AND deleted IS NULL AND status<>'saved' ORDER BY created", (bd["id"],)).fetchall())]


def receipt_row(c, bd, id_):
    r = c.execute("SELECT * FROM receipts WHERE id=? AND budget_id=? AND deleted IS NULL", (id_, bd["id"])).fetchone()
    if not r:
        raise Bad("Not found.", 404)
    return r, open_json(bd["dek"], r["data"], aad("receipts", bd, id_))


def memory_id(bd, store, name):
    # One entry per store and item; the keyed id reveals neither.
    return hmac.new(bd["dek"], f"{receipts.norm_store(store)}|{receipts.norm(name)}".encode(), "sha256").hexdigest()[:16]


def learn(c, bd, store, items, only_new=False):
    """Remember every line of a receipt someone has confirmed. An item put in two categories at once
    is remembered as mixed, so we keep asking about it."""
    seen = {}
    for x in items:
        if receipts.norm(x["name"]):
            seen.setdefault(receipts.norm(x["name"]), []).append(x)
    for same in seen.values():
        last, id_ = same[-1], memory_id(bd, store, same[-1]["name"])
        if only_new and c.execute("SELECT 1 FROM memory WHERE id=? AND budget_id=?", (id_, bd["id"])).fetchone():
            continue
        entry = {"store": receipts.norm_store(store), "item": receipts.norm(last["name"]), "label": last["name"], "category_id": last["category_id"],
                 "at": time.time(), "mixed": len({x["category_id"] for x in same}) > 1}
        c.execute("INSERT OR REPLACE INTO memory VALUES(?,?,?)", (id_, bd["id"], seal_json(bd["dek"], entry, aad("memory", bd, id_))))


def learn_from_past(c, bd):
    """Once per budget: receipts saved before every line was remembered still teach us."""
    flag = "learned:" + bd["id"]
    if c.execute("SELECT 1 FROM config WHERE key=?", (flag,)).fetchone():
        return
    with writing(c):
        for r in c.execute("SELECT * FROM receipts WHERE budget_id=? AND status='saved' AND deleted IS NULL ORDER BY created DESC", (bd["id"],)).fetchall():
            x = open_json(bd["dek"], r["data"], aad("receipts", bd, r["id"]))
            if x.get("kind") != "pump":
                learn(c, bd, x.get("merchant", ""), x.get("items", ()), only_new=True)
        c.execute("INSERT OR REPLACE INTO config VALUES(?,'1')", (flag,))


def write_receipt_tx(c, bd, id_, x, totals, previous, deleted=None):
    """Replace a receipt's transactions: one for each category."""
    for t in previous:
        c.execute("DELETE FROM transactions WHERE id=? AND budget_id=?", (t, bd["id"]))
    tx = []
    for cat, v in totals.items():
        tid = hashlib.sha256(f"{id_}:{cat}".encode()).hexdigest()[:16]
        t = {"date": x["date"], "kind": "expense", "amount_cents": v, "category_id": cat, "note": x["merchant"] or ("Gas" if x.get("kind") else "Receipt"),
             **{k: x[k] for k in ("by", "by_id", "account_id", "fuel") if k in x}, "receipt": id_,
             "items": [{"name": i["name"], "amount_cents": i["amount_cents"]} for i in x["items"] if i["category_id"] == cat]}
        c.execute("INSERT INTO transactions(id,budget_id,month,data,deleted) VALUES(?,?,?,?,?)",
                  (tid, bd["id"], x["date"][:7], seal_json(bd["dek"], t, aad("transactions", bd, tid)), deleted))
        tx.append(tid)
    return tx


# ---------- merging categories ----------
def all_rows(c, bd, table):
    """(row, contents) for every record, deleted ones too."""
    return [(x, opened(table, open_json(bd["dek"], x["data"], aad(table, bd, x["id"])))) for x in c.execute(f"SELECT * FROM {table} WHERE budget_id=?", (bd["id"],)).fetchall()]


def rewrite(c, bd, table, id_, x):
    c.execute(f"UPDATE {table} SET data=? WHERE id=?", (seal_json(bd["dek"], x, aad(table, bd, id_)), id_))


def category_usage(c, bd, id_):
    get_row(c, bd, "categories", id_)
    return {"transactions": sum(x["category_id"] == id_ for r, x in all_rows(c, bd, "transactions") if r["deleted"] is None),
            "learned": sum(x["category_id"] == id_ for _, x in all_rows(c, bd, "memory")),
            "recurring": sum(x["category_id"] == id_ for r, x in all_rows(c, bd, "recurring") if r["deleted"] is None)}


def combine(a, b, how):
    """Two amount histories as one."""
    return {m: how(amount_in(a, m), amount_in(b, m)) for m in {*a, *b}}


def merge_category(c, bd, id_, into, add_budget):
    cats = {x["id"]: x for x in list_rows(c, bd, "categories")}
    a, b = cats.get(id_), cats.get(into)
    if not a or not b or a["archived"] or b["archived"] or id_ == into:
        raise Bad("Choose another category to merge into.", 404 if not a else 400)
    if b["parent"] == id_:
        raise Bad("A category can't be merged into its own sub-category. Merge the sub-category instead.")
    kids = [x for x in cats.values() if x["parent"] == id_]
    if kids and b["parent"]:
        raise Bad("This has sub-categories, so it can only be merged into a main category.")
    move = lambda v: into if v == id_ else v

    # Budgets, so past months keep what was set aside for the two together.
    mine, theirs = history(a, "limits", "limit_cents"), history(b, "limits", "limit_cents")
    limits = theirs
    if a["parent"] == into:  # the parent's budget already covers it; keep the parent's real total
        parts = {ALWAYS: 0}
        for x in cats.values():
            if x["parent"] == into and not x["archived"]:
                parts = combine(parts, history(x, "limits", "limit_cents"), lambda p, q: p + q)
        limits = combine(theirs, parts, max)
    elif add_budget:
        limits = combine(theirs, mine, lambda p, q: p + q)
    both = {**b, "limits": limits}
    both.pop("limit_cents", None)
    if not a.get("created_m") or not b.get("created_m"):
        both.pop("created_m", None)
    else:
        both["created_m"] = min(a["created_m"], b["created_m"])
    put_cat(c, bd, both, into)
    for x in kids:
        put_cat(c, bd, {**x, "parent": into}, x["id"])

    for r, x in all_rows(c, bd, "receipts"):
        items = x.get("items", ())
        if not any(id_ in (i.get("category_id"), i.get("guess"), i.get("guess2")) for i in items):
            continue
        for i in items:
            i.update({k: move(i[k]) for k in ("category_id", "guess", "guess2") if k in i})
            if i.get("guess2") and i["guess2"] == i.get("guess"):
                i.pop("guess2")
        if r["status"] == "saved":
            x["tx"] = write_receipt_tx(c, bd, r["id"], x, receipts.split(items, x["extra_cents"]), x.get("tx", ()), r["deleted"])
        rewrite(c, bd, "receipts", r["id"], x)
    for table in ("transactions", "recurring", "memory"):
        for r, x in all_rows(c, bd, table):
            if x["category_id"] == id_:
                rewrite(c, bd, table, r["id"], {**x, "category_id": into})
    c.execute("DELETE FROM categories WHERE id=? AND budget_id=?", (id_, bd["id"]))


def save_receipt(c, bd, u, id_, b):
    r, old = receipt_row(c, bd, id_)
    if r["status"] == "reading" and id_ in SCANNING:
        raise Bad("That receipt isn't ready yet.")
    raw = b.get("items")
    if not isinstance(raw, list) or not 1 <= len(raw) <= receipts.MAX_ITEMS or not all(isinstance(x, dict) for x in raw):
        raise Bad("A receipt needs at least one item.")
    before = {x["k"]: x for x in old.get("items", ())}
    used = {x["category_id"] for x in before.values()}
    live = {x["id"] for x in list_rows(c, bd, "categories") if not x["archived"] or x["id"] in used}
    items = []
    for x in raw:
        if not isinstance(x.get("category_id"), str) or x["category_id"] not in live:
            raise Bad("Choose a category for every item.")
        a = x.get("amount_cents")
        if type(a) is not int or not 0 < abs(a) <= MAX_CENTS:
            raise Bad("Enter a valid amount for every item.")
        off = x.get("off_cents", 0)  # a saving printed under the item, which is part of the discounts
        items.append({"k": x["k"] if type(x.get("k")) is int else -1, "name": text(x.get("name"), 80, True), "amount_cents": a, "category_id": x["category_id"],
                      **({"off_cents": off} if type(off) is int and 0 < off < a else {})})
    credit, count = b.get("credit_cents", old.get("credit_cents", 0)), b.get("count_credit", old.get("count_credit", True))
    if type(credit) is not int or not 0 <= credit <= MAX_CENTS or type(count) is not bool:
        raise Bad("Enter a valid amount.")
    if any(k in b for k in ("tax_cents", "fees_cents", "discount_cents")):
        part = {k: b.get(k, 0) for k in ("tax_cents", "fees_cents", "discount_cents")}
        # Tax can be negative on a return; fees and discounts are amounts, so the sign is in the sum.
        if any(type(v) is not int or abs(v) > MAX_CENTS for v in part.values()) or part["fees_cents"] < 0 or part["discount_cents"] < 0:
            raise Bad("Enter tax, tips and discounts as amounts, like 3.91.")
        extra = part["tax_cents"] + part["fees_cents"] - part["discount_cents"]
    else:  # one combined amount, as before build 30
        extra, part = b.get("extra_cents", 0), {}
        if type(extra) is not int or abs(extra) > MAX_CENTS:
            raise Bad("Enter a valid amount.")
    if sum(x.get("off_cents", 0) for x in items) > part.get("discount_cents", 0):
        for x in items:  # the discounts were changed to less than the items' savings: share them all out instead
            x.pop("off_cents", None)
    store = text(b.get("merchant"), 60)
    try:
        date = dt.date.fromisoformat(b["date"]).isoformat()
    except (KeyError, TypeError, ValueError):
        raise Bad("Choose a valid date.")
    try:
        # Paid partly with a gift card or store credit: the person chooses whether that part counts as spending.
        totals = receipts.split(items, extra - (0 if count else credit))
    except receipts.ScanError as e:
        raise Bad(str(e))
    if any(not 0 < v <= MAX_CENTS for v in totals.values()):
        raise Bad("Each category's items must add up to more than zero." if count or not credit else "Without the gift card part, each category must still add up to more than zero.")
    if credit and u["settings"].get("count_gift_cards", True) != count:  # the next receipt starts with the same choice
        save_settings(c, {"id": u["id"], "dek": u["dek"], "shared": False, "settings": u["settings"]}, count_gift_cards=count)
    learn(c, bd, store, items)
    for k, x in enumerate(items):
        x["k"] = k
    account = parse_account_id(c, bd, b, old.get("account_id"))
    by = {"by": old["by"], "by_id": old["by_id"], "account_id": account}
    pump = {k: old[k] for k in ("kind", "fuel") if k in old}
    tx = write_receipt_tx(c, bd, id_, {"merchant": store, "date": date, "items": items, **by, **pump}, totals, old.get("tx", ()))
    gift = {"credit_cents": credit, "count_credit": count} if credit else {}
    put_receipt(c, bd, id_, "saved", {"merchant": store, "date": date, "items": items, "extra_cents": extra, **part, "tx": tx, **by, **pump, **gift})


def route_receipts(h, c, u, bd, method, path, b, today):
    config = scan_config(c)
    if (method, path) == ("POST", "/api/receipts"):
        if not config:
            raise Bad("Receipt scanning isn't set up on this server.")
        try:
            images = receipts.decode_images(b.get("images"))
        except receipts.ScanError as e:
            raise Bad(str(e))
        about = {"by": u["name"], "by_id": u["id"]}
        if parse_account_id(c, bd, b):
            about["account_id"] = b["account_id"]
        if b.get("kind") == "pump":
            try:
                taken = dt.date.fromisoformat(b.get("taken") or "")
            except (TypeError, ValueError):
                taken = today
            about.update(kind="pump", taken=(taken if today - dt.timedelta(days=730) <= taken <= today else today).isoformat())
        id_ = new_id()
        with scanning(bd, id_, config, today, about), writing(c):
            if c.execute("SELECT count(*) FROM receipts WHERE budget_id=? AND deleted IS NULL AND status<>'saved'", (bd["id"],)).fetchone()[0] >= 20:
                raise Bad("Review or delete some waiting receipts first.")
            c.execute("INSERT INTO receipts(id,budget_id,status,created,data) VALUES(?,?,'reading',?,?)",
                      (id_, bd["id"], int(time.time()), seal_json(bd["dek"], about, aad("receipts", bd, id_))))
            for n, raw in enumerate(images):
                c.execute("INSERT INTO receipt_images VALUES(?,?,?)", (id_, n, seal(bd["dek"], raw, f"image:{bd['id']}:{id_}:{n}")))
        return {"id": id_}
    if (method, path) == ("GET", "/api/receipts"):
        return {"receipts": pending_receipts(c, bd)}
    if (method, path) == ("POST", "/api/receipts/manual"):
        with writing(c):
            id_ = new_id()
            c.execute("INSERT INTO receipts(id,budget_id,status,created,data) VALUES(?,?,'review',?,?)",
                      (id_, bd["id"], int(time.time()), seal_json(bd["dek"], {"items": [], "by": u["name"], "by_id": u["id"]}, aad("receipts", bd, id_))))
            save_receipt(c, bd, u, id_, b)
        return {"id": id_}
    if (method, path) == ("POST", "/api/receipts/suggest"):
        live = {x["id"] for x in list_rows(c, bd, "categories") if not x["archived"]}
        memory = [x for x in list_rows(c, bd, "memory") if x["category_id"] in live]
        got, sure = receipts.recall(memory, text(b.get("store"), 60), text(b.get("name"), 80))
        return {"category_id": got if sure else None, "guess": None if sure else got}
    m = re.fullmatch(r"/api/receipts/([0-9a-f]{16})(?:/(scan|image)(?:/(\d))?)?", path)
    if not m:
        raise Bad("Not found.", 404)
    id_, what, n = m.groups()
    before = scans_now()
    r, x = receipt_row(c, bd, id_)
    if (method, what) == ("GET", None):
        count = c.execute("SELECT count(*) FROM receipt_images WHERE receipt_id=?", (id_,)).fetchone()[0]
        return {**receipt_out(r, x, before), "images": count, "progress": progress_out(id_, scan_times(c))}
    if (method, what) == ("GET", "image") and n:
        i = c.execute("SELECT data FROM receipt_images WHERE receipt_id=? AND n=?", (id_, int(n))).fetchone()
        if not i:
            raise Bad("Not found.", 404)
        raw = unseal(bd["dek"], i["data"], f"image:{bd['id']}:{id_}:{n}")
        return receipts.image_type(raw), raw
    if (method, what) == ("POST", "scan"):
        if not config:
            raise Bad("Receipt scanning isn't set up on this server.")
        with writing(c):
            r, x = receipt_row(c, bd, id_)
            if r["status"] == "saved":
                raise Bad("That receipt is already saved.")
            if not c.execute("SELECT 1 FROM receipt_images WHERE receipt_id=?", (id_,)).fetchone():
                raise Bad("The photo has been erased.")
            with scanning(bd, id_, config, today, about_of(x)):
                put_receipt(c, bd, id_, "reading", about_of(x))
        return {"ok": True}
    if (method, what) == ("PUT", None):
        with writing(c):
            save_receipt(c, bd, u, id_, b)
        return {"ok": True}
    if (method, what) == ("DELETE", None):
        with writing(c):
            r, x = receipt_row(c, bd, id_)  # again, now nobody else can be changing it
            with SCAN_LOCK:
                if id_ in SCANNING:
                    SCANNING[id_]["cancel"] = True
            now = int(time.time())
            c.execute("UPDATE receipts SET deleted=? WHERE id=?", (now, id_))
            for t in x.get("tx", ()):
                c.execute("UPDATE transactions SET deleted=? WHERE id=? AND budget_id=?", (now, t, bd["id"]))
        return {"ok": True}
    raise Bad("Not found.", 404)


PULLS, PULL_LOCK = {}, threading.Lock()  # (url, model) -> progress


def pull_job(key):
    def progress(status, n, of):
        with PULL_LOCK:
            p = PULLS[key]
            if p["cancel"]:
                raise receipts.Cancelled
            p.update(status=status, n=n, of=of)
    state, error = "done", ""
    try:
        receipts.pull(*key, progress)
    except receipts.Cancelled:
        state = "cancelled"
    except receipts.ScanError as e:
        state, error = "failed", str(e)
    except Exception as e:
        print("Model download failed:", repr(e), file=sys.stderr, flush=True)
        state, error = "failed", "Something went wrong."
    with PULL_LOCK:
        PULLS[key].update(state=state, error=error)


def route_scanning(c, method, path, b):
    """Administrator only: which AI reads receipts (an Ollama server, or an online service) and which models to use."""
    def service():
        """The online service asked about; an empty key keeps the one saved for it."""
        p, saved = b.get("provider"), scan_config(c) or {}
        key = b.get("key") or ""
        if not key and saved.get("provider") == p and (p != "other" or saved.get("url") == str(b.get("url") or "").strip().rstrip("/")):
            key = saved.get("key", "")
        return receipts.clean_service(p, b.get("url"), key)
    try:
        if (method, path) == ("GET", "/api/scanning"):
            v = {"provider": "ollama", "url": "", "model": "", "text_model": "", "check_model": "", **(scan_config(c) or {})}
            v["has_key"] = bool(v.pop("key", ""))  # the key itself never goes back to a browser
            return v
        if (method, path) == ("POST", "/api/scanning/models"):
            if b.get("provider", "ollama") != "ollama":
                svc = service()
                found = receipts.cloud_models(svc)
                return {"url": svc["base"], "models": found, "recommended": [], "suggested": receipts.suggest(svc["provider"], [m["name"] for m in found])}
            url = receipts.clean_url(b.get("url"))
            return {"url": url, "models": receipts.models(url), "recommended": receipts.RECOMMENDED}
        if (method, path) == ("GET", "/api/scanning/pulls"):
            with PULL_LOCK:
                return {"pulls": [{"url": u, "model": m, **p} for (u, m), p in PULLS.items() if p["state"] != "cancelled"]}
        if (method, path) in (("POST", "/api/scanning/pull"), ("POST", "/api/scanning/pull/cancel")):
            key = (receipts.clean_url(b.get("url")), receipts.clean_model(b.get("model")))
            with PULL_LOCK:
                p = PULLS.get(key)
                running = bool(p and p["state"] == "running")
                if path.endswith("cancel"):
                    if running:
                        p["cancel"] = True
                    elif p:
                        PULLS.pop(key)
                elif not running:
                    if sum(x["state"] == "running" for x in PULLS.values()) >= 3:
                        raise Bad("Wait for the current downloads to finish.")
                    PULLS[key] = {"state": "running", "status": "", "n": 0, "of": 0, "error": "", "cancel": False}
                    threading.Thread(target=pull_job, args=(key,), daemon=True).start()
            return {"ok": True}
        if (method, path) == ("PUT", "/api/scanning"):
            if not b.get("url") and b.get("provider", "ollama") == "ollama":  # turning scanning off
                with writing(c):
                    c.execute("DELETE FROM config WHERE key='scanning'")
                return {"ok": True}
            models = {"model": text(b.get("model"), 120, True), "text_model": text(b.get("text_model"), 120), "check_model": text(b.get("check_model"), 120)}
            if b.get("provider", "ollama") != "ollama":
                svc = service()
                v = {"provider": svc["provider"], "url": svc["base"], "key": svc["key"], **models}
            else:
                v = {"url": receipts.clean_url(b["url"]), **models}
            with writing(c):
                c.execute("INSERT OR REPLACE INTO config VALUES('scanning',?)", (json.dumps(v),))
            return {"ok": True}
    except receipts.ScanError as e:
        raise Bad(str(e))
    raise Bad("Not found.", 404)


def route(h, c, method, path, q, b):
    key = (method, path)
    if key == ("GET", "/api/health"):
        c.execute("SELECT 1 FROM users")
        return {"ok": True, "env": ENV, "version": version()}
    if key == ("POST", "/api/register"):
        return register(h, c, b)
    if key == ("POST", "/api/login"):
        return login(h, c, b)
    if key == ("POST", "/api/login/code"):
        return login_code(h, c, b)
    if key == ("POST", "/api/recover"):
        return recover(h, c, b)
    if key == ("POST", "/api/passkeys/signin/start"):
        return passkey_start(h)
    if key == ("POST", "/api/passkeys/signin"):
        try:
            return passkey_signin(h, c, b)
        except passkeys.Invalid:
            raise Bad("Invalid request.")

    u = session_user(h, c)
    locked = bool(u) and is_locked(u)
    if locked and key == ("GET", "/api/state"):  # only enough to show the lock screen
        return {"env": ENV, "version": f"{version()} (build {BUILD})" if (ROOT / "VERSION").exists() else f"v{VERSION} (build {BUILD})",
                "first_run": False, "https": h.https(), "https_required": https_required(c),
                "user": {"locked": True, "name": u["name"], "username": u["username"], "lock_after": u["lock_after"],
                         "passkeys": c.execute("SELECT count(*) FROM passkeys WHERE user_id=?", (u["id"],)).fetchone()[0]}}
    # While locked, only locking, unlocking and signing out. Not changing the lock setting, which would get around it.
    if locked and key not in (("POST", "/api/unlock"), ("POST", "/api/unlock/start"), ("POST", "/api/unlock/passkey"), ("POST", "/api/logout"), ("POST", "/api/lock")):
        raise Bad("Ledger is locked. Unlock it to carry on.", 423)
    if u and not locked:
        with LOCK_GUARD:
            SEEN[u["session"]] = time.time()
    if key == ("GET", "/api/state"):
        return {"env": ENV, "version": f"{version()} (build {BUILD})" if (ROOT / "VERSION").exists() else f"v{VERSION} (build {BUILD})",
                "first_run": not c.execute("SELECT 1 FROM users").fetchone(),
                "https_required": https_required(c), "https": h.https(), "https_port": HTTPS_PORT,
                "backup": backup_state() if u and u["is_admin"] else None,
                "updates": update_state() if u and u["is_admin"] else None,
                "shared": shared_budgets(c, u) if u else [],
                "scanning": bool(u and scan_config(c)),
                "require_2fa": require_2fa(c),
                "user": u and {**{k: u[k] for k in ("id", "username", "name", "is_admin", "encrypted", "totp_on", "settings", "lock_after")},
                               "passkeys": c.execute("SELECT count(*) FROM passkeys WHERE user_id=?", (u["id"],)).fetchone()[0],
                               "must_2fa": require_2fa(c) and not u["totp_on"]}}
    if not u:
        raise Bad("Please sign in.", 401)
    if require_2fa(c) and not u["totp_on"] and path not in ("/api/logout", "/api/2fa/start", "/api/2fa/confirm"):
        raise Bad("Set up two-factor sign-in first.", 428)
    if path == "/api/lock" or path.startswith("/api/unlock"):
        try:
            return route_lock(h, c, u, method, path, b)
        except passkeys.Invalid:
            raise Bad("Invalid request.")
    if path.startswith("/api/2fa/"):
        return route_2fa(h, c, u, method, path, b)
    if path == "/api/passkeys" or path.startswith("/api/passkeys/"):
        try:
            return route_passkeys(h, c, u, method, path, b)
        except passkeys.Invalid:
            raise Bad("Invalid request.")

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
            c.execute("UPDATE devices SET trusted=NULL WHERE user_id=?", (u["id"],))
        if u["settings"].get("signin_alerts", True):
            alert(u["id"], "Your Ledger password was changed", f"It was changed on {device_name(self_agent(h))}, and your other devices were signed out.")
        return {"ok": True}
    if key == ("PUT", "/api/alerts"):
        if type(b.get("on")) is not bool:
            raise Bad("Invalid request.")
        with writing(c):
            u = session_user(h, c)
            save_settings(c, {"id": u["id"], "dek": u["dek"], "shared": False, "settings": u["settings"]}, signin_alerts=b["on"])
        return {"ok": True}
    if key == ("PUT", "/api/profile"):
        with writing(c):
            c.execute("UPDATE users SET name=? WHERE id=?", (text(b.get("name"), 40, True), u["id"]))
        return {"ok": True}
    if key == ("PUT", "/api/encryption"):
        return set_encryption(h, c, u, b)
    if key == ("POST", "/api/recovery-code"):
        dek, code = recheck(h, c, u, secret(b, "current")), new_recovery()
        rsalt, rwrapped = wrap(norm_recovery(code), u["id"], "recovery", dek)
        with writing(c):
            c.execute("UPDATE users SET rsalt=?,rwrapped=? WHERE id=?", (rsalt, rwrapped, u["id"]))
        return {"recovery": code}
    if path.startswith(("/api/people", "/api/invites")):
        if not u["is_admin"]:
            raise Bad("Only the administrator can do that.", 403)
        if key == ("GET", "/api/people"):
            return {"people": [dict(r) for r in c.execute("SELECT id,username,COALESCE(NULLIF(name,''),username) AS name,is_admin,created,open_key IS NULL AS encrypted,totp_on FROM users ORDER BY rowid")],
                    "invites": [dict(r) for r in c.execute("SELECT id,expires FROM invites WHERE expires>?", (int(time.time()),))]}
        m = re.fullmatch(r"/api/people/([0-9a-f]{16})/2fa", path)
        if m and method == "DELETE":
            recheck(h, c, u, secret(b, "current"))
            with writing(c):
                if not c.execute("UPDATE users SET totp=NULL,totp_on=0 WHERE id=? AND totp_on=1", (m[1],)).rowcount:
                    raise Bad("Two-factor sign-in isn't on for that account.")
                c.execute("UPDATE devices SET trusted=NULL WHERE user_id=?", (m[1],))
            alert(m[1], "Two-factor sign-in turned off", "The administrator turned off two-factor sign-in for your account.")
            return {"ok": True}
        m = re.fullmatch(r"/api/people/([0-9a-f]{16})/reset", path)
        if m and method == "POST":
            recheck(h, c, u, secret(b, "current"))
            return {"password": reset_password(c, m[1])}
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
                if m[1] == "people":
                    for x in c.execute("SELECT budget_id FROM members WHERE user_id=?", (m[2],)).fetchall():
                        leave(c, x[0], m[2])
                    c.execute("DELETE FROM budgets WHERE id=? AND shared=0", (m[2],))
                table = "users" if m[1] == "people" else "invites"
                if not c.execute(f"DELETE FROM {table} WHERE id=?", (m[2],)).rowcount:
                    raise Bad("Not found.", 404)
                return {"ok": True}
        raise Bad("Not found.", 404)
    if path.startswith("/api/shared"):
        with writing(c):
            return route_shared(c, u, method, path, b)
    if path == "/api/updates":
        if not u["is_admin"]:
            raise Bad("Only the administrator can do that.", 403)
        if method == "POST":
            request_update(b.get("action"), b.get("channel"))
        state = update_state()
        if not state:
            raise Bad("Updates on this server are managed another way.", 404)
        return state
    if path == "/api/backup":
        if not u["is_admin"]:
            raise Bad("Only the administrator can do that.", 403)
        if method == "POST":
            if not BACKUP_DAYS:
                raise Bad("Backups are turned off on this server.")
            try:
                snapshot()
            except (OSError, sqlite3.Error) as e:
                raise Bad(f"Backup failed: {e}", 500)
            global backup_error
            backup_error = None
        return backup_state()
    if key == ("PUT", "/api/https"):
        if not u["is_admin"]:
            raise Bad("Only the administrator can do that.", 403)
        if type(b.get("required")) is not bool:
            raise Bad("Invalid request.")
        if b["required"] and not h.https():  # proves https works before relying on it
            raise Bad("Open Ledger over https:// to turn that on.")
        recheck(h, c, u, secret(b, "current"))
        with writing(c):
            set_https(c, b["required"])
        return {"ok": True}

    if path.startswith("/api/push"):
        return route_push(c, u, method, path, b)
    if path.startswith("/api/scanning"):
        if not u["is_admin"]:
            raise Bad("Only the administrator can do that.", 403)
        return route_scanning(c, method, path, b)

    bd, today = open_budget(c, u, q.get("b")), local_today(q)
    end_temporary(c, bd, today)
    if path.startswith("/api/receipts"):
        return route_receipts(h, c, u, bd, method, path, b, today)
    if key == ("GET", "/api/memory"):
        return {"items": sorted(list_rows(c, bd, "memory"), key=lambda x: -x["at"])}
    m = re.fullmatch(r"/api/memory/([0-9a-f]{16})", path)
    if m and method == "DELETE":
        with writing(c):
            c.execute("DELETE FROM memory WHERE id=? AND budget_id=?", (m[1], bd["id"]))
        return {"ok": True}
    if key in (("GET", "/api/month"), ("GET", "/api/search"), ("GET", "/api/trends"), ("GET", "/api/statistics")):
        run_recurring(c, bd, today)
    if key == ("GET", "/api/search"):
        return search(c, bd, q)
    if key == ("GET", "/api/statistics"):
        return statistics(c, bd, q, today)
    if key == ("GET", "/api/trends"):
        return trends(c, bd, q, today)
    if key == ("GET", "/api/month"):
        m = q.get("m", "")
        if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", m):
            raise Bad("Invalid month.")
        txs = list_rows(c, bd, "transactions", "AND month=?", (m,))
        return {"settings": settings_out(bd["settings"], m, today), "categories": [cat_out(x, m, today) for x in list_rows(c, bd, "categories")],
                "receipts": pending_receipts(c, bd), "accounts": list_rows(c, bd, "accounts"),
                "recurring": [{**x, "next": next_date(x)} for x in list_rows(c, bd, "recurring")],
                "transactions": sorted(txs[::-1], key=lambda t: t["date"], reverse=True)}
    if key == ("PUT", "/api/settings"):
        if "from_income" in b:  # the budget is each month's income, rather than a fixed amount (which is kept)
            if type(b["from_income"]) is not bool:
                raise Bad("Invalid request.")
            with writing(c):
                save_settings(c, open_budget(c, session_user(h, c), q.get("b")), from_income=b["from_income"])
            return {"ok": True}
        with writing(c):
            bd = open_budget(c, session_user(h, c), q.get("b"))
            h = history(bd["settings"], "budgets", "budget_cents")
            save_settings(c, bd, budgets=change_amount(h, cents(b.get("budget_cents")), b.get("when", "now"), today))
        return {"ok": True}
    if key == ("POST", "/api/onboard"):
        cats = b.get("categories")
        if not isinstance(cats, list) or len(cats) > 60 or not all(isinstance(x, dict) for x in cats):
            raise Bad("Invalid categories.")
        with writing(c):
            bd = open_budget(c, session_user(h, c), q.get("b"))
            if bd["settings"]["onboarded"]:
                raise Bad("Setup is already complete.")
            for x in cats:
                put_cat(c, bd, parse_cat(x, None))
            save_settings(c, bd, budgets={ALWAYS: cents(b.get("budget_cents"))}, onboarded=True)
        return {"ok": True}
    if key == ("POST", "/api/transactions"):
        with writing(c):
            t, id_ = {**parse_tx(c, bd, b), "by": u["name"], "by_id": u["id"]}, new_id()
            c.execute("INSERT INTO transactions(id,budget_id,month,data) VALUES(?,?,?,?)",
                      (id_, bd["id"], t["date"][:7], seal_json(bd["dek"], t, aad("transactions", bd, id_))))
        return {"id": id_}
    if key == ("POST", "/api/categories"):
        with writing(c):
            return {"id": add_cat(c, bd, b, today)}

    if key == ("POST", "/api/accounts"):
        with writing(c):
            return {"id": save_account(c, bd, {**parse_account(b), "archived": False})}
    if key == ("POST", "/api/recurring"):
        with writing(c):
            rule = {**parse_rule(c, bd, b, today), "last": "", "by": u["name"], "by_id": u["id"]}
            return {"id": put_rule(c, bd, rule)}
    if key == ("GET", "/api/trash"):
        gone = [{**t, "table": table, "deleted": when[t["id"]]} for table in ("transactions", "recurring")
                for when in [dict(c.execute(f"SELECT id,deleted FROM {table} WHERE budget_id=? AND deleted IS NOT NULL", (bd["id"],)).fetchall())]
                for t in list_rows(c, bd, table, deleted=True)]
        gone = [t for t in gone if not t.get("receipt")]  # they come back with their receipt
        for x in c.execute("SELECT * FROM receipts WHERE budget_id=? AND deleted IS NOT NULL", (bd["id"],)).fetchall():
            v = open_json(bd["dek"], x["data"], aad("receipts", bd, x["id"]))
            gone.append({"id": x["id"], "table": "receipts", "deleted": x["deleted"], "merchant": v.get("merchant") or "Receipt",
                         "amount_cents": sum(i["amount_cents"] for i in v.get("items", ())) + v.get("extra_cents", 0)})
        return {"items": sorted(gone, key=lambda t: -t["deleted"])[:200], "days": TRASH_DAYS, "budgets": deleted_budgets(c, u),
                "categories": [x for x in list_rows(c, bd, "categories") if x["archived"]],
                "accounts": [x for x in list_rows(c, bd, "accounts") if x["archived"]]}
    if key == ("DELETE", "/api/trash"):
        with writing(c):
            for table in ("transactions", "recurring", "receipts"):
                c.execute(f"DELETE FROM {table} WHERE budget_id=? AND deleted IS NOT NULL", (bd["id"],))
        return {"ok": True}

    m = re.fullmatch(r"/api/restore/(transactions|categories|recurring|receipts|accounts)/([0-9a-f]{16})", path)
    if m and method == "POST":
        table, id_ = m.groups()
        with writing(c):
            old = get_row(c, bd, table, id_, deleted=True)
            if table == "transactions" and old.get("receipt"):
                raise Bad("Restore its receipt instead.")
            if table == "receipts":
                for t in old.get("tx", ()):
                    c.execute("UPDATE transactions SET deleted=NULL WHERE id=? AND budget_id=?", (t, bd["id"]))
            if table == "accounts":
                put_account(c, bd, {**old, "archived": False, "default": False}, id_)
            elif table != "categories":
                c.execute(f"UPDATE {table} SET deleted=NULL WHERE id=?", (id_,))
                if table == "recurring":  # don't backfill the time it was deleted
                    skip_missed(c, bd, old, id_, today)
            elif old["archived"]:
                for x in list_rows(c, bd, "categories"):
                    together = x["parent"] == id_ and x["archived"] and x.get("archived_at") == old.get("archived_at")
                    if x["id"] in (id_, old["parent"]) or together:
                        put_cat(c, bd, {**x, "archived": False}, x["id"])
        return {"ok": True}

    if (method, path) == ("PUT", "/api/categories/order"):
        with writing(c):
            order_categories(c, bd, b.get("ids"))
        return {"ok": True}
    m = re.fullmatch(r"/api/categories/([0-9a-f]{16})/(merge|usage)", path)
    if m and (method, m[2]) == ("GET", "usage"):
        return category_usage(c, bd, m[1])
    if m and (method, m[2]) == ("POST", "merge"):
        with writing(c):
            merge_category(c, bd, m[1], b.get("into") if isinstance(b.get("into"), str) else "", b.get("add_budget") is True)
        return {"ok": True}
    m = re.fullmatch(r"/api/(transactions|categories|recurring|accounts)/([0-9a-f]{16})", path)
    if m and method == "GET" and m[1] == "transactions":
        return {"id": m[2], **get_row(c, bd, "transactions", m[2])}
    if m and method in ("PUT", "DELETE"):
        table, id_ = m.groups()
        with writing(c):
            old = get_row(c, bd, table, id_)
            if table == "transactions" and old.get("receipt"):
                raise Bad("This is part of a receipt. Change the receipt instead.")
            if table == "accounts":  # archived, so past purchases keep their account
                x = {**old, "archived": True, "default": False} if method == "DELETE" else {**parse_account(b), "archived": old["archived"]}
                save_account(c, bd, x, id_)
            elif method == "DELETE" and table != "categories":
                c.execute(f"UPDATE {table} SET deleted=? WHERE id=?", (int(time.time()), id_))
            elif table == "transactions":
                t = {**old, **parse_tx(c, bd, b, old["category_id"], old.get("account_id"))}
                c.execute("UPDATE transactions SET month=?,data=? WHERE id=?",
                          (t["date"][:7], seal_json(bd["dek"], t, aad(table, bd, id_)), id_))
            elif table == "recurring":
                rule = {**old, **parse_rule(c, bd, b, today, old)}
                put_rule(c, bd, rule, id_)
                if old["paused"] and not rule["paused"]:
                    skip_missed(c, bd, rule, id_, today)
            elif method == "PUT":
                new, h = parse_cat(b, old["parent"]), history(old, "limits", "limit_cents")
                x = {**old, **new, "archived": old["archived"], "limits": change_amount(h, new["limits"][ALWAYS], b.get("when", "now"), today)}
                if "until" in b:
                    this = today.isoformat()[:7]
                    until = old.get("until") if b["until"] == old.get("until") else parse_until(b, this, old["parent"])
                    x = {k: v for k, v in x.items() if k != "until"} | ({"until": until} if until else {})
                    if old.get("ended") and (until is None or until >= this):  # brought back: so are the sub-categories it took with it
                        x = {k: v for k, v in x.items() if k not in ("archived_at", "archived_m", "ended")} | {"archived": False}
                        for k in list_rows(c, bd, "categories"):
                            if k["parent"] == id_ and k.get("ended"):
                                put_cat(c, bd, {**{f: v for f, v in k.items() if f not in ("archived_at", "archived_m", "ended")}, "archived": False}, k["id"])
                put_cat(c, bd, x, id_)
            else:  # archive, so past transactions keep their category
                now = time.time()
                for x in list_rows(c, bd, "categories"):
                    if id_ in (x["id"], x["parent"]) and not x["archived"]:
                        put_cat(c, bd, {**x, "archived": True, "archived_at": now, "archived_m": today.isoformat()[:7]}, x["id"])
        return {"ok": True}

    raise Bad("Not found.", 404)


def version():
    v = ROOT / "VERSION"
    return v.read_text().strip() if v.exists() else f"v{VERSION}-build.{BUILD}"


# ---------- http ----------
STATIC = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/theme.js": ("theme.js", "text/javascript"), "/qrcode.js": ("qrcode.js", "text/javascript"), "/sw.js": ("sw.js", "text/javascript"), "/app.css": ("app.css", "text/css"),
          "/icon.svg": ("icon.svg", "image/svg+xml"),
          "/icon-180.png": ("icon-180.png", "image/png"), "/icon-512.png": ("icon-512.png", "image/png"), "/manifest.json": ("manifest.json", "application/manifest+json")}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60
    set_token = new_device = None

    def log_message(self, *args):
        """No request log: addresses would record searches and who uses what, in the clear."""

    def via_proxy(self):
        """Whether the connection is from a proxy we trust to report the visitor: a proxy on this machine, or
        LEDGER_PROXY_IP when that proxy connects directly (with LEDGER_PROXY_SECRET, if set). Anyone else could
        make those headers up."""
        peer = self.client_address[0].removeprefix("::ffff:")
        if peer in ("127.0.0.1", "::1"):
            return True
        if not PROXY_IP or peer != PROXY_IP:
            return False
        return not PROXY_SECRET or hmac.compare_digest(self.headers.get("X-Ledger-Proxy", "").encode(), PROXY_SECRET.encode())

    def turned_away(self):
        """With LEDGER_PROXY_ONLY, a visit that didn't come through the proxy: point it to the web address."""
        if not PROXY_ONLY or self.via_proxy():
            return False
        domain = next((h for h in re.split(r"[ ,]+", os.environ.get("LEDGER_DOMAIN", "")) if h), "")
        where = f'<a href="https://{domain}/">https://{domain}</a>' if domain else "its web address"
        page = (f'<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Ledger</title>'
                f'<body style="font:17px/1.5 system-ui,sans-serif;max-width:32em;margin:15vh auto;padding:0 20px">'
                f'<h1 style="font-size:1.4em">Open Ledger at its web address</h1><p>This server only answers through its secure address: {where}.</p>').encode()
        self.close_connection = True  # the body, if any, isn't read
        self.send(403, page, "text/html")
        return True

    def ip(self):
        if not self.via_proxy():
            return self.client_address[0].removeprefix("::ffff:")
        hops = [x.strip() for x in self.headers.get("X-Forwarded-For", self.client_address[0]).split(",")]
        return hops[-2] if len(hops) > 1 and hops[-1] == PROXY_IP else hops[-1]

    def https(self):  # the proxy sets this; from anyone else it doesn't count
        return self.via_proxy() and self.headers.get("X-Forwarded-Proto") == "https"

    def cookie(self):  # separate names, so a plain-HTTP login can never stand in for a secure one
        return ("__Host-" if self.https() else "") + f"ledger-{ENV}"

    def require_https(self, c, path):
        """True if this plain-HTTP request was turned away."""
        if self.https() or path == "/api/health" or not https_required(c):
            return False
        if self.command != "GET":
            raise Bad("HTTPS is required. Reload the page.", 403)
        host = re.sub(r":\d+$", "", self.headers.get("Host", ""))
        self.send_response(307)
        self.sent = (307, 0)
        self.send_header("Location", f"https://{host}{'' if HTTPS_PORT == '443' else ':' + HTTPS_PORT}/")
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        return True

    def device_cookie(self):
        return ("__Host-" if self.https() else "") + f"ledger-{ENV}-device"

    def device_id(self):
        try:
            m = SimpleCookie(self.headers.get("Cookie", "")).get(self.device_cookie())
        except CookieError:
            return None
        return m.value if m and re.fullmatch(r"[\w-]{20,64}", m.value) else None

    def token(self):
        try:
            m = SimpleCookie(self.headers.get("Cookie", "")).get(self.cookie())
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
        self.sent = (code, len(body))
        self.send_response(code)
        for k, v in {"Content-Type": ctype + "; charset=utf-8", "Content-Length": str(len(body)),
                     "Cache-Control": cache, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                     "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                                                "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"}.items():
            self.send_header(k, v)
        if self.set_token is not None and code == 200:
            age = SESSION_DAYS * 86400 if self.set_token else 0
            self.send_header("Set-Cookie", f"{self.cookie()}={self.set_token}; Path=/; Max-Age={age}; {'Secure; ' if self.https() else ''}HttpOnly; SameSite=Strict")
        if self.new_device and code == 200:  # identifies the browser, not the person; a year, so new ones stand out
            self.send_header("Set-Cookie", f"{self.device_cookie()}={self.new_device}; Path=/; Max-Age=31536000; {'Secure; ' if self.https() else ''}HttpOnly; SameSite=Strict")
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def handle_any(self):
        self.set_token, self.new_device, read, self.sent = None, None, False, None
        path, _, qs = self.path.partition("?")
        start, me = time.monotonic(), threading.get_ident()
        peer = self.client_address[0].removeprefix("::ffff:")
        with ACTIVE_LOCK:
            ACTIVE[me] = {"start": start, "method": self.command, "path": path[:200], "ip": peer, "reported": False}
        try:
            if not self.turned_away():
                self.handle_request(path, qs, read)
        finally:
            with ACTIVE_LOCK:
                slow = ACTIVE.pop(me, {}).get("reported")
            took = time.monotonic() - start
            code, size = self.sent or ("-", 0)
            if LOG == "requests" and path != "/api/health" or slow or took > SLOW or code == 500 or (code != 200 and path == "/api/health"):
                log(f"{self.command} {path[:200]} {code} {took * 1000:.0f}ms {size / 1024:.1f}KB {self.ip() if self.headers else peer}{' SLOW' if slow or took > SLOW else ''}")

    def handle_request(self, path, qs, read):
        try:
            body, n = {}, self.headers.get("Content-Length") or "0"
            # An unread body would be taken for the next request, perhaps another person's, on this shared connection.
            if self.headers.get("Transfer-Encoding") or not re.fullmatch(r"[0-9]{1,9}", n) or (self.command == "GET" and int(n)):
                raise Bad("Request refused.", 400)
            if self.command != "GET":
                # A custom header forces a CORS preflight, which is never granted: blocks CSRF.
                limit = 30000
                if (self.command, path) == ("POST", "/api/receipts"):  # large uploads only from someone signed in
                    with closing(connect()) as c:
                        limit = MAX_UPLOAD if session_user(self, c) else 0
                if self.headers.get("X-Ledger") != "1" or int(n) > limit:
                    raise Bad("Request refused.", 403)
                raw = self.rfile.read(int(n))
                try:
                    body = json.loads(raw or b"{}")
                except ValueError:
                    raise Bad("Invalid request.")
                if not isinstance(body, dict):
                    raise Bad("Invalid request.")
            read = True
            if not self.host_ok():
                raise Bad("Unknown host name. Add it to LEDGER_HOSTS.", 403)
            with closing(connect()) as c:
                if self.require_https(c, path):
                    return
            if self.command == "GET" and path in STATIC:
                f, ctype = STATIC[path]
                return self.send(200, (ROOT / "static" / f).read_bytes(), ctype, "no-cache")
            if self.command == "GET" and path == "/source.tar.gz":
                return self.send(200, source_archive(), "application/gzip")
            q = dict(parse_qsl(qs))
            with closing(connect()) as c:
                out = route(self, c, self.command, path, q, body)
            if isinstance(out, tuple):
                return self.send(200, out[1], out[0])
            code = 200
        except Bad as e:
            out, code = {"error": str(e)}, e.code
            self.close_connection = not read
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True
            return
        except Exception as e:
            print(f"Request failed: {self.command} {path[:200]}\n{traceback.format_exc()}", file=sys.stderr, flush=True)
            out, code = {"error": "Something went wrong on the server."}, 500
            self.close_connection = True
        self.send(code, json.dumps(out).encode())

    do_GET = do_POST = do_PUT = do_DELETE = handle_any


if __name__ == "__main__":
    if sys.argv[1:2] == ["reset-password"]:
        with closing(connect()) as c:
            row = c.execute("SELECT id FROM users WHERE username=?", (sys.argv[2].lower(),)).fetchone()
            try:
                print("Temporary password:", reset_password(c, row["id"] if row else ""))
            except Bad as e:
                sys.exit(str(e))
        sys.exit()
    if sys.argv[1:2] == ["setup-code"]:
        init_db()
        with closing(connect()) as c:
            code = setup_code(c)
        print(f"Setup code for the first account: {code}" if code else "There are accounts already; new people join by invitation.")
        sys.exit()
    if sys.argv[1:2] == ["restore"]:
        if len(sys.argv) < 3:
            for f in backups():
                print(f, f"{f.stat().st_size // 1024} KB")
        else:
            restore(sys.argv[2])
        sys.exit()
    check_proxy_settings()
    init_db()
    threading.Thread(target=trash_loop, daemon=True).start()
    if BACKUP_DAYS:
        threading.Thread(target=backup_loop, daemon=True).start()
    threading.Thread(target=watchdog, daemon=True, name="watchdog").start()
    print(f"Ledger [{ENV}] {version()} on {BIND}:{PORT}, db {DB}, log {LOG}"
          + (f", proxy {PROXY_IP or 'on this machine'}{' only' if PROXY_ONLY else ''}{' with secret' if PROXY_SECRET else ''}" if PROXY_IP or PROXY_ONLY else ""), flush=True)
    with closing(connect()) as c:
        if code := setup_code(c):
            print(f"No accounts yet. Setup code for the first account: {code}", flush=True)
    ThreadingHTTPServer((BIND, PORT), Handler).serve_forever()
