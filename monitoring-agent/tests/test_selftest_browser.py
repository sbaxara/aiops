# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""selftest's browser check: Playwright's bundled Node.js must start, and a missing
libatomic or an old glibc is reported with what to install."""
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

AGENT = Path(__file__).resolve().parents[1]
if str(AGENT) not in sys.path:
    sys.path.insert(0, str(AGENT))
spec = importlib.util.spec_from_file_location("axara_agent_selftest", AGENT / "axara_agent.py")
aa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(aa)


def _fake_run(returncode, stderr=""):
    """A subprocess.run stand-in returning a fixed result.

    Args:
        returncode: Exit code to report.
        stderr: Error text to report.

    Returns:
        The stand-in function.
    """
    def run(cmd, **_kw):
        """Record nothing; return the fixed result."""
        assert cmd[-1] == "--version"
        return SimpleNamespace(returncode=returncode, stdout="v26.13.1\n" if returncode == 0 else "",
                               stderr=stderr)
    return run


def test_node_starts(monkeypatch):
    """A working Node.js gives no problem."""
    monkeypatch.setattr(aa.subprocess, "run", _fake_run(0))
    assert aa.browser_driver_problem() is None


def test_missing_libatomic(monkeypatch):
    """The loader error for libatomic names the package to install."""
    err = ("node: error while loading shared libraries: libatomic.so.1: "
           "cannot open shared object file: No such file or directory")
    monkeypatch.setattr(aa.subprocess, "run", _fake_run(127, err))
    msg = aa.browser_driver_problem()
    assert "libatomic.so.1" in msg and "apt install libatomic1" in msg and "dnf install libatomic" in msg


def test_old_glibc(monkeypatch):
    """A glibc version error names the supported distributions."""
    err = "node: /lib64/libc.so.6: version `GLIBC_2.28' not found (required by node)"
    monkeypatch.setattr(aa.subprocess, "run", _fake_run(1, err))
    assert "glibc 2.28" in aa.browser_driver_problem()


def test_real_driver_starts():
    """On this host the installed Playwright's Node.js really starts."""
    assert aa.browser_driver_problem() is None
