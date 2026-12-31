# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Monitor Report query: filter, sort and page metric results in the database.

The Monitor Report used to load each server's results into the browser (at most 10,000
rows per server for "All time", no limit for 30 or 90 days) and filter them there. This
module does the filtering, sorting and paging in one query and returns a true total.

Application and environment belong to a server (through its first application link, as
the Servers page shows them), so they are resolved per server first; the metric query then
filters on the matching server ids and sorts on them with a CASE mapping of bound values.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterator, List, Optional, Tuple

from sqlalchemy import case, false
from sqlalchemy.orm import Session

from axara.community.database.models import (Application, ApplicationServer, Metric,
                                              MonitorConfig, Server)

PAGE_SIZE_DEFAULT = 100
PAGE_SIZE_MAX = 500
CSV_MAX_ROWS = 100_000
SORT_FIELDS = ("id", "hostname", "application", "environment", "type", "monitor_name",
               "value", "status", "timestamp")
STATUSES = ("pass", "warning", "fail", "error", "timeout")


@dataclass
class ReportFilter:
    """The Monitor Report's filters, as the page sends them."""
    application: str = ""
    environment: str = ""
    hostname: str = ""
    metric_type: str = ""
    status: str = ""
    hours: Optional[int] = None          # None or 0: everything still kept
    sort: str = "timestamp"
    direction: str = "desc"
    type_aliases: set = field(default_factory=set)  # stand-in types shown as metric_type


@dataclass
class ServerInfo:
    """A server's report columns."""
    hostname: str
    application: str
    environment: str


def report_servers(db: Session) -> Dict[str, ServerInfo]:
    """Registered (not removed) servers with their application and environment.

    Args:
        db: Session.

    Returns:
        Server id → ServerInfo. A server without an application shows "—".
    """
    from axara.community.api import agent_lifecycle as lifecycle  # same rule as the Servers page
    servers = db.query(Server.id, Server.hostname).filter(lifecycle.not_decommissioned()).all()
    links: Dict[str, Tuple[str, str]] = {}
    rows = (db.query(ApplicationServer.server_id, Application.name, Application.environment)
            .join(Application, Application.id == ApplicationServer.application_id)
            .order_by(ApplicationServer.server_id, Application.name)
            .all())
    for server_id, name, env in rows:
        links.setdefault(server_id, (name, env))
    out = {}
    for sid, host in servers:
        name, env = links.get(sid, (None, None))
        out[sid] = ServerInfo(host or "—", name or "—", env or "—")
    return out


def _matching_servers(servers: Dict[str, ServerInfo], f: ReportFilter) -> List[str]:
    """Ids of the servers that pass the application, environment and host filters."""
    return [sid for sid, s in servers.items()
            if (not f.application or s.application == f.application)
            and (not f.environment or s.environment == f.environment)
            and (not f.hostname or s.hostname == f.hostname)]


def _query(db: Session, servers: Dict[str, ServerInfo], f: ReportFilter):
    """The filtered metric query (not yet sorted or paged), joined to the monitor name."""
    ids = _matching_servers(servers, f)
    q = (db.query(Metric.id, Metric.server_id, Metric.metric_type, MonitorConfig.name,
                  Metric.metric_value, Metric.status, Metric.timestamp)
         .outerjoin(MonitorConfig, MonitorConfig.id == Metric.monitor_config_id)
         .filter(Metric.server_id.in_(ids) if ids else false()))
    if f.metric_type:
        q = q.filter(Metric.metric_type.in_(sorted(f.type_aliases or {f.metric_type})))
    if f.status:
        q = q.filter(Metric.status == f.status)
    if f.hours:
        q = q.filter(Metric.timestamp >= datetime.now(timezone.utc) - timedelta(hours=f.hours))
    return q


def _ordered(q, servers: Dict[str, ServerInfo], f: ReportFilter):
    """Apply the sort (a whitelisted field) with Metric.id as a stable tie-break."""
    def by_server(attr):
        """Sort key for a server-level column: CASE WHEN server_id = ... (bound values)."""
        whens = [(Metric.server_id == sid, getattr(s, attr)) for sid, s in servers.items()]
        return case(*whens, else_="") if whens else Metric.server_id
    cols = {
        "id": Metric.id,
        "hostname": by_server("hostname"),
        "application": by_server("application"),
        "environment": by_server("environment"),
        "type": Metric.metric_type,
        "monitor_name": MonitorConfig.name,
        "value": Metric.metric_value,
        "status": Metric.status,
        "timestamp": Metric.timestamp,
    }
    col = cols[f.sort]
    desc = f.direction == "desc"
    primary = col.desc().nulls_last() if desc else col.asc().nulls_last()
    return q.order_by(primary, Metric.id.desc() if desc else Metric.id.asc())


def _row(r, servers: Dict[str, ServerInfo]) -> dict:
    """One result as the API returns it."""
    s = servers.get(r.server_id) or ServerInfo("—", "—", "—")
    return {
        "id": r.id,
        "server_id": r.server_id,
        "hostname": s.hostname,
        "application": s.application,
        "environment": s.environment,
        "type": r.metric_type,
        "monitor_name": r.name,
        "value": r.metric_value,
        "status": r.status,
        "timestamp": r.timestamp.isoformat() if r.timestamp else None,
    }


def report_page(db: Session, f: ReportFilter, page: int = 1,
                page_size: int = PAGE_SIZE_DEFAULT) -> dict:
    """One page of the Monitor Report.

    Args:
        db: Session.
        f: Filters and sort (sort and direction already validated).
        page: Page number from 1.
        page_size: Rows per page (1 to PAGE_SIZE_MAX).

    Returns:
        {"total", "page", "page_size", "items"}.
    """
    servers = report_servers(db)
    q = _query(db, servers, f)
    total = q.order_by(None).count()
    rows = _ordered(q, servers, f).offset((page - 1) * page_size).limit(page_size).all()
    return {"total": total, "page": page, "page_size": page_size,
            "items": [_row(r, servers) for r in rows]}


def report_count(db: Session, f: ReportFilter) -> int:
    """How many results match the filters."""
    return _query(db, report_servers(db), f).order_by(None).count()


CSV_COLUMNS = ("id", "hostname", "application", "environment", "type", "monitor_name",
               "value", "status", "timestamp")


def csv_safe(value) -> str:
    """A cell value that a spreadsheet will not run as a formula.

    Text starting with = + - @ or a tab/carriage return gets a leading apostrophe. Numbers are
    written as they are (a negative value stays a number).

    Args:
        value: Cell value.

    Returns:
        Text for the CSV cell.
    """
    if value is None:
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return repr(value) if isinstance(value, float) else str(value)
    text = str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def report_rows(db: Session, f: ReportFilter, limit: int = CSV_MAX_ROWS) -> Iterator[list]:
    """Every matching result (up to limit), sorted, as CSV-safe cells.

    Args:
        db: Session (kept open by the caller until the iterator is finished).
        f: Filters and sort.
        limit: Most rows to yield.

    Yields:
        Lists of cells in CSV_COLUMNS order.
    """
    servers = report_servers(db)
    q = _ordered(_query(db, servers, f), servers, f).limit(limit)
    for r in q.yield_per(2000):
        d = _row(r, servers)
        yield [csv_safe(d[c]) for c in CSV_COLUMNS]
