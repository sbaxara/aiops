# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Incident description and repeat comments show a CPU or memory result's top processes as a
readable line (they were a raw list of dicts before 28 Dec 2026)."""
import os
import sys
from pathlib import Path
from types import SimpleNamespace

SERVER = Path(__file__).resolve().parents[2]
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))
os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/axara-incident-text-import.db")
os.environ.setdefault("SECRET_KEY", "test-secret")

from axara.community.processing import state_machine as sm  # noqa: E402

TOP = [{"pid": 4211, "name": "java", "value_pct": 310.5}, {"pid": 981, "name": "mysqld", "value_pct": 42}]
LINE = "java (pid 4211) 310.5%, mysqld (pid 981) 42.0%"


def _metric():
    """A failing CPU result with top processes."""
    return {"status": "fail", "failure_reason": "Current 97.2% exceeded",
            "details": {"cpu_percent": 97.2, "top_processes": TOP}}


def _config():
    """A CPU monitor."""
    return SimpleNamespace(name="cpu_demo", application=SimpleNamespace(name="Demo"),
                           server=SimpleNamespace(hostname="axara"), threshold_config={})


def test_format_top_processes():
    """The line, an empty list, and values that are not the expected shape."""
    assert sm.format_top_processes(TOP) == LINE
    assert sm.format_top_processes([]) == "none"
    assert sm.format_top_processes([{"name": None, "value_pct": "x"}, "odd"]) == "unknown (pid ?) ?, odd"
    assert sm.format_top_processes("raw") == "raw"


def test_incident_description_shows_the_readable_line():
    """The description carries "Top processes: ..." and no raw dicts."""
    machine = object.__new__(sm.MonitorStateMachine)
    text = machine._generate_incident_description(_config(), _metric())
    assert f"Top processes: {LINE}" in text and "'pid'" not in text


def test_repeat_comment_shows_the_readable_line():
    """The comment added on a repeated failure uses the same line."""
    added = []
    machine = object.__new__(sm.MonitorStateMachine)
    machine.db = SimpleNamespace(add=added.append, commit=lambda: None, rollback=lambda: None)
    machine._add_failure_comment("i1", _config(), _metric())
    assert f"  Top processes: {LINE}" in added[0].content and "'pid'" not in added[0].content
