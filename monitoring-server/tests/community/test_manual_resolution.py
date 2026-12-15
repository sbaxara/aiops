# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Resolving an incident by hand (15 Dec 2026): administrators only, a required note that is
kept on the incident (resolution notes and a comment naming the administrator) and sent to
the ITSM ticket; PATCH cannot resolve; automatic recoveries keep their own ticket wording."""
import inspect
import os
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

SERVER = Path(__file__).resolve().parents[2]
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))
os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/axara-resolve-import.db")
os.environ.setdefault("SECRET_KEY", "test-secret")
sys.modules.setdefault("chromadb", types.ModuleType("chromadb"))

from fastapi import BackgroundTasks, HTTPException  # noqa: E402
from pydantic import ValidationError  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from axara.community.api.routes import incidents as routes  # noqa: E402
from axara.community.api.routes.auth import require_admin  # noqa: E402

PG_URL = os.getenv("AXARA_TEST_PG_URL")
needs_pg = pytest.mark.skipif(not PG_URL, reason="AXARA_TEST_PG_URL not set")


def test_rules_without_database():
    """Admin-only route; a note of 10-4000 characters is required; PATCH cannot resolve."""
    dep = inspect.signature(routes.resolve_incident).parameters["user"].default
    assert dep.dependency is require_admin
    for bad in ({}, {"resolution_notes": "too short"}, {"resolution_notes": "x" * 4001}):
        with pytest.raises(ValidationError):
            routes.ResolveRequest(**bad)
    with pytest.raises(HTTPException) as e:
        routes.update_incident("any", routes.IncidentUpdate(status="resolved"), db=None)
    assert e.value.status_code == 400
    with pytest.raises(HTTPException):
        require_admin(SimpleNamespace(role="operator"))


def test_jira_comment_is_the_note_or_the_recovery_wording(monkeypatch):
    """Jira gets the administrator's note as given; with no note, the automatic wording."""
    from axara.community.incident_management import jira_client
    c = jira_client.JiraClient.__new__(jira_client.JiraClient)
    c._enabled = True
    sent = []
    c.add_comment = lambda key, body: sent.append(body)
    c._get = lambda path: {"transitions": []}
    c.resolve_ticket("OPS-1", "Resolved by sanjib in Axara AIOps: restarted the pool")
    c.resolve_ticket("OPS-1", None)
    assert sent == ["Resolved by sanjib in Axara AIOps: restarted the pool",
                    "[AUTO-RESOLUTION] Resolving incident as the error has recovered."]


@pytest.fixture
def pg():
    """Migrated, emptied test database and a session factory."""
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


@needs_pg
def test_pg_resolve_by_hand_and_ticket(pg, monkeypatch):
    """The note is stored with a comment naming the admin; the ticket gets 'Resolved by …';
    a second resolve is refused; a failed ticket update is noted on the incident; an
    automatic resolution sends no note."""
    from axara.community.database import models as m
    from axara.community.incident_management import orchestrator as om
    S = pg
    with S() as s:
        inc = m.Incident(title="API down", status="acknowledged", ticket_provider="jira", ticket_ref="OPS-7")
        s.add(inc)
        s.commit()
        iid = inc.id
    admin = SimpleNamespace(username="sanjib", role="admin")
    note = "  Connection pool exhausted; raised max_connections and restarted.  "
    tasks = BackgroundTasks()
    with S() as s:
        out = routes.resolve_incident(iid, routes.ResolveRequest(resolution_notes=note), tasks, db=s, user=admin)
    assert out["status"] == "resolved" and out["resolution_notes"] == note.strip()
    assert [(c["comment_type"], c["created_by"], c["content"]) for c in out["comments"]] == [
        ("resolution", "sanjib", "Resolved by sanjib: " + note.strip())]
    assert tasks.tasks[0].args == (iid, note.strip(), "sanjib")
    with S() as s, pytest.raises(HTTPException) as e:
        routes.resolve_incident(iid, routes.ResolveRequest(resolution_notes=note), BackgroundTasks(),
                                db=s, user=admin)
    assert e.value.status_code == 409

    calls = []

    class Provider:
        """A ticket provider that records resolve calls."""

        def __init__(self, ok):
            """ok: what resolve returns."""
            self.ok = ok

        def resolve(self, ticket, text_):
            """Record the call."""
            calls.append((ticket, text_))
            return self.ok
    for attr in ("_send_resolution_notifications", "_store_in_rag"):
        monkeypatch.setattr(om.IncidentOrchestrator, attr, lambda self, *a, **k: None)
    with S() as s:
        orch = om.IncidentOrchestrator.__new__(om.IncidentOrchestrator)
        orch.db = s
        orch.incident_repo = om.IncidentRepository(s)
        monkeypatch.setattr(om.IncidentOrchestrator, "_ticketing", lambda self, i: (Provider(True), "OPS-7"))
        assert orch.process_resolution(iid, note.strip(), resolved_by="sanjib")
        assert orch.process_resolution(iid)                            # automatic: no note
        monkeypatch.setattr(om.IncidentOrchestrator, "_ticketing", lambda self, i: (Provider(False), "OPS-7"))
        orch.process_resolution(iid, note.strip(), resolved_by="sanjib")
    assert calls[0] == ("OPS-7", "Resolved by sanjib in Axara AIOps: " + note.strip())
    assert calls[1] == ("OPS-7", None)
    with S() as s:
        notes = [c.content for c in s.query(m.IncidentComment).filter_by(incident_id=iid, created_by="orchestrator")]
    assert len(notes) == 1 and "OPS-7 could not be updated" in notes[0]
