# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Nightly data retention: old metrics, old resolved incidents and old server log files.

Settings (Settings page, Data Retention; read through common.settings):
  * metrics_days   - metrics older than this are deleted (at least 100 days);
  * incidents_days - incidents resolved or closed longer ago than this are deleted with their
                     comments and screenshot (at least 100 days); open incidents are never
                     deleted, whatever their age;
  * logs_days      - server log files older than this are deleted (agents prune their own).

The audit log and the similar-incident memory are never touched. Deletion runs in batches
so a large first run does not hold long locks. One audit event records each run. Runs in the
leader worker only, once a day at RUN_AT_UTC_HOUR.
"""
import logging
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Optional

from sqlalchemy import text

from axara.community.common.settings import retention_settings

logger = logging.getLogger(__name__)

BATCH = 10000
INCIDENT_BATCH = 500
RUN_AT_UTC_HOUR = 2            # 02:15 UTC
RUN_AT_MINUTE = 15
DONE_STATUSES = ("resolved", "closed")


def _now() -> datetime:
    """Current UTC time (tests replace it)."""
    return datetime.now(timezone.utc)


def prune_metrics(db, days: int, now: Optional[datetime] = None) -> int:
    """Delete metrics older than `days`, in batches.

    Args:
        db: Session (committed per batch).
        days: Days to keep.
        now: Current time (tests).

    Returns:
        Rows deleted.
    """
    cutoff = (now or _now()) - timedelta(days=days)
    total = 0
    while True:
        n = db.execute(text("""
            DELETE FROM metrics WHERE id IN (
                SELECT id FROM metrics WHERE timestamp < :cutoff LIMIT :n)
        """), {"cutoff": cutoff, "n": BATCH}).rowcount
        db.commit()
        total += n or 0
        if not n or n < BATCH:
            return total


def _remove_attachment(path: Optional[str]) -> None:
    """Delete an incident screenshot, but only inside the attachments folder.

    Args:
        path: Stored attachment path.
    """
    if not path:
        return
    base = Path(os.getenv("ATTACHMENTS_DIR", "/app/attachments")).resolve()
    try:
        p = Path(path).resolve()
        if base in p.parents and p.is_file():
            p.unlink()
    except OSError:
        pass


def prune_incidents(db, days: int, now: Optional[datetime] = None, registry=None) -> int:
    """Delete incidents resolved or closed more than `days` ago, in batches, with their comments
    and screenshots. Monitor states pointing at them are detached; plugins remove their own
    rows through the "incidents_pruning" event.

    Args:
        db: Session (committed per batch).
        days: Days to keep after resolution.
        now: Current time (tests).
        registry: Plugin registry (default: the process registry).

    Returns:
        Incidents deleted.
    """
    if registry is None:
        from axara.community.plugins.loader import get_registry
        registry = get_registry()
    cutoff = (now or _now()) - timedelta(days=days)
    total = 0
    while True:
        rows = db.execute(text("""
            SELECT id, attachment FROM incidents
             WHERE status IN :done AND COALESCE(resolved_at, updated_at, created_at) < :cutoff
             ORDER BY COALESCE(resolved_at, updated_at, created_at) LIMIT :n
        """).bindparams(_expanding("done")), {"done": list(DONE_STATUSES), "cutoff": cutoff,
                                              "n": INCIDENT_BATCH}).fetchall()
        if not rows:
            return total
        ids = [str(r[0]) for r in rows]
        try:
            registry.emit("incidents_pruning", db, ids, strict=True)
            params = {"ids": ids}
            for sql in ("UPDATE monitor_states SET incident_id = NULL WHERE incident_id IN :ids",
                        "UPDATE log_monitor_states SET incident_id = NULL WHERE incident_id IN :ids",
                        "DELETE FROM incident_comments WHERE incident_id IN :ids",
                        "DELETE FROM incidents WHERE id IN :ids"):
                db.execute(text(sql).bindparams(_expanding("ids")), params)
            db.commit()
        except Exception:
            db.rollback()
            logger.error("Retention: could not delete a batch of %d incident(s); stopping", len(ids),
                         exc_info=True)
            return total
        for r in rows:
            _remove_attachment(r[1])
        total += len(ids)
        if len(rows) < INCIDENT_BATCH:
            return total


def _expanding(name: str):
    """A bind parameter that expands a list for IN (...)."""
    from sqlalchemy import bindparam
    return bindparam(name, expanding=True)


def prune_server_logs(days: int) -> int:
    """Delete server log files older than `days`.

    Args:
        days: Days to keep.

    Returns:
        Files deleted.
    """
    from axara.community.common.daily_log import prune
    return len(prune(os.getenv("LOG_DIR", "/app/logs"), "server", days))


def run_once(db, now: Optional[datetime] = None, registry=None) -> Dict[str, int]:
    """One retention run with the current settings, recorded in the audit log.

    Args:
        db: Session.
        now: Current time (tests).
        registry: Plugin registry (tests).

    Returns:
        {"metrics": rows, "incidents": rows, "log_files": files, plus the settings used}.
    """
    cfg = retention_settings()
    out = {"metrics_days": cfg["metrics_days"], "incidents_days": cfg["incidents_days"],
           "logs_days": cfg["logs_days"], "metrics": 0, "incidents": 0, "log_files": 0}
    for key, fn in (("metrics", lambda: prune_metrics(db, cfg["metrics_days"], now)),
                    ("incidents", lambda: prune_incidents(db, cfg["incidents_days"], now, registry)),
                    ("log_files", lambda: prune_server_logs(cfg["logs_days"]))):
        try:
            out[key] = fn()
        except Exception:
            db.rollback()
            logger.error("Retention: %s pruning failed", key, exc_info=True)
    logger.info("Retention: deleted %d metric(s), %d incident(s), %d log file(s) "
                "(keeping %d / %d / %d days)", out["metrics"], out["incidents"], out["log_files"],
                cfg["metrics_days"], cfg["incidents_days"], cfg["logs_days"])
    try:
        from axara.community.common import audit
        audit.record("retention.prune", actor="retention-job", actor_type="system",
                     resource_type="retention", details=out)
    except Exception:
        logger.warning("Retention: audit event not written", exc_info=True)
    return out


def seconds_until_next_run(now: Optional[datetime] = None) -> float:
    """Seconds from now until the next RUN_AT_UTC_HOUR:RUN_AT_MINUTE UTC.

    Args:
        now: Current time (tests).

    Returns:
        Seconds (> 0).
    """
    now = now or _now()
    nxt = now.replace(hour=RUN_AT_UTC_HOUR, minute=RUN_AT_MINUTE, second=0, microsecond=0)
    if nxt <= now:
        nxt += timedelta(days=1)
    return (nxt - now).total_seconds()


class RetentionJob:
    """Background thread running run_once every day."""

    def __init__(self):
        """Create a stopped job."""
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        """Start the thread (idempotent)."""
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="retention", daemon=True)
        self._thread.start()
        logger.info("Retention job started (daily at %02d:%02d UTC)", RUN_AT_UTC_HOUR, RUN_AT_MINUTE)

    def stop(self) -> None:
        """Ask the thread to stop at its next wake-up."""
        self._stop.set()

    def _run(self) -> None:
        """Thread body: sleep until the run time, run, repeat."""
        from axara.community.database import SessionLocal
        while not self._stop.wait(seconds_until_next_run()):
            db = SessionLocal()
            try:
                run_once(db)
            except Exception:
                logger.exception("Retention run failed")
                db.rollback()
            finally:
                db.close()
