# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Monitor Report paging and CSV export (31 Dec 2026).

The report is filtered, sorted and paged in the database, with a true total: "All time" is
everything still kept (it used to stop at 10,000 rows per server) and long ranges are paged
(they used to send every row to the browser). The CSV export writes the whole filtered result,
at most 100,000 rows, with formula-like text escaped, and is audited.

The Postgres tests need AXARA_TEST_PG_URL (an empty database they may fill and drop).
"""
import csv
import io
import os
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

SERVER = Path(__file__).resolve().parents[2]
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))
os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/axara-report-import.db")
os.environ.setdefault("SECRET_KEY", "test-secret")
sys.modules.setdefault("chromadb", types.ModuleType("chromadb"))

from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from axara.community.database.repositories import metric_report as mr  # noqa: E402

PG_URL = os.getenv("AXARA_TEST_PG_URL")
needs_pg = pytest.mark.skipif(not PG_URL, reason="AXARA_TEST_PG_URL not set")


def test_csv_safe_escapes_formulas_not_numbers():
    """Text that a spreadsheet would run is prefixed; numbers and plain text are not."""
    assert mr.csv_safe("=HYPERLINK(\"http://x\")") == "'=HYPERLINK(\"http://x\")"
    for s in ("+1", "-cmd", "@SUM(A1)", "\tx", "\rx"):
        assert mr.csv_safe(s) == "'" + s
    assert mr.csv_safe(-5.5) == "-5.5"
    assert mr.csv_safe(7) == "7"
    assert mr.csv_safe(None) == ""
    assert mr.csv_safe("CPU Monitor") == "CPU Monitor"


# ------------------------------------------------------------------ Postgres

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


NOW = datetime.now(timezone.utc)


def _seed(S, per_server=30, hosts=("web-a", "web-b", "db-c")):
    """Three hosts in two applications; per host CPU and Disk results, one a minute, plus
    one old failing CPU result (40 days) and, on the last host, a removed-agent decoy."""
    from axara.community.database import models as m
    with S() as db:
        shop = m.Application(name="Shop", environment="production")
        crm = m.Application(name="Crm", environment="staging")
        db.add_all([shop, crm])
        db.flush()
        sids = {}
        for i, h in enumerate(hosts):
            s = m.Server(hostname=h, status="active")
            db.add(s)
            db.flush()
            db.add(m.ApplicationServer(application_id=(shop if i < 2 else crm).id, server_id=s.id))
            cpu = m.MonitorConfig(name=f"CPU {h}", type="cpu", server_id=s.id)
            disk = m.MonitorConfig(name=f"=Disk {h}", type="disk", server_id=s.id)
            db.add_all([cpu, disk])
            db.flush()
            for k in range(per_server):
                ts = NOW - timedelta(minutes=k)
                db.add(m.Metric(server_id=s.id, monitor_config_id=cpu.id, metric_type="cpu",
                                metric_name="cpu", metric_value=float(k), status="pass", timestamp=ts))
                db.add(m.Metric(server_id=s.id, monitor_config_id=disk.id, metric_type="disk",
                                metric_name="disk", metric_value=50.0 + i, status="pass", timestamp=ts))
            db.add(m.Metric(server_id=s.id, monitor_config_id=cpu.id, metric_type="cpu",
                            metric_name="cpu", metric_value=99.0, status="fail",
                            timestamp=NOW - timedelta(days=40)))
            sids[h] = s.id
        gone = m.Server(hostname="old-host", status="decommissioned")
        db.add(gone)
        db.flush()
        db.add(m.Metric(server_id=gone.id, metric_type="cpu", metric_name="cpu", metric_value=1.0,
                        status="pass", timestamp=NOW))
        db.commit()
        return sids


@needs_pg
def test_all_time_counts_everything_and_pages(pg):
    """All time: true total across hosts, pages that do not overlap, newest first."""
    _seed(pg)
    with pg() as db:
        f = mr.ReportFilter()
        p1 = mr.report_page(db, f, page=1, page_size=50)
        p2 = mr.report_page(db, f, page=2, page_size=50)
        last = mr.report_page(db, f, page=4, page_size=50)
    assert p1["total"] == 3 * (30 * 2 + 1) == 183          # removed agent left out
    assert len(p1["items"]) == 50 and len(last["items"]) == 183 - 150
    assert not {r["id"] for r in p1["items"]} & {r["id"] for r in p2["items"]}
    ts = [r["timestamp"] for r in p1["items"] + p2["items"]]
    assert ts == sorted(ts, reverse=True)
    assert {r["hostname"] for r in p1["items"]} <= {"web-a", "web-b", "db-c"}


@needs_pg
def test_more_than_ten_thousand_rows_are_not_cut(pg):
    """The old page stopped at 10,000 rows per server for All time; the total now has them all."""
    sid = _seed(pg, per_server=1, hosts=("big",))["big"]
    with pg() as db:
        db.execute(text("""
            INSERT INTO metrics (server_id, metric_type, metric_name, metric_value, status, timestamp)
            SELECT :sid, 'cpu', 'cpu', g, 'pass', now() - (g || ' seconds')::interval
            FROM generate_series(1, 10500) g"""), {"sid": sid})
        db.commit()
        got = mr.report_page(db, mr.ReportFilter(), page=1, page_size=10)
    assert got["total"] == 10500 + 3


@needs_pg
def test_filters(pg):
    """Application, environment, host, type, status and time range each narrow the total."""
    _seed(pg)
    with pg() as db:
        def total(**kw):
            """Total for these filters."""
            f = mr.ReportFilter(**kw)
            if f.metric_type:
                f.type_aliases = {f.metric_type}
            return mr.report_page(db, f)["total"]
        assert total(application="Shop") == 2 * 61
        assert total(environment="staging") == 61
        assert total(hostname="db-c") == 61
        assert total(metric_type="disk") == 3 * 30
        assert total(status="fail") == 3
        assert total(hours=1) == 3 * 60                    # the 40-day-old results drop out
        assert total(hours=24 * 50) == 183
        assert total(application="Shop", metric_type="cpu", status="fail") == 2
        assert total(application="Nope") == 0


@needs_pg
def test_type_filter_includes_stand_in_types(pg):
    """A plugin stand-in type is found under the core type it is shown as."""
    from axara.community.database import models as m
    sid = _seed(pg, per_server=1, hosts=("h",))["h"]
    with pg() as db:
        db.add(m.Metric(server_id=sid, metric_type="net_plus", metric_name="n", metric_value=1.0,
                        status="pass", timestamp=NOW))
        db.commit()
        f = mr.ReportFilter(metric_type="network", type_aliases={"network", "net_plus"})
        assert mr.report_page(db, f)["total"] == 1


@needs_pg
def test_sort_by_every_field(pg):
    """Every whitelisted sort works both ways, server columns included, with stable ties."""
    _seed(pg)
    with pg() as db:
        for field in mr.SORT_FIELDS:
            for direction in ("asc", "desc"):
                rows = mr.report_page(db, mr.ReportFilter(sort=field, direction=direction),
                                      page_size=500)["items"]
                assert len(rows) == 183
                keys = [r[field] for r in rows]
                assert keys == sorted(keys, reverse=direction == "desc"), (field, direction)
                ids = [r["id"] for r in rows]
                assert len(set(ids)) == len(ids)


@needs_pg
def test_csv_rows_escaped_and_limited(pg):
    """CSV rows follow the sort, escape the '=Disk' monitor names, and stop at the limit."""
    _seed(pg)
    with pg() as db:
        rows = list(mr.report_rows(db, mr.ReportFilter(metric_type="disk", type_aliases={"disk"},
                                                       sort="monitor_name", direction="asc")))
        assert len(rows) == 90
        name_col = mr.CSV_COLUMNS.index("monitor_name")
        assert all(r[name_col].startswith("'=Disk ") for r in rows)
        assert len(list(mr.report_rows(db, mr.ReportFilter(), limit=7))) == 7


# ------------------------------------------------------------------ the routes

@pytest.fixture
def client(pg, monkeypatch):
    """The metrics router on a test app, signed in, using the test database."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from axara.community import database
    from axara.community.api.guards import require_user
    from axara.community.api.routes import metrics
    from axara.community.common import audit
    monkeypatch.setattr(database, "SessionLocal", pg)
    events = []
    monkeypatch.setattr(audit, "record", lambda action, **kw: events.append((action, kw)))
    app = FastAPI()
    app.include_router(metrics.router)
    app.dependency_overrides[require_user] = lambda: types.SimpleNamespace(id="u1", username="viewer")

    def db():
        """Test session."""
        s = pg()
        try:
            yield s
        finally:
            s.close()
    app.dependency_overrides[metrics.get_db] = db
    c = TestClient(app)
    c.events = events
    return c


