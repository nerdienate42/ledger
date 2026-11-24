#!/usr/bin/env python3
"""Ledger: an open-source personal budgeting app. Python standard library only."""
import datetime as dt
import ipaddress
import json
import os
import re
import sqlite3
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENV = os.environ.get("LEDGER_ENV", "dev")
PORT = int(os.environ.get("LEDGER_PORT", "8081"))
DB = os.environ.get("LEDGER_DB", str(ROOT / "dev.db"))
# Hostnames accepted besides IP literals (guards against DNS rebinding).
HOSTS = set(os.environ.get("LEDGER_HOSTS", "localhost,ledger,ledger.local,ledger.lan").split(","))
MAX_CENTS = 10**11

# Append new migrations; never edit one that has been deployed.
MIGRATIONS = [
    """
    CREATE TABLE categories(
      id INTEGER PRIMARY KEY, name TEXT NOT NULL, icon TEXT NOT NULL DEFAULT '',
      limit_cents INTEGER NOT NULL DEFAULT 0, archived INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE transactions(
      id INTEGER PRIMARY KEY, date TEXT NOT NULL,
      kind TEXT NOT NULL CHECK(kind IN ('expense','income')),
      amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
      category_id INTEGER REFERENCES categories(id), note TEXT NOT NULL DEFAULT '');
    CREATE INDEX tx_date ON transactions(date);
    """,
]
STARTER = [("Housing", "🏠", 145000), ("Groceries", "🛒", 60000), ("Dining out", "🍜", 20000),
           ("Transport", "🚗", 25000), ("Utilities", "💡", 22000), ("Fun", "🎬", 15000)]


