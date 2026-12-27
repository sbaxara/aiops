# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Port monitor: protocol tcp6 passes only when an IPv6 socket listens, tcp4 only for IPv4,
tcp for either (before 28 Dec 2026 every protocol looked at all sockets, so a tcp6 check
passed with only an IPv4 listener)."""
import contextlib
import socket
import sys
from pathlib import Path
from types import SimpleNamespace

import psutil
import pytest

AGENT = Path(__file__).resolve().parents[1]
if str(AGENT) not in sys.path:
    sys.path.insert(0, str(AGENT))

from axara.agent.monitors import port_monitor  # noqa: E402

PORT = 5432


def _sock(family, ip):
    """A listening socket as psutil reports it."""
    return SimpleNamespace(family=family, status=psutil.CONN_LISTEN, laddr=SimpleNamespace(ip=ip, port=PORT),
                           pid=42)


def _fake_connections(listeners):
    """psutil.net_connections honouring kind (tcp, tcp4, tcp6) over the given sockets."""
    families = {"tcp": (socket.AF_INET, socket.AF_INET6), "tcp4": (socket.AF_INET,),
                "tcp6": (socket.AF_INET6,), "inet": (socket.AF_INET, socket.AF_INET6)}

    def net_connections(kind="inet"):
        """Sockets of the requested kind."""
        return [s for s in listeners if s.family in families[kind]]
    return net_connections


def _check(monkeypatch, listeners, protocol):
    """Run the monitor against fake sockets; the loopback connection always succeeds."""
    monkeypatch.setattr(port_monitor.psutil, "net_connections", _fake_connections(listeners))
    tried = []
    monkeypatch.setattr(port_monitor.PortMonitor, "_test_connection",
                        lambda self, port, protocol="tcp", timeout=3.0: tried.append(protocol) or True)
    mon = port_monitor.PortMonitor({"monitor_config_id": "m1", "name": "pg_port", "type": "port",
                                    "config": {"port": PORT, "protocol": protocol}})
    return mon.check(), tried


@pytest.mark.parametrize("protocol,status", [("tcp6", "fail"), ("tcp4", "pass"), ("tcp", "pass")])
def test_ipv4_listener(monkeypatch, protocol, status):
    """Only 0.0.0.0:5432 listens: tcp6 fails."""
    result, _ = _check(monkeypatch, [_sock(socket.AF_INET, "0.0.0.0")], protocol)
    assert result["status"] == status


@pytest.mark.parametrize("protocol,status", [("tcp6", "pass"), ("tcp4", "fail"), ("tcp", "pass")])
def test_ipv6_listener(monkeypatch, protocol, status):
    """Only [::]:5432 listens: tcp4 fails."""
    result, tried = _check(monkeypatch, [_sock(socket.AF_INET6, "::")], protocol)
    assert result["status"] == status
    assert tried == ([protocol] if status == "pass" else [])


def test_unknown_protocol_is_an_error(monkeypatch):
    """A protocol other than tcp, tcp4 or tcp6 is reported, not checked."""
    result, _ = _check(monkeypatch, [_sock(socket.AF_INET, "0.0.0.0")], "udp")
    assert result["status"] == "error" and "udp" in result["details"]["error"]


def test_connection_test_uses_the_loopback_of_the_protocol(monkeypatch):
    """tcp6 connects to ::1, tcp4 to 127.0.0.1, tcp tries 127.0.0.1 then ::1."""
    calls = []

    def connect(addr, timeout=None):
        """Refuse IPv4, accept IPv6."""
        calls.append(addr[0])
        if addr[0] == "127.0.0.1":
            raise ConnectionRefusedError()
        return contextlib.nullcontext()
    monkeypatch.setattr(port_monitor.socket, "create_connection", connect)
    mon = port_monitor.PortMonitor({"monitor_config_id": "m1", "name": "p", "type": "port", "config": {"port": 1}})
    assert mon._test_connection(1, "tcp6") and calls == ["::1"]
    calls.clear()
    assert not mon._test_connection(1, "tcp4") and calls == ["127.0.0.1"]
    calls.clear()
    assert mon._test_connection(1, "tcp") and calls == ["127.0.0.1", "::1"]


def test_live_ipv4_socket():
    """A real IPv4-only listener: tcp4 and tcp pass, tcp6 fails."""
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    try:
        def run(protocol):
            """Check the live port."""
            return port_monitor.PortMonitor({"monitor_config_id": "m", "name": "p", "type": "port",
                                             "config": {"port": port, "protocol": protocol}}).check()
        try:
            first = run("tcp4")
        except psutil.AccessDenied:
            pytest.skip("socket list not readable")
        assert first["status"] == "pass" and run("tcp")["status"] == "pass"
        assert run("tcp6")["status"] == "fail"
    finally:
        srv.close()
