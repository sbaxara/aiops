# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Incident settings and data retention as designed (13 Dec 2026).

* Deduplication: while a monitor's incident is open (acknowledged included) further failures
  update that incident (failure count, last failure time) instead of opening another; a
  failure comment is added at most once per Deduplication Window. An incident resolved by a
  person while the monitor still fails is not reused.
* Auto-resolution off: a recovered monitor leaves its incident open, with a comment.
* Consecutive Failures: the default for new monitors.
* Retention: metrics and resolved/closed incidents older than their setting (at least 100
  days) are deleted nightly; open incidents and the audit log never; server log files older
  than Logs (days); agents get Logs (days) in monitors.yaml.

The Postgres tests need AXARA_TEST_PG_URL (an empty database they may fill and drop).
"""
import datetime as dt
import os
import sys
import types
from pathlib import Path

import pytest

SERVER = Path(__file__).resolve().parents[2]
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))
os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/axara-dedup-import.db")
os.environ.setdefault("SECRET_KEY", "test-secret")
sys.modules.setdefault("chromadb", types.ModuleType("chromadb"))

from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from axara.community.common import settings as cs  # noqa: E402
from axara.community.common import daily_log  # noqa: E402

PG_URL = os.getenv("AXARA_TEST_PG_URL")
needs_pg = pytest.mark.skipif(not PG_URL, reason="AXARA_TEST_PG_URL not set")


# ------------------------------------------------------------------ settings and log files

def test_settings_defaults_and_limits():
    """Defaults, ranges, and the 100-day floor for metrics and incidents."""
    assert cs.incident_settings({}) == {"deduplication_window_minutes": 60, "consecutive_failures": 3,
                                        "auto_resolve_enabled": True}
    got = cs.incident_settings({"incident": {"deduplication_window_minutes": "15", "consecutive_failures": 0,
                                             "auto_resolve_enabled": "false"}})
    assert got == {"deduplication_window_minutes": 15, "consecutive_failures": 1, "auto_resolve_enabled": False}
    assert cs.retention_settings({}) == {"metrics_days": 100, "incidents_days": 100, "logs_days": 14}
    got = cs.retention_settings({"retention": {"metrics_days": 30, "incidents_days": 400, "logs_days": 999}})
    assert got == {"metrics_days": 100, "incidents_days": 400, "logs_days": 365}
    assert cs.retention_settings({"retention": {"metrics_days": "x", "logs_days": True}})["logs_days"] == 14


def test_daily_log_files_and_prune(tmp_path):
    """Records go to the file of their day; prune keeps today and the days before it, and
    removes old files of the size-based rotation by age."""
    import logging
    h = daily_log.DailyFileHandler(tmp_path, "server")
    h.setFormatter(logging.Formatter("%(message)s"))
    rec = logging.LogRecord("x", logging.INFO, "f", 1, "hello", None, None)
    h.emit(rec)
    today = dt.date.fromtimestamp(rec.created)
    assert (tmp_path / f"server-{today.isoformat()}.log").read_text() == "hello\n"
    h.close()
    for d in range(1, 6):
        (tmp_path / f"server-{(today - dt.timedelta(days=d)).isoformat()}.log").write_text("x")
    old = tmp_path / "server.log.3"
    old.write_text("x")
    month_ago = dt.datetime.now().timestamp() - 30 * 86400  # not 1970: FAT/exFAT start in 1980
    os.utime(old, (month_ago, month_ago))
    (tmp_path / "server.log").write_text("recent")
    (tmp_path / "other-2000-01-01.log").write_text("x")
    deleted = daily_log.prune(tmp_path, "server", 3, today=today)
    left = sorted(p.name for p in tmp_path.iterdir())
    assert sorted(deleted) == sorted([f"server-{(today - dt.timedelta(days=d)).isoformat()}.log"
                                      for d in (3, 4, 5)] + ["server.log.3"])
    assert "server.log" in left and "other-2000-01-01.log" in left
    assert f"server-{(today - dt.timedelta(days=2)).isoformat()}.log" in left


# ------------------------------------------------------------------ Postgres

@pytest.fixture
def pg(monkeypatch):
    """Migrated test database (emptied before and after) and a session factory."""
    from axara.community.database import migrate
    from axara.community.plugins.registry import Registry
    e = create_engine(PG_URL)

    def wipe():
        """Drop everything."""
        with e.begin() as c:
            c.execute(text("DROP SCHEMA public CASCADE"))
            c.execute(text("CREATE SCHEMA public"))
    wipe()
    migrate.upgrade(PG_URL, Registry())
    yield sessionmaker(bind=e)
    e.dispose()
    wipe()


def _settings(monkeypatch, **sections):
    """Use these settings sections for the code under test."""
    monkeypatch.setattr(cs, "_config", lambda: sections)


def _monitor(S, failures=2):
    """An application, server and URL monitor needing `failures` failures."""
    from axara.community.database import models as m
    with S() as s:
        app = m.Application(name="pay", primary_assignee="ops")
        srv = m.Server(hostname="web01", status="active")
        s.add_all([app, srv])
        s.flush()
        mon = m.MonitorConfig(name="home", type="url", server_id=srv.id, application_id=app.id,
                              consecutive_failures=failures, severity="high")
        s.add(mon)
        s.commit()
        return mon.id


def _machine(S, monkeypatch):
    """A state machine with the background steps (LLM pipeline, ticket comments) recorded."""
    from axara.community.plugins import loader
    from axara.community.plugins.registry import Registry
    from axara.community.processing import state_machine as smod
    monkeypatch.setattr(loader, "_registry", Registry())     # no plugin licence gates
    calls = {"orch": [], "recheck": [], "resolution": []}
    monkeypatch.setattr(smod.MonitorStateMachine, "_trigger_orchestrator",
                        lambda self, i, mid: calls["orch"].append(i))
    monkeypatch.setattr(smod.MonitorStateMachine, "_trigger_recheck_comment",
                        lambda self, i: calls["recheck"].append(i))
    monkeypatch.setattr(smod.MonitorStateMachine, "_trigger_resolution",
                        lambda self, i: calls["resolution"].append(i))
    return smod, calls


def _send(S, smod, mon_id, status):
    """Process one metric result."""
    with S() as s:
        smod.MonitorStateMachine(s).process_metric_result(
            {"monitor_config_id": mon_id, "status": status, "type": "url",
             "details": {"failure_reason": "HTTP 500"} if status == "fail" else {}})


def _incidents(S):
    """All incidents, oldest first."""
    from axara.community.database import models as m
    with S() as s:
        return [(i.id, i.status, i.failure_count, i.last_failure_at)
                for i in s.query(m.Incident).order_by(m.Incident.created_at).all()]


def _comments(S, inc_id):
    """state_machine comments of an incident."""
    from axara.community.database import models as m
    with S() as s:
        return [c.content for c in s.query(m.IncidentComment).filter_by(incident_id=inc_id, created_by="state_machine")
                .order_by(m.IncidentComment.created_at).all()]


@needs_pg
def test_pg_dedup_updates_open_incident_and_limits_comments(pg, monkeypatch):
    """Failures while the incident is open update it; one comment per window; acknowledged
    still counts as open; an incident resolved by a person is not reused."""
    S = pg
    _settings(monkeypatch, incident={"deduplication_window_minutes": 60})
    smod, calls = _machine(S, monkeypatch)
    mon = _monitor(S, failures=2)
    _send(S, smod, mon, "fail")
    assert _incidents(S) == []                                   # 1 of 2
    _send(S, smod, mon, "fail")
    [(inc, status, count, last)] = _incidents(S)
    assert (status, count) == ("open", 1) and last is not None and calls["orch"] == [inc]
    for _ in range(3):
        _send(S, smod, mon, "fail")
    [(inc2, _s, count, _l)] = _incidents(S)
    assert inc2 == inc and count == 4
    assert len(_comments(S, inc)) == 1 and calls["recheck"] == [inc]   # once per 60 min
    with S() as s:                                               # window passed
        s.execute(text("UPDATE incident_comments SET created_at = created_at - interval '2 hours'"))
        s.execute(text("UPDATE incidents SET status = 'acknowledged'"))
        s.commit()
    _send(S, smod, mon, "fail")
    assert [(r[1], r[2]) for r in _incidents(S)] == [("acknowledged", 5)]
    assert len(_comments(S, inc)) == 2
    with S() as s:                                               # a person resolves it
        s.execute(text("UPDATE incidents SET status = 'resolved', resolved_at = now()"))
        s.commit()
    _send(S, smod, mon, "fail")
    rows = _incidents(S)
    assert len(rows) == 2 and rows[1][1:3] == ("open", 1) and rows[0][2] == 5


@needs_pg
def test_pg_auto_resolution_on_and_off(pg, monkeypatch):
    """On: recovery resolves. Off: the incident stays open with a comment, and the next
    failure joins it instead of opening a new incident."""
    S = pg
    smod, calls = _machine(S, monkeypatch)
    mon = _monitor(S, failures=1)
    _settings(monkeypatch, incident={"auto_resolve_enabled": False})
    _send(S, smod, mon, "fail")
    _send(S, smod, mon, "pass")
    [(inc, status, _c, _l)] = _incidents(S)
    assert status == "open" and calls["resolution"] == []
    assert any("Auto-resolution is turned off" in c for c in _comments(S, inc))
    _send(S, smod, mon, "fail")
    assert [(r[0], r[1], r[2]) for r in _incidents(S)] == [(inc, "open", 2)]
    _settings(monkeypatch, incident={"auto_resolve_enabled": True})
    _send(S, smod, mon, "pass")
    assert _incidents(S)[0][1] == "resolved" and calls["resolution"] == [inc]


@needs_pg
def test_pg_retention_deletes_only_old_data(pg, monkeypatch, tmp_path):
    """Old metrics and old resolved incidents go (with comments; monitor state detached; the
    plugin hook sees them); recent data, open incidents and the audit log stay."""
    from axara.community.database import models as m
    from axara.community.plugins.registry import Registry
    from axara.community.processing import retention
    S = pg
    monkeypatch.setenv("LOG_DIR", str(tmp_path))
    monkeypatch.setattr(retention, "BATCH", 2)
    monkeypatch.setattr(retention, "INCIDENT_BATCH", 1)
    _settings(monkeypatch, retention={"metrics_days": 30, "incidents_days": 120, "logs_days": 2})
    audit = []
    from axara.community.common import audit as audit_mod
    monkeypatch.setattr(audit_mod, "record", lambda action, **kw: audit.append((action, kw["details"])))
    now = dt.datetime(2026, 12, 13, 3, 0, tzinfo=dt.timezone.utc)
    mon = _monitor(S)
    with S() as s:
        srv = s.query(m.Server).first()
        for days in (5, 99, 101, 150, 300):
            s.add(m.Metric(server_id=srv.id, metric_type="cpu", timestamp=now - dt.timedelta(days=days)))
        old = m.Incident(title="old", status="resolved", resolved_at=now - dt.timedelta(days=130))
        closed = m.Incident(title="closed", status="closed", resolved_at=now - dt.timedelta(days=200))
        recent = m.Incident(title="recent", status="resolved", resolved_at=now - dt.timedelta(days=10))
        ancient_open = m.Incident(title="open", status="acknowledged", created_at=now - dt.timedelta(days=400))
        s.add_all([old, closed, recent, ancient_open])
        s.flush()
        s.add(m.IncidentComment(incident_id=old.id, content="c", created_by="x"))
        s.add(m.MonitorState(monitor_config_id=mon, incident_id=old.id, current_status="failed"))
        s.commit()
        old_id, closed_id = old.id, closed.id
    for d in range(0, 5):
        (tmp_path / f"server-{(now.date() - dt.timedelta(days=d)).isoformat()}.log").write_text("x")
    seen = []
    reg = Registry()
    reg.add_event_hook("incidents_pruning", lambda db, ids: seen.extend(ids))
    monkeypatch.setattr(retention, "prune_server_logs",
                        lambda days: len(daily_log.prune(tmp_path, "server", days, today=now.date())))
    with S() as s:
        out = retention.run_once(s, now=now, registry=reg)
    assert (out["metrics"], out["incidents"], out["log_files"]) == (3, 2, 3)   # 101, 150, 300 days
    assert out["metrics_days"] == 100                              # 30 is raised to the floor
    with S() as s:
        assert sorted(r[0] for r in s.execute(text("SELECT title FROM incidents"))) == ["open", "recent"]
        assert s.execute(text("SELECT count(*) FROM metrics")).scalar() == 2        # 5 and 99 days
        assert s.execute(text("SELECT count(*) FROM incident_comments")).scalar() == 0
        assert s.query(m.MonitorState).first().incident_id is None
    assert sorted(seen) == sorted([old_id, closed_id])
    assert audit and audit[0][0] == "retention.prune" and audit[0][1]["incidents"] == 2


@needs_pg
def test_pg_monitors_yaml_carries_log_retention_and_new_monitor_default(pg, monkeypatch, tmp_path):
    """monitors.yaml has agent_settings.log_retention_days; changing Logs (days) rewrites every
    agent's file; a new monitor without its own value takes Consecutive Failures."""
    import yaml
    from axara.community.api.routes import config as cfg
    from axara.community.database import models as m
    S = pg
    monkeypatch.setattr(cfg, "_AGENT_CONFIG_DIR", tmp_path)
    _monitor(S)
    with S() as s:
        sid = str(s.query(m.Server).first().id)
        _settings(monkeypatch, retention={"logs_days": 7})
        cfg._regenerate_monitors_yaml(sid, s)
        doc = yaml.safe_load((tmp_path / sid / "monitors.yaml").read_text())
        assert doc["agent_settings"] == {"log_retention_days": 7} and len(doc["monitors"]) == 1
        _settings(monkeypatch, retention={"logs_days": 3})
        assert cfg._regenerate_all_monitors_yaml(s) == 1
        assert yaml.safe_load((tmp_path / sid / "monitors.yaml").read_text())["agent_settings"] == {
            "log_retention_days": 3}
    _settings(monkeypatch, incident={"consecutive_failures": 5})
    with S() as s:
        app_id = str(s.query(m.Application).first().id)
        body = dict(application_id=app_id, server_id=sid, name="api", type="url")
        cfg.create_monitor_config(cfg.MonitorConfigCreate(**body), s, None)
        cfg.create_monitor_config(cfg.MonitorConfigCreate(**body, consecutive_failures=2) .model_copy(
            update={"name": "api2"}), s, None)
        got = {x.name: x.consecutive_failures for x in s.query(m.MonitorConfig).all()}
    assert got["api"] == 5 and got["api2"] == 2