def connect():
    c = sqlite3.connect(DB, timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    return c


def init_db():
    with closing(connect()) as c:
        c.execute("PRAGMA journal_mode=WAL")
        v = c.execute("PRAGMA user_version").fetchone()[0]
        for i, sql in enumerate(MIGRATIONS[v:], v + 1):
            c.executescript(f"BEGIN;{sql};PRAGMA user_version={i};COMMIT;")
        if v == 0:  # brand-new database
            with c:
                for name, icon, limit in STARTER:
                    c.execute("INSERT INTO categories(name,icon,limit_cents) VALUES(?,?,?)",
                              (name, icon, limit if ENV == "dev" else 0))
                if ENV == "dev":
                    seed(c)


def seed(c):
    """Sample data. Development only."""
    today = dt.date.today()
    prev = today.replace(day=1) - dt.timedelta(days=1)
    rows = [(1, "income", 240000, None, "Paycheck"), (1, "expense", 145000, 1, "Rent"),
            (3, "expense", 8642, 2, "Weekly shop"), (4, "expense", 3180, 3, "Ramen night"),
            (6, "expense", 4825, 4, "Gas"), (8, "expense", 9420, 5, "Electric bill"),
            (10, "expense", 11236, 2, "Weekly shop"), (12, "expense", 2850, 6, "Movie tickets"),
            (14, "expense", 6410, 3, "Birthday dinner"), (15, "income", 240000, None, "Paycheck"),
            (16, "expense", 6500, 5, "Internet"), (17, "expense", 9875, 2, "Weekly shop"),
            (19, "expense", 5140, 4, "Gas"), (21, "expense", 8260, 3, "Takeout"),
            (22, "expense", 4200, 6, "Concert"), (23, "expense", 1450, 3, "Coffee")]
    for base, last in ((prev, 31), (today, today.day)):
        for d, kind, amt, cat, note in rows:
            if d <= last:
                c.execute("INSERT INTO transactions(date,kind,amount_cents,category_id,note) VALUES(?,?,?,?,?)",
                          (base.replace(day=d).isoformat(), kind, amt, cat, note))


class Bad(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.code = code


def cents(v, minimum):
    if type(v) is not int or not minimum <= v <= MAX_CENTS:
        raise Bad("Enter a valid amount.")
    return v


def text(v, limit, required=False):
    v = v.strip() if isinstance(v, str) else ""
    if len(v) > limit or (required and not v):
        raise Bad("Enter a name." if not v else "That text is too long.")
    return v


def parse_tx(c, b, current_cat=None):
    if b.get("kind") not in ("expense", "income"):
        raise Bad("Choose expense or income.")
    try:
        date = dt.date.fromisoformat(b["date"]).isoformat()
    except (KeyError, TypeError, ValueError):
        raise Bad("Choose a valid date.")
    cat = None
    if b["kind"] == "expense":
        cat = b.get("category_id")
        row = c.execute("SELECT archived FROM categories WHERE id=?", (cat,)).fetchone() if type(cat) is int else None
        if not row or (row["archived"] and cat != current_cat):
            raise Bad("Choose a category.")
    return date, b["kind"], cents(b.get("amount_cents"), 1), cat, text(b.get("note"), 120)


def parse_cat(b):
    return text(b.get("name"), 40, True), text(b.get("icon"), 16), cents(b.get("limit_cents"), 0)


def route(c, method, path, q, b):
    if (method, path) == ("GET", "/api/health"):
        c.execute("SELECT 1 FROM categories")
        v = ROOT / "VERSION"
        return {"ok": True, "env": ENV, "version": v.read_text().strip() if v.exists() else "dev"}
    if (method, path) == ("GET", "/api/month"):
        m = q.get("m", "")
        if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", m):
            raise Bad("Invalid month.")
        return {"env": ENV,
                "categories": [dict(r) for r in c.execute("SELECT * FROM categories ORDER BY id")],
                "transactions": [dict(r) for r in c.execute(
                    "SELECT * FROM transactions WHERE substr(date,1,7)=? ORDER BY date DESC,id DESC", (m,))]}
    if (method, path) == ("POST", "/api/transactions"):
        cur = c.execute("INSERT INTO transactions(date,kind,amount_cents,category_id,note) VALUES(?,?,?,?,?)", parse_tx(c, b))
        return {"id": cur.lastrowid}
    if (method, path) == ("POST", "/api/categories"):
        return {"id": c.execute("INSERT INTO categories(name,icon,limit_cents) VALUES(?,?,?)", parse_cat(b)).lastrowid}
    m = re.fullmatch(r"/api/(transactions|categories)/(\d{1,15})", path)
    if m and method in ("PUT", "DELETE"):
        table, id_ = m[1], int(m[2])
        old = c.execute(f"SELECT * FROM {table} WHERE id=?", (id_,)).fetchone()
        if not old:
            raise Bad("Not found.", 404)
        if table == "transactions" and method == "PUT":
            c.execute("UPDATE transactions SET date=?,kind=?,amount_cents=?,category_id=?,note=? WHERE id=?",
                      (*parse_tx(c, b, old["category_id"]), id_))
        elif table == "transactions":
            c.execute("DELETE FROM transactions WHERE id=?", (id_,))
        elif method == "PUT":
            c.execute("UPDATE categories SET name=?,icon=?,limit_cents=? WHERE id=?", (*parse_cat(b), id_))
        else:  # keep the row so past transactions still have a category
            c.execute("UPDATE categories SET archived=1 WHERE id=?", (id_,))
        return {"ok": True}
    raise Bad("Not found.", 404)


STATIC = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/app.css": ("app.css", "text/css"), "/icon.svg": ("icon.svg", "image/svg+xml"),
          "/manifest.json": ("manifest.json", "application/manifest+json")}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 30

    def host_ok(self):
        host = re.sub(r":\d+$", "", self.headers.get("Host", "")).strip("[]").lower()
        try:
            ipaddress.ip_address(host)
            return True
        except ValueError:
            return host in HOSTS

    def send(self, code, body, ctype="application/json"):
        self.send_response(code)
        for k, v in {"Content-Type": ctype + "; charset=utf-8", "Content-Length": str(len(body)),
                     "Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff",
                     "Referrer-Policy": "no-referrer",
                     "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                                "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"}.items():
            self.send_header(k, v)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def handle_any(self):
        path, _, qs = self.path.partition("?")
        try:
            body = {}
            if self.command != "GET":
                # Custom header forces a CORS preflight, which is never granted: blocks CSRF.
                n = self.headers.get("Content-Length") or "0"
                if self.headers.get("X-Ledger") != "1" or not n.isdigit() or int(n) > 10000:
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
                return self.send(200, (ROOT / "static" / f).read_bytes(), ctype)
            q = dict(p.split("=", 1) for p in qs.split("&") if "=" in p)
            with closing(connect()) as c, c:
                out = route(c, self.command, path, q, body)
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
    print(f"Ledger [{ENV}] on port {PORT}, db {DB}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
