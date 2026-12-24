# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The agent's daily log file and the log retention the server sends in monitors.yaml."""
import datetime as dt
import logging
import os
import sys
from pathlib import Path

AGENT = Path(__file__).resolve().parents[1]
if str(AGENT) not in sys.path:
    sys.path.insert(0, str(AGENT))

from axara.agent.core import agent_settings as ags  # noqa: E402


def _files(d):
    """Names in a folder."""
    return sorted(p.name for p in Path(d).iterdir())


def test_apply_sets_retention_and_prunes(tmp_path, monkeypatch):
    """A valid log_retention_days is applied and old files go; invalid values change nothing."""
    monkeypatch.setitem(ags._state, "log_dir", tmp_path)
    monkeypatch.setitem(ags._state, "log_days", 14)
    today = dt.date.today()
    for d in range(0, 6):
        (tmp_path / f"agent-{(today - dt.timedelta(days=d)).isoformat()}.log").write_text("x")
    old = tmp_path / "agent.log.2"                     # left by the size-based rotation
    old.write_text("x")
    month_ago = dt.datetime.now().timestamp() - 30 * 86400  # not 1970: FAT/exFAT start in 1980
    os.utime(old, (month_ago, month_ago))
    for bad in (None, {}, {"log_retention_days": "x"}, {"log_retention_days": True}):
        ags.apply(bad)
    assert ags.log_days() == 14 and len(_files(tmp_path)) == 7
    ags.apply({"log_retention_days": 2})
    assert ags.log_days() == 2
    assert _files(tmp_path) == sorted(f"agent-{(today - dt.timedelta(days=d)).isoformat()}.log" for d in (0, 1))
    ags.apply({"log_retention_days": 9999})
    assert ags.log_days() == 365


def test_handler_writes_daily_file_and_prunes_on_new_day(tmp_path, monkeypatch):
    """Records go to agent-<day>.log; opening a new day's file deletes files past retention."""
    monkeypatch.setitem(ags._state, "log_days", 1)
    (tmp_path / "agent-2000-01-01.log").write_text("x")
    h = ags.log_handler(tmp_path)
    h.setFormatter(logging.Formatter("%(message)s"))
    rec = logging.LogRecord("a", logging.INFO, "f", 1, "started", None, None)
    h.emit(rec)
    h.close()
    day = dt.date.fromtimestamp(rec.created).isoformat()
    assert _files(tmp_path) == [f"agent-{day}.log"]
    assert (tmp_path / f"agent-{day}.log").read_text() == "started\n"
