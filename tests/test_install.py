# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 The Ledger authors
"""install.sh and the `ledger` command, end to end, in a temporary folder.

A local git repository stands in for GitHub, with releases tagged in it, including one that doesn't start.
Packages, users and real services are skipped; a small stand-in for systemctl starts and stops the app.
"""
import importlib.machinery
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_cli():
    loader = importlib.machinery.SourceFileLoader("ledger_cli", str(ROOT / "ops" / "ledger"))
    spec = importlib.util.spec_from_loader("ledger_cli", loader)
    m = importlib.util.module_from_spec(spec)
    loader.exec_module(m)
    return m


class Versions(unittest.TestCase):
    def test_order_and_channels(self):
        m = load_cli()
        tags = ["v0.4.0", "v0.4.0-beta.2", "v0.4.0-beta.10", "v0.3.4-build.22", "v0.1", "v0.10.0-beta.1", "v0.4.1", "junk", "v1.0.0-rc.1"]
        self.assertEqual(m.releases(tags, "main"), ["v0.4.0", "v0.4.1"])
        self.assertEqual(m.releases(tags, "beta"), ["v0.4.0-beta.2", "v0.4.0-beta.10", "v0.4.0", "v0.4.1", "v0.10.0-beta.1"])


FAKE_SYSTEMCTL = """#!/bin/bash
# Stands in for systemctl in tests: starts and stops Ledger from its settings file.
set -e
pidf={data}/fake.pid
case $1 in
  stop) [ -f $pidf ] && kill $(cat $pidf) 2>/dev/null || true; for _ in $(seq 50); do kill -0 $(cat $pidf 2>/dev/null) 2>/dev/null || break; sleep .1; done; rm -f $pidf ;;
  start) set -a; . {conf}; set +a; PYTHONDONTWRITEBYTECODE=1 nohup python3 {app}/server.py >>{data}/app.log 2>&1 & echo $! > $pidf ;;
esac
"""


