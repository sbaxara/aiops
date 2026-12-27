# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Database: the Community schema and migrations, the pre-3.2 refusal, and the incident API's
generic ticket and plugin fields.

SQLite tests always run. The Postgres tests run the real migrations and the raw-SQL upserts
and need AXARA_TEST_PG_URL (an empty database the test may fill and drop tables in), e.g.
postgresql://postgres@/axara_test?host=/tmp&port=55432 ; they are skipped otherwise.
"""
import datetime as dt
import os
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

SERVER = Path(__file__).resolve().parents[2]
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))
os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/axara-db-split-import.db")
os.environ.setdefault("SECRET_KEY", "test-secret")
sys.modules.setdefault("chromadb", types.ModuleType("chromadb"))

from sqlalchemy import create_engine, inspect, text  # noqa: E402
from sqlalchemy.dialects.postgresql import JSONB  # noqa: E402
from sqlalchemy.ext.compiler import compiles  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402


@compiles(JSONB, "sqlite")
def _jsonb_sqlite(_t, _c, **_k):
    """Render JSONB as JSON on SQLite."""
    return "JSON"


from axara.community.database import migrate  # noqa: E402
from axara.community.database import models as m  # noqa: E402
from axara.community.plugins.loader import build_registry  # noqa: E402
from axara.community.plugins.registry import Registry, TicketProvider  # noqa: E402
PG_URL = os.getenv("AXARA_TEST_PG_URL")
needs_pg = pytest.mark.skipif(not PG_URL, reason="AXARA_TEST_PG_URL not set")

@pytest.fixture
def sdb(tmp_path):
    """SQLite session with every model table (plugin tables too, when their models are imported)."""
    engine = create_engine(f"sqlite:///{tmp_path / 'db.sqlite'}")
    m.Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine)()
    yield s
    s.close()


def _incident(s, **kw):
    """Add and return an incident (with an application)."""
    app = s.query(m.Application).first() or m.Application(name="payments", itsm_provider="jira")
    s.add(app)
    s.flush()
    inc = m.Incident(title=kw.pop("title", "Disk"), status="open", application_id=app.id,
                     created_at=dt.datetime.now(dt.timezone.utc), **kw)
    s.add(inc)
    s.commit()
    return inc


# ------------------------------------------------------------------ schema

CORE_TABLES = {
    "agent_enrolment_tokens", "api_keys", "application_servers", "applications", "audit_log",
    "incident_comments", "incidents", "log_monitor_states", "maintenance_windows", "metrics",
    "monitor_configs", "monitor_states", "platform_config", "servers", "users",
}
CORE_COLUMNS = {
    "incidents": {"application_id", "assignee", "attachment", "created_at", "description", "id",
                  "failure_count", "incident_key", "last_failure_at", "llm_analysis",
                  "llm_analysis_data", "monitor_config_id",
                  "resolution_notes", "resolved_at", "server_id", "severity", "similar_incidents",
                  "status", "ticket_provider", "ticket_ref", "title", "updated_at"},
    "servers": {"agent_version", "api_key_hash", "created_at", "decommissioned_at", "decommissioned_by",
                "hostname", "id", "ip_address", "last_heartbeat", "os_type", "os_version", "status"},
    "applications": {"created_at", "description", "environment", "id", "itsm_provider", "name",
                     "primary_assignee", "primary_support_team", "tags", "type", "updated_at"},
}


def test_core_models_are_the_community_schema():
    """The core models hold exactly the Community tables and columns (plugin data lives in
    plugin tables)."""
    core = {t for t in m.Base.metadata.tables if t in CORE_TABLES}
    assert core == CORE_TABLES
    for t, cols in CORE_COLUMNS.items():
        assert set(m.Base.metadata.tables[t].columns.keys()) == cols, t


def test_core_tables_never_reference_plugin_tables():
    """Foreign keys of the core tables point only at core tables."""
    for name in CORE_TABLES:
        t = m.Base.metadata.tables[name]
        assert {fk.column.table.name for fk in t.foreign_keys} <= CORE_TABLES, name


def test_core_migration_folder():
    """The core folder holds the Community baseline, which creates exactly the core tables,
    and the data-only revisions after it."""
    core = sorted(p.name for p in migrate.CORE_VERSIONS.glob("*.py"))
    assert core == ["core_0002_os_labels.py", "core_base_community.py"]
    assert "create_table" not in (migrate.CORE_VERSIONS / "core_0002_os_labels.py").read_text()
    text_core = (migrate.CORE_VERSIONS / "core_base_community.py").read_text()
    assert "AGPL-3.0-or-later" in text_core
    import re
    assert set(re.findall(r"create_table\('([a-z_]+)'", text_core)) == CORE_TABLES


def test_core_registry_has_no_migration_dirs():
    """Without plugins only the core migrations run; a missing folder is refused."""
    assert build_registry(builtin=[], use_entry_points=False).migration_dirs() == []
    assert migrate.version_dirs(Registry()) == [migrate.CORE_VERSIONS]
    with pytest.raises(ValueError):
        Registry().add_migration_dir(migrate.MIGRATIONS / "nope")


def test_alembic_config_has_no_password_and_escapes_percent():
    """The Alembic config takes its URL from the caller and survives a % in the password."""
    cfg = migrate.alembic_config("postgresql://u:p%40ss@h/db", Registry())
    assert cfg.get_main_option("sqlalchemy.url") == "postgresql://u:p%40ss@h/db"
    ini = (SERVER / "alembic.ini").read_text()
    assert "sqlalchemy.url" not in ini and "P1ssw0Rd" not in ini


def test_legacy_database_refused(tmp_path):
    """A database at a pre-3.2 revision, or at a revision of the replaced v3.2 chain, is refused
    before anything runs; a new one is not."""
    url = f"sqlite:///{tmp_path / 'old.sqlite'}"
    migrate.check_not_legacy(url)                                     # empty database: fine
    e = create_engine(url)
    with e.begin() as c:
        c.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY)"))
        c.execute(text("INSERT INTO alembic_version VALUES ('e1f2a3b4c5d6')"))
    with pytest.raises(migrate.LegacySchemaError, match="before v3.2"):
        migrate.upgrade(url, Registry())
    with e.begin() as c:                              # the v3.2 chain replaced by the baselines
        c.execute(text("UPDATE alembic_version SET version_num = 'v34_core_failures'"))
    with pytest.raises(migrate.LegacySchemaError, match="replaced by a single baseline"):
        migrate.upgrade(url, Registry())


# ------------------------------------------------------------------ incident API fields

class _Prov(TicketProvider):
    """Ticket provider with a URL."""
    name = "fake"

    def ticket_url(self, ticket):
        """Fake ticket url."""
        return f"https://itsm.example/{ticket}"


def test_incident_fields_merge_and_survive_a_failing_provider(sdb):
    """Fields from several providers merge; a failing provider is skipped."""
    inc = _incident(sdb)
    reg = Registry()
    reg.add_incident_fields(lambda db, ids, detail: {i: {"a": 1} for i in ids})
    reg.add_incident_fields(lambda db, ids, detail: 1 / 0)
    reg.add_incident_fields(lambda db, ids, detail: {i: {"b": detail} for i in ids}, feature="x")
    assert reg.incident_fields(sdb, [inc.id], detail=True) == {inc.id: {"a": 1, "b": True}}
    reg.set_licence_gates(lambda f: f != "x", lambda f: True)
    assert reg.incident_fields(sdb, [inc.id]) == {inc.id: {"a": 1}}
    assert reg.incident_fields(sdb, []) == {}


def test_enrich_adds_ticket_url_and_plugin_fields_without_overwriting(sdb, monkeypatch):
    """The incident API shows the ticket link from its provider and plugin fields."""
    from axara.community.api.routes import incidents
    from axara.community.plugins import loader
    reg = Registry()
    reg.add_ticket_provider(_Prov())
    reg.add_incident_fields(lambda db, ids, detail: {i: {"parent_incident_id": "p", "title": "x"} for i in ids})
    monkeypatch.setattr(loader, "_registry", reg)
    inc = _incident(sdb, ticket_provider="fake", ticket_ref="FAKE-7")
    d = incidents._enrich(incidents._load(inc.id, sdb), sdb, detail=True)
    assert d["ticket_provider"] == "fake" and d["ticket_ref"] == "FAKE-7"
    assert d["ticket_url"] == "https://itsm.example/FAKE-7"
    assert d["parent_incident_id"] == "p" and d["title"] == "Disk"          # core column wins
    assert "jira_ticket_id" not in d


# ------------------------------------------------------------------ Postgres (real migrations)

@pytest.fixture
def pg():
    """The test Postgres database, emptied before and after."""
    e = create_engine(PG_URL)

    def wipe():
        """Drop everything the migrations create."""
        with e.begin() as c:
            c.execute(text("DROP SCHEMA public CASCADE"))
            c.execute(text("CREATE SCHEMA public"))
    wipe()
    yield e
    e.dispose()
    wipe()


def _tables(e):
    """Table names of the database."""
    return set(inspect(e).get_table_names())


@needs_pg
def test_pg_community_schema(pg):
    """The Community migrations create exactly the core tables, and run again cleanly."""
    reg = Registry()
    migrate.upgrade(PG_URL, reg)
    assert _tables(pg) - {"alembic_version"} == CORE_TABLES
    for t in ("applications", "incidents"):
        assert {c["name"] for c in inspect(pg).get_columns(t)} == CORE_COLUMNS[t], t
    migrate.upgrade(PG_URL, reg)                                          # idempotent


@needs_pg
def test_pg_os_names_migrated_to_display_form(pg):
    """core_0002_os_labels rewrites the lower-case OS names of earlier agents to Linux /
    Windows / MacOS, leaves others alone, and downgrades back."""
    from alembic import command
    cfg = migrate.alembic_config(PG_URL, Registry())
    command.upgrade(cfg, "core_base_community")
    with pg.begin() as c:
        for host, os_name in (("a", "linux"), ("b", "windows"), ("c", "darwin"), ("d", "Linux"), ("e", None),
                              ("f", "freebsd")):
            c.execute(text("INSERT INTO servers (id, hostname, os_type, status) "
                           "VALUES (gen_random_uuid(), :h, :o, 'active')"), {"h": host, "o": os_name})
    migrate.upgrade(PG_URL, Registry())

    def rows():
        """hostname -> os_type."""
        with pg.connect() as c:
            return dict(c.execute(text("SELECT hostname, os_type FROM servers")).fetchall())
    assert rows() == {"a": "Linux", "b": "Windows", "c": "MacOS", "d": "Linux", "e": None, "f": "freebsd"}
    command.downgrade(cfg, "core_base_community")
    assert rows() == {"a": "linux", "b": "windows", "c": "darwin", "d": "linux", "e": None, "f": "freebsd"}


@needs_pg
def test_pg_audit_log_stays_append_only(pg):
    """The baseline keeps the triggers that block UPDATE/DELETE on audit_log."""
    migrate.upgrade(PG_URL, Registry())
    with pg.begin() as c:
        c.execute(text("INSERT INTO audit_log (ts, actor_type, action, outcome, prev_hash, hash) "
                       "VALUES (now(), 'system', 't', 'success', '0', 'h1')"))
    with pytest.raises(Exception, match="append-only"):
        with pg.begin() as c:
            c.execute(text("DELETE FROM audit_log"))


def _model_drift(engine, tables):
    """Differences between a migrated database and the models, for the given tables
    (types and server defaults included); [] when they match exactly."""
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    def ours(obj, name, type_, reflected, compare_to):
        """Only the given tables (other plugins' models may be imported in the same run)."""
        t = name if type_ == "table" else getattr(getattr(obj, "table", None), "name", None)
        return t in tables if t else True
    with engine.connect() as c:
        ctx = MigrationContext.configure(c, opts={"compare_type": True, "compare_server_default": True,
                                                  "include_object": ours})
        return compare_metadata(ctx, m.Base.metadata)


@needs_pg
def test_pg_core_baseline_matches_the_models(pg):
    """The Community baseline creates exactly what the Community models describe."""
    migrate.upgrade(PG_URL, Registry())
    assert _model_drift(pg, CORE_TABLES) == []


# ------------------------------------------------------------------ start-up schema check

@needs_pg
def test_pg_startup_schema_check_applies_only_what_is_missing(pg):
    """A new database gets the baseline once; a current one is left alone; with the automatic
    step off, a database missing revisions stops the server with the command to run."""
    reg = Registry()
    with pytest.raises(migrate.PendingMigrationsError, match="manage.py migrate"):
        migrate.ensure_schema(PG_URL, reg, auto=False)
    assert _tables(pg) == set()
    applied = migrate.ensure_schema(PG_URL, reg, auto=True)
    assert applied == ["core_base_community", "core_0002_os_labels"]
    assert migrate.pending_revisions(PG_URL, reg) == []
    assert _tables(pg) - {"alembic_version"} == CORE_TABLES
    assert {"failure_count", "last_failure_at"} <= {c["name"] for c in inspect(pg).get_columns("incidents")}
    assert migrate.ensure_schema(PG_URL, reg, auto=False) == []            # current: nothing to do


@needs_pg
def test_pg_startup_schema_check_with_workers_starting_together(pg):
    """Workers starting at the same time migrate once between them (advisory lock)."""
    import threading
    reg, results, errors = Registry(), [], []

    def worker():
        """One server worker starting up."""
        try:
            results.append(migrate.ensure_schema(PG_URL, reg, auto=True))
        except Exception as e:                                             # pragma: no cover
            errors.append(e)
    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(120)
    assert not errors
    assert sum(1 for r in results if r) == 1 and migrate.pending_revisions(PG_URL, reg) == []


def test_startup_schema_check_skips_other_databases():
    """Development and test databases other than PostgreSQL are not checked."""
    assert migrate.ensure_schema("sqlite:////tmp/x.db", Registry(), auto=False) == []
