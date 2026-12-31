# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Server health on the Servers list and the dashboard health matrix (1 Jan 2027).

Both icons read Server.status (the lifecycle: active / decommissioned) and compared it with
healthy / failed, so every working server showed a yellow warning. The server now sends
`health` (healthy, degraded, critical, unknown) on /agents/, /agents/{id} and
/dashboard/servers-health, from one rule in repositories/server_health.py.

The Postgres tests need AXARA_TEST_PG_URL (an empty database they may fill and drop).
"""
import os
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

SERVER = Path(__file__).resolve().parents[2]
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))
os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/axara-health-import.db")
os.environ.setdefault("SECRET_KEY", "test-secret")
sys.modules.setdefault("chromadb", types.ModuleType("chromadb"))

from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

PG_URL = os.getenv("AXARA_TEST_PG_URL")
pytestmark = pytest.mark.skipif(not PG_URL, reason="AXARA_TEST_PG_URL not set")
NOW = datetime.now(timezone.utc)


@pytest.fixture
def pg():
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


def _seed(S):
    """One server per health, plus a removed one. Returns hostname → id."""
    from axara.community.database import models as m
    ids = {}
    with S() as db:
        for host in ("ok", "warn", "bad", "quiet", "stale", "gone", "resolved"):
            s = m.Server(hostname=host, status="decommissioned" if host == "gone" else "active")
            db.add(s)
            db.flush()
            ids[host] = s.id
            when = NOW - timedelta(hours=2) if host in ("quiet", "stale") else NOW - timedelta(minutes=1)
            if host != "quiet":
                db.add(m.Metric(server_id=s.id, metric_type="cpu", metric_name="cpu",
                                metric_value=5.0, status="pass", timestamp=when))
        db.add(m.Incident(server_id=ids["warn"], title="w", severity="high", status="open"))
        db.add(m.Incident(server_id=ids["bad"], title="b1", severity="high", status="in_progress"))
        db.add(m.Incident(server_id=ids["bad"], title="b2", severity="critical", status="open"))
        db.add(m.Incident(server_id=ids["resolved"], title="r", severity="critical", status="resolved"))
        db.commit()
    return ids


def test_rule(pg):
    """healthy / degraded / critical / unknown, resolved incidents ignored."""
    from axara.community.database.repositories.server_health import server_health
    ids = _seed(pg)
    with pg() as db:
        got = server_health(db, ids.values())
        assert server_health(db, []) == {}
    by_host = {h: got[i] for h, i in ids.items()}
    assert by_host == {"ok": "healthy", "warn": "degraded", "bad": "critical",
                       "quiet": "unknown", "stale": "unknown", "gone": "healthy",
                       "resolved": "healthy"}


def test_non_health_plugin_types_do_not_count(pg, monkeypatch):
    """A server whose only recent metric is a non-health plugin type is unknown."""
    from axara.community.database import models as m
    from axara.community.database.repositories import server_health as sh
    from axara.community.plugins import loader
    with pg() as db:
        s = m.Server(hostname="p", status="active")
        db.add(s)
        db.flush()
        db.add(m.Metric(server_id=s.id, metric_type="inventory", metric_name="x",
                        metric_value=1.0, status="pass", timestamp=NOW))
        db.commit()
        reg = types.SimpleNamespace(health_summary_excluded_types=lambda: {"inventory"})
        monkeypatch.setattr(loader, "get_registry", lambda: reg)
        assert sh.server_health(db, [s.id]) == {s.id: "unknown"}


@pytest.fixture
def client(pg, monkeypatch):
    """The agents and dashboard routers on a test app, signed in, using the test database."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from axara.community import database
    from axara.community.api.guards import require_user
    from axara.community.api.routes import agents, dashboard
    monkeypatch.setattr(database, "SessionLocal", pg)
    app = FastAPI()
    app.include_router(agents.router)
    app.include_router(dashboard.router)
    app.dependency_overrides[require_user] = lambda: types.SimpleNamespace(id="u", username="v", role="viewer")

    def db():
        """Test session."""
        s = pg()
        try:
            yield s
        finally:
            s.close()
    for mod in (agents, dashboard):
        if hasattr(mod, "get_db"):
            app.dependency_overrides[mod.get_db] = db
    return TestClient(app)


def test_agents_list_and_detail_send_health(client, pg):
    """/agents/ carries health next to the lifecycle status; a removed agent has none."""
    ids = _seed(pg)
    rows = {r["hostname"]: r for r in client.get("/api/v1/agents/?include_decommissioned=true").json()}
    assert rows["ok"]["status"] == "active" and rows["ok"]["health"] == "healthy"
    assert rows["warn"]["health"] == "degraded"
    assert rows["bad"]["health"] == "critical"
    assert rows["quiet"]["health"] == "unknown"
    assert rows["gone"]["status"] == "decommissioned" and rows["gone"]["health"] is None
    assert "gone" not in {r["hostname"] for r in client.get("/api/v1/agents/").json()}
    assert client.get(f"/api/v1/agents/{ids['bad']}").json()["health"] == "critical"
    assert client.get(f"/api/v1/agents/{ids['gone']}").json()["health"] is None


def test_dashboard_matrix_uses_same_rule(client, pg):
    """/dashboard/servers-health gives the same health as /agents/ for every server."""
    _seed(pg)
    resp = client.get("/api/v1/dashboard/servers-health")
    assert resp.status_code == 200, resp.text
    matrix = {r["hostname"]: r["health"] for r in resp.json()["servers"]}
    agents = {r["hostname"]: r["health"] for r in client.get("/api/v1/agents/").json()}
    assert matrix == agents
    assert matrix["warn"] == "degraded" and matrix["bad"] == "critical" and matrix["quiet"] == "unknown"