class Install(unittest.TestCase):
    def setUp(self):
        if not shutil.which("git"):
            self.skipTest("needs git")
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(self.stop)
        # A stand-in for GitHub, with three releases of this code and one that doesn't start.
        self.origin, work = f"{self.tmp}/origin.git", f"{self.tmp}/work"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", self.origin], check=True)
        shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns(".git", "*.db*", "VERSION", "__pycache__"))
        g = lambda *a: subprocess.run(["git", "-C", work, *a], check=True, capture_output=True)
        g("init", "-q", "-b", "main")
        g("-c", "user.name=t", "-c", "user.email=t@t", "add", "-A")
        g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "one")
        for t in ("v0.4.0-beta.1", "v0.4.0"):
            g("tag", t)
        server = Path(work, "server.py")
        good = server.read_text()
        server.write_text("raise SystemExit('broken on purpose')\n")
        g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "broken")
        g("tag", "v0.4.1")
        server.write_text(good)
        g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "fixed")
        g("tag", "v0.4.2")
        g("tag", "v0.4.3-beta.1")  # only on the beta channel
        g("remote", "add", "origin", self.origin)
        g("push", "-q", "origin", "main", "--tags")
        self.prefix = f"{self.tmp}/root"
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]

    def stop(self):
        pid = Path(f"{self.prefix}/var/lib/ledger/fake.pid")
        if pid.exists():
            subprocess.run(["kill", pid.read_text().strip()], capture_output=True)

    def install(self, *args):
        r = subprocess.run(["bash", str(ROOT / "install.sh"), "--repo", self.origin, *args], capture_output=True, text=True,
                           env={**os.environ, "LEDGER_PREFIX": self.prefix, "LEDGER_INSTALL_TEST": "1", "LEDGER_INSTALL_USER": os.environ.get("USER", "root")})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def ledger(self, *args):
        r = subprocess.run([sys.executable, "-I", f"{self.prefix}/usr/local/bin/ledger", *args], capture_output=True, text=True, timeout=120,
                           env={**os.environ, "LEDGER_CONF": f"{self.prefix}/etc/ledger/ledger.env"}, stdin=subprocess.DEVNULL)
        return r.returncode, r.stdout + r.stderr

    def health(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/health", timeout=5) as r:
            return json.load(r)["version"]

    def test_install_update_and_roll_back(self):
        out = self.install("--domain", "budget.example.com", "--proxy-ip", "192.168.1.10")
        self.assertIn("Installed v0.4.2.", out)  # newest on main
        p = Path(self.prefix)
        conf = (p / "etc/ledger/ledger.env").read_text()
        self.assertEqual((p / "etc/ledger/ledger.env").stat().st_mode & 0o777, 0o600)  # it can hold the proxy's secret
        for line in ("LEDGER_DOMAIN=budget.example.com,", "LEDGER_PROXY_IP=192.168.1.10", "LEDGER_CHANNEL=main", "LEDGER_AUTO_UPDATE=0", "LEDGER_BIND=0.0.0.0", "LEDGER_PORT=8080"):
            self.assertIn(line, conf)
        self.assertIn(socket.gethostname(), conf)  # this machine's own name works too
        self.assertFalse((p / "etc/caddy").exists())  # a proxy is up to the person installing
        self.assertNotIn("AmbientCapabilities", (p / "etc/systemd/system/ledger.service").read_text())
        for unit in ("ledger.service", "ledger-update.path", "ledger-update.service", "ledger-check.timer", "ledger-check.service"):
            self.assertTrue((p / "etc/systemd/system" / unit).exists(), unit)
        self.assertIn("ExecStart=/usr/bin/python3 /opt/ledger/app/server.py", (p / "etc/systemd/system/ledger.service").read_text())

        # start from an older release, to have something to update to
        data = p / "var/lib/ledger"
        fake = p / "fake-systemctl"
        fake.write_text(FAKE_SYSTEMCTL.format(data=data, conf=p / "etc/ledger/ledger.env", app=p / "opt/ledger/app"))
        fake.chmod(0o755)
        with open(p / "etc/ledger/ledger.env", "a") as f:
            f.write(f"LEDGER_PORT={self.port}\nLEDGER_SYSTEMCTL={fake}\nLEDGER_HOSTS=localhost\n")
        self.assertEqual(self.ledger("update", "--yes", "v0.4.0")[0], 0)
        self.assertEqual(self.health(), "v0.4.0")

        # some data, through the app
        sys.path.insert(0, str(ROOT / "tests"))
        from test_ledger import Client
        admin = Client(self.port)
        code, out = self.ledger("setup-code")
        self.assertEqual(code, 0)
        setup = out.strip().rpartition(" ")[2]
        self.assertEqual(admin("POST", "register", {"username": "owner", "name": "Owner", "password": "owner-password-1", "setup": "nope"})[0], 403)
        self.assertEqual(admin("POST", "register", {"username": "owner", "name": "Owner", "password": "owner-password-1", "setup": setup})[0], 200)
        self.assertEqual(admin("PUT", "settings", {"budget_cents": 12345})[0], 200)

        # the daily check, and what the administrator sees
        code, out = self.ledger("check")
        self.assertIn("v0.4.2 is available", out)
        st = admin("GET", "state")[1]["updates"]
        self.assertEqual((st["current"], st["latest"], st["available"], st["channel"]), ("v0.4.0", "v0.4.2", True, "main"))
        self.assertIsNone(Client(self.port)("GET", "state")[1]["updates"])  # only for the administrator

        # a release that doesn't start: back to where we were, data and all
        code, out = self.ledger("update", "--yes", "v0.4.1")
        self.assertNotEqual(code, 0)
        self.assertIn("Back on v0.4.0", out)
        self.assertEqual(self.health(), "v0.4.0")
        self.assertEqual(admin.login("owner", "owner-password-1")[0], 200)
        self.assertEqual(admin("GET", "month?m=" + time.strftime("%Y-%m"))[1]["settings"]["budget_cents"], 12345)
        st = admin("GET", "updates")[1]
        self.assertEqual(st["status"], "failed")
        self.assertIn("went back to v0.4.0", st["message"])

        # the administrator asks for an update from the app; the service the request file starts does it
        command = p / "usr/local/bin/ledger"
        command.write_text(command.read_text() + "# an older copy\n")
        self.assertEqual(admin("POST", "updates", {"action": "reboot"})[0], 400)
        self.assertEqual(admin("POST", "updates", {"action": "update"})[0], 200)
        self.assertTrue((data / "update-request").exists())
        self.assertTrue(admin("GET", "updates")[1]["requested"])
        code, out = self.ledger("requested")
        self.assertEqual(code, 0, out)
        self.assertFalse((data / "update-request").exists())
        self.assertEqual(self.health(), "v0.4.2")
        self.assertEqual(command.read_bytes(), (p / "opt/ledger/app/ops/ledger").read_bytes())  # the command is updated too
        self.assertEqual(command.stat().st_mode & 0o777, 0o755)
        self.assertEqual(admin.login("owner", "owner-password-1")[0], 200)
        st = admin("GET", "updates")[1]
        self.assertEqual((st["current"], st["available"], st["status"]), ("v0.4.2", False, "idle"))
        self.assertTrue(list((data / "backups").glob("ledger-*-before-upgrade.db")))
        code, out = self.ledger("status")
        self.assertIn("Ledger v0.4.2, main channel", out)

        # the administrator switches to beta in the app; nothing is installed until they update
        self.assertEqual(admin("POST", "updates", {"action": "channel", "channel": "nightly"})[0], 400)
        self.assertEqual(admin("POST", "updates", {"action": "channel", "channel": "beta"})[0], 200)
        self.assertEqual((data / "update-request").read_text().strip(), "channel beta")
        self.assertEqual(self.ledger("requested"), (0, ""))
        conf = (p / "etc/ledger/ledger.env").read_text()
        self.assertEqual(conf.count("LEDGER_CHANNEL="), 1)
        self.assertEqual((p / "etc/ledger/ledger.env").stat().st_mode & 0o777, 0o600)  # still private
        self.assertIn("LEDGER_CHANNEL=beta", conf)
        self.assertIn("LEDGER_DOMAIN=budget.example.com", conf)  # the rest is kept
        st = admin("GET", "updates")[1]
        self.assertEqual((st["channel"], st["current"], st["latest"], st["available"]), ("beta", "v0.4.2", "v0.4.3-beta.1", True))
        self.assertEqual(self.ledger("update", "--yes")[0], 0)
        self.assertEqual(self.health(), "v0.4.3-beta.1")

        # and back to main on the server: the beta stays until main has something newer
        code, out = self.ledger("channel", "main")
        self.assertEqual(code, 0, out)
        self.assertIn("Now following the main channel.", out)
        self.assertEqual(self.ledger("channel"), (0, "Following the main channel.\n"))
        self.assertEqual(self.ledger("channel", "stable")[0], 1)
        self.assertEqual(admin.login("owner", "owner-password-1")[0], 200)
        st = admin("GET", "updates")[1]
        self.assertEqual((st["channel"], st["current"], st["latest"], st["available"]), ("main", "v0.4.3-beta.1", "v0.4.2", False))
        self.assertEqual(self.health(), "v0.4.3-beta.1")

        # re-running the installer keeps settings and data
        out = self.install()
        self.assertIn("Keeping the existing settings", out)
        self.assertIn(f"LEDGER_PORT={self.port}", (p / "etc/ledger/ledger.env").read_text())

    def test_beta_channel_port_and_bind(self):
        out = self.install("--channel", "beta", "--version", "v0.4.0-beta.1", "--port", "80", "--bind", "127.0.0.1")
        self.assertIn("Installed v0.4.0-beta.1.", out)
        conf = Path(self.prefix, "etc/ledger/ledger.env").read_text()
        for line in ("LEDGER_BIND=127.0.0.1", "LEDGER_PORT=80", "LEDGER_CHANNEL=beta"):
            self.assertIn(line, conf)
        # a port below 1024 without running as root
        self.assertIn("AmbientCapabilities=CAP_NET_BIND_SERVICE", Path(self.prefix, "etc/systemd/system/ledger.service").read_text())

    def test_proxy_only(self):
        self.install("--proxy-ip", "192.168.1.10", "--proxy-only")
        conf = Path(self.prefix, "etc/ledger/ledger.env").read_text()
        for line in ("LEDGER_PROXY_IP=192.168.1.10", "LEDGER_PROXY_ONLY=1", "LEDGER_PROXY_SECRET="):
            self.assertIn(line, conf)

    def test_bad_options(self):
        for args in (["--channel", "nightly"], ["--domain", "bad domain"], ["--version", "latest"], ["--whatever"], ["--port", "70000"], ["--port", "http"], ["--bind", "any where"], ["--no-caddy"], ["--proxy-only"]):
            r = subprocess.run(["bash", str(ROOT / "install.sh"), *args], capture_output=True, text=True,
                               env={**os.environ, "LEDGER_PREFIX": self.prefix, "LEDGER_INSTALL_TEST": "1"})
            self.assertNotEqual(r.returncode, 0, args)
        self.assertFalse(Path(self.prefix).exists())  # refused before changing anything


class RootSafety(unittest.TestCase):
    """As root, `ledger` works in the data folder only as the app's user, so a link planted there can't reach root's files."""

    def setUp(self):
        if os.geteuid() != 0:
            self.skipTest("needs root")
        import pwd
        self.nobody = pwd.getpwnam("nobody")
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.data = Path(self.tmp, "data")
        self.data.mkdir()
        os.chown(self.data, self.nobody.pw_uid, self.nobody.pw_gid)
        self.m = load_cli()
        self.m.C.update({"LEDGER_APP": self.tmp, "LEDGER_DB": str(self.data / "ledger.db"), "LEDGER_USER": "nobody", "LEDGER_CHANNEL": "main",
                         "LEDGER_AUTO_UPDATE": "0", "LEDGER_SYSTEMCTL": "none"})

    def test_runs_as_the_app_user(self):
        self.assertEqual(self.m.as_user(os.geteuid), self.nobody.pw_uid)
        with self.assertRaises(RuntimeError):
            self.m.as_user(lambda: 1 / 0)

    def test_a_planted_link_reaches_nothing(self):
        victim = Path(self.tmp, "root-only")
        victim.write_text("root's file\\n")
        os.chmod(victim, 0o600)
        (self.data / "update.json.tmp").symlink_to(victim)
        (self.data / "update.json").symlink_to(victim)
        os.lchown(self.data / "update.json.tmp", self.nobody.pw_uid, self.nobody.pw_gid)
        try:
            self.m.save_state(status="idle")
        except RuntimeError:
            pass  # nobody can't read the target: fine either way
        self.assertEqual(victim.read_text(), "root's file\\n")
        self.assertEqual(victim.stat().st_uid, 0)
