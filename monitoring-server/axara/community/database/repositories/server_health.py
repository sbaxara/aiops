# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A server's health: healthy, degraded, critical or unknown.

Health is separate from Server.status, which is the agent's lifecycle (active or
decommissioned). One rule, used by the dashboard's health matrix and the Servers list:

  critical  an open or in-progress incident of critical severity
  degraded  any other open or in-progress incident
  unknown   no open incident and no health metric in the last 15 minutes
  healthy   no open incident and recent health metrics

Plugin metric types that are not health signals (registry.health_summary_excluded_types)
do not count as recent metrics.
"""
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterable

from sqlalchemy import case, func
from sqlalchemy.orm import Session

from axara.community.database.models import Incident, Metric

HEALTHY, DEGRADED, CRITICAL, UNKNOWN = "healthy", "degraded", "critical", "unknown"
RECENT = timedelta(minutes=15)
OPEN_STATUSES = ("open", "in_progress")


def server_health(db: Session, server_ids: Iterable[str]) -> Dict[str, str]:
    """Health of each server, in three queries whatever the number of servers.

    Args:
        db: Session.
        server_ids: Server ids.

    Returns:
        Server id → healthy, degraded, critical or unknown.
    """
    from axara.community.plugins.loader import get_registry
    ids = list(server_ids)
    if not ids:
        return {}
    incidents = dict(
        (sid, crit) for sid, crit in
        db.query(Incident.server_id,
                 func.sum(case((Incident.severity == "critical", 1), else_=0)))
        .filter(Incident.server_id.in_(ids), Incident.status.in_(OPEN_STATUSES))
        .group_by(Incident.server_id).all())
    excluded = get_registry().health_summary_excluded_types()
    cutoff = datetime.now(timezone.utc) - RECENT
    recent = set()
    for sid, mtype in (db.query(Metric.server_id, Metric.metric_type)
                       .filter(Metric.server_id.in_(ids), Metric.timestamp >= cutoff)
                       .distinct().all()):
        if mtype not in excluded:
            recent.add(sid)
    out = {}
    for sid in ids:
        if sid in incidents:
            out[sid] = CRITICAL if incidents[sid] else DEGRADED
        else:
            out[sid] = HEALTHY if sid in recent else UNKNOWN
    return out
