# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Database monitor: Redis (against a real redis-server when one is installed, including an
ACL user, a user denied INFO, and TLS), Oracle and SQL Server (real drivers against a closed
port; the success path with stand-in drivers that record how they were called)."""
import shutil
import socket
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

AGENT = Path(__file__).resolve().parents[1]
if str(AGENT) not in sys.path:
    sys.path.insert(0, str(AGENT))

from axara.agent.monitors import db_monitor  # noqa: E402


def _mon(subtype, config, thresholds=None):
    """A database monitor for one engine."""
    return db_monitor.DatabaseMonitor({"monitor_config_id": "m1", "name": f"{subtype}_db", "type": "database",
                                       "subtype": subtype, "config": config,
                                       "threshold_config": thresholds or {}})


def _free_port():
    """A TCP port nothing listens on."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait(port, secs=10):
    """Wait until something listens on a local port."""
    end = time.time() + secs
    while time.time() < end:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.1)
    raise RuntimeError(f"nothing listening on {port}")


# ------------------------------------------------------------------ Redis (real server)

needs_redis = pytest.mark.skipif(not shutil.which("redis-server"), reason="redis-server not installed")


@pytest.fixture
def redis_server(tmp_path):
    """redis-server with a password, an ACL user without INFO, and a TLS port."""
    pytest.importorskip("redis")
    port, tls_port = _free_port(), _free_port()
    crt, key = tmp_path / "r.crt", tmp_path / "r.key"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", crt,
                    "-days", "1", "-subj", "/CN=localhost"], check=True, capture_output=True)
    conf = tmp_path / "redis.conf"
    conf.write_text("\n".join([
        f"port {port}", 'save ""', "appendonly no", f"dir {tmp_path}",
        "user default on >s3cret ~* &* +@all", "user limited on >lim ~* &* +@all -info",
        f"tls-port {tls_port}", f"tls-cert-file {crt}", f"tls-key-file {key}", "tls-auth-clients no"]) + "\n")
    p = subprocess.Popen(["redis-server", str(conf)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        _wait(port)
        _wait(tls_port)
        yield {"port": port, "tls_port": tls_port, "crt": str(crt)}
    finally:
        p.terminate()
        p.wait(10)


@needs_redis
def test_redis_live_stats_and_failures(redis_server):
    """PING with the password passes and reports version, clients, memory and role; a wrong
    password fails; a user without INFO still passes, saying stats were not permitted."""
    r = _mon("redis", {"host": "127.0.0.1", "port": redis_server["port"], "password": "s3cret", "db_index": 2}).check()
    assert r["status"] == "pass" and r["details"]["role"] == "master" and r["details"]["version"]
    bad = _mon("redis", {"host": "127.0.0.1", "port": redis_server["port"], "password": "nope"}).check()
    assert bad["status"] == "fail" and "Redis connection failed" in bad["details"]["error"]
    lim = _mon("redis", {"host": "127.0.0.1", "port": redis_server["port"], "user": "limited", "password": "lim"}).check()
    assert lim["status"] == "pass" and "not permitted" in lim["details"]["stats"]


@needs_redis
def test_redis_tls(redis_server):
    """TLS: the self-signed certificate passes when trusted or given as the CA file, and
    fails verification against the default bundle."""
    base = {"host": "localhost", "port": redis_server["tls_port"], "password": "s3cret", "tls": True}
    assert _mon("redis", {**base, "tls_trust_server_certificate": True}).check()["status"] == "pass"
    assert _mon("redis", {**base, "tls_ca_file": redis_server["crt"]}).check()["status"] == "pass"
    assert _mon("redis", base).check()["status"] == "fail"


def test_redis_connection_time_threshold(monkeypatch):
    """A slow connection over the warning threshold is a warning with its reason."""
    fake = types.ModuleType("redis")
    fake.exceptions = types.SimpleNamespace(RedisError=Exception, ResponseError=KeyError)

    class Client:
        """Stand-in redis.Redis."""
        def __init__(self, **kw):
            """Record the connection arguments."""
            fake.kw = kw

        def ping(self):
            """Slow PING."""
            time.sleep(0.03)

        def info(self):
            """Server info."""
            return {"redis_version": "7.2", "connected_clients": 3, "used_memory": 1048576, "role": "master"}

        def close(self):
            """Close."""
    fake.Redis = Client
    monkeypatch.setitem(sys.modules, "redis", fake)
    r = _mon("redis", {"port": 6380, "db_index": "3"}, {"connection_time_ms": {"warning": 10, "critical": 5000}}).check()
    assert r["status"] == "warning" and "warning threshold of 10ms" in r["failure_reason"]
    assert fake.kw["port"] == 6380 and fake.kw["db"] == 3 and fake.kw["username"] is None


# ------------------------------------------------------------------ Oracle and SQL Server

def test_oracle_and_mssql_real_drivers_fail_cleanly_on_a_closed_port():
    """With the real drivers, nothing listening is a 'fail' with the reason, not an error."""
    pytest.importorskip("oracledb")
    pytest.importorskip("pytds")
    port = _free_port()
    ora = _mon("oracle", {"host": "127.0.0.1", "port": port, "user": "u", "password": "p",
                          "database": "ORCLPDB1", "timeout_seconds": 3}).check()
    sql = _mon("mssql", {"host": "127.0.0.1", "port": port, "user": "u", "password": "p",
                         "timeout_seconds": 3}).check()
    assert ora["status"] == "fail" and "Oracle connection failed" in ora["details"]["error"]
    assert sql["status"] == "fail" and "SQL Server connection failed" in sql["details"]["error"]


def test_missing_settings_fail_with_a_reason():
    """No credentials, or no Oracle service name, fail before connecting."""
    assert "user or password" in _mon("oracle", {"database": "X"}).check()["details"]["error"]
    assert "service name" in _mon("oracle", {"user": "u", "password": "p"}).check()["details"]["error"]
    assert "user or password" in _mon("mssql", {}).check()["details"]["error"]


class _Cursor:
    """Stand-in DB-API cursor answering the monitor's queries in turn."""

    def __init__(self, answers, deny=None):
        """Args: answers: rows to return; deny: exception raised on the stats query."""
        self.answers, self.deny, self.sql = list(answers), deny, []

    def execute(self, sql):
        """Record the query; raise for the stats query when denied."""
        self.sql.append(sql)
        if self.deny and "session" in sql.lower():
            raise self.deny

    def fetchone(self):
        """Next answer."""
        return self.answers.pop(0)

    def close(self):
        """Close."""


def test_oracle_success_with_stats_and_without(monkeypatch):
    """Service name and TCPS options reach the driver; v$session denied is not a failure."""
    fake = types.ModuleType("oracledb")
    fake.Error = fake.DatabaseError = type("DatabaseError", (Exception,), {})
    cur = {}

    def connect(**kw):
        """Stand-in oracledb.connect."""
        fake.kw = kw
        return types.SimpleNamespace(version="23.4.0.24.5", cursor=lambda: cur["c"], close=lambda: None)
    fake.connect = connect
    monkeypatch.setitem(sys.modules, "oracledb", fake)
    cur["c"] = _Cursor([(1,), (12,)])
    r = _mon("oracle", {"host": "db1", "user": "mon", "password": "pw", "database": "ORCLPDB1",
                        "tls": True, "tls_trust_server_certificate": True}).check()
    assert r["status"] == "pass" and r["details"]["user_sessions"] == 12 and r["details"]["version"] == "23.4.0.24.5"
    assert fake.kw["service_name"] == "ORCLPDB1" and fake.kw["port"] == 1521 and fake.kw["protocol"] == "tcps"
    assert fake.kw["ssl_server_dn_match"] is False
    cur["c"] = _Cursor([(1,)], deny=fake.DatabaseError("ORA-00942"))
    r = _mon("oracle", {"user": "mon", "password": "pw", "database": "ORCLPDB1"}).check()
    assert r["status"] == "pass" and "not permitted" in r["details"]["stats"] and "protocol" not in fake.kw


def test_mssql_instance_tls_and_permissions(monkeypatch):
    """A named instance is passed as host\\instance without a port; TLS verifies by default;
    without VIEW SERVER STATE no session count is claimed."""
    fake = types.ModuleType("pytds")
    fake.Error = type("Error", (Exception,), {})
    calls = []

    def connect(**kw):
        """Stand-in pytds.connect."""
        calls.append(kw)
        return types.SimpleNamespace(cursor=lambda: fake.cur, close=lambda: None)
    fake.connect = connect
    monkeypatch.setitem(sys.modules, "pytds", fake)
    fake.cur = _Cursor([(1,), ("16.0.4135.4", 1), (7,)])
    r = _mon("mssql", {"host": "sql1", "instance": "SQLEXPRESS", "user": "mon", "password": "pw",
                       "port": 1433, "tls": True, "tls_ca_file": "/etc/ca.pem"}).check()
    assert r["status"] == "pass" and r["details"] == {"connection_time_ms": r["details"]["connection_time_ms"],
                                                       "version": "16.0.4135.4", "user_sessions": 7}
    assert calls[-1]["dsn"] == "sql1\\SQLEXPRESS" and "port" not in calls[-1]
    assert calls[-1]["cafile"] == "/etc/ca.pem" and calls[-1]["validate_host"] is True
    fake.cur = _Cursor([(1,), ("16.0.4135.4", 0)])
    r = _mon("mssql", {"host": "sql1", "user": "mon", "password": "pw"}).check()
    assert "user_sessions" not in r["details"] and "VIEW SERVER STATE" in r["details"]["stats"]
    assert calls[-1]["dsn"] == "sql1" and calls[-1]["port"] == 1433 and "cafile" not in calls[-1]


def test_mssql_trust_swaps_the_tls_context_only_for_that_connection(monkeypatch):
    """Trusting the server certificate replaces python-tds's context factory during the
    connection attempt only, then restores it."""
    pytest.importorskip("OpenSSL")
    import pytds.tls as real_tls
    original = real_tls.create_context
    seen = {}
    fake = types.ModuleType("pytds")
    fake.Error = type("Error", (Exception,), {})

    def connect(**kw):
        """Stand-in pytds.connect: build the context the way python-tds would."""
        seen["ctx"] = real_tls.create_context(kw["cafile"])
        return types.SimpleNamespace(cursor=lambda: _Cursor([(1,), ("16.0", 0)]), close=lambda: None)
    fake.connect = connect
    monkeypatch.setitem(sys.modules, "pytds", fake)
    r = _mon("mssql", {"user": "mon", "password": "pw", "tls": True, "tls_trust_server_certificate": True}).check()
    assert r["status"] == "pass" and seen["ctx"] is not None
    assert real_tls.create_context is original


def test_unknown_engine_still_reported():
    """An engine the monitor doesn't know is an error naming it."""
    assert "Unknown database subtype: db2" in _mon("db2", {}).check()["details"]["error"]