@needs_pg
def test_report_route_validates_and_pages(client):
    """Bad sort, direction, status and page size are refused; a good query pages."""
    _seed(pg_factory(client))
    assert client.get("/api/v1/metrics/report?sort=password").status_code == 400
    assert client.get("/api/v1/metrics/report?direction=sideways").status_code == 400
    assert client.get("/api/v1/metrics/report?status=bogus").status_code == 400
    assert client.get("/api/v1/metrics/report?page_size=501").status_code == 422
    assert client.get("/api/v1/metrics/report?page=0").status_code == 422
    r = client.get("/api/v1/metrics/report?metric_type=cpu&page_size=20&sort=value&direction=asc")
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 3 * 31 and len(body["items"]) == 20
    assert body["items"][0]["value"] == 0.0


@needs_pg
def test_csv_route_streams_audits_and_refuses_too_many(client, monkeypatch):
    """CSV download with a header row, audited with its filters; over the limit → 400."""
    _seed(pg_factory(client))
    r = client.get("/api/v1/metrics/report.csv?hostname=web-a")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(r.text)))
    assert rows[0] == list(mr.CSV_COLUMNS) and len(rows) == 1 + 61
    action, kw = client.events[-1]
    assert action == "metrics.report.export"
    assert kw["details"] == {"rows": 61, "filters": {"hostname": "web-a"}} and kw["actor"] == "viewer"
    monkeypatch.setattr(mr, "CSV_MAX_ROWS", 100)
    r = client.get("/api/v1/metrics/report.csv")
    assert r.status_code == 400 and "183 results match" in r.json()["detail"]
    assert len(client.events) == 1


def pg_factory(client):
    """The session factory behind the client's database override."""
    from axara.community import database
    return database.SessionLocal
