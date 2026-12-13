# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Agent-wide settings sent by the server in monitors.yaml (`agent_settings`), and the
agent's daily log file.

log_retention_days (the server's Logs (days) setting): the agent keeps that many days of
logs/agent-YYYY-MM-DD.log, deleting older files when the setting arrives and at each new day.
"""
import logging
from pathlib import Path
from typing import Any, Dict, Optional

from axara.agent.utils.daily_log import DailyFileHandler, prune

logger = logging.getLogger(__name__)

LOG_BASE = "agent"
DEFAULT_LOG_DAYS = 14
_state = {"log_days": DEFAULT_LOG_DAYS, "log_dir": Path("logs")}


def log_days() -> int:
    """Days of agent log files kept."""
    return _state["log_days"]


class AgentLogHandler(DailyFileHandler):
    """The agent's daily log file; old files are deleted when a new day's file is opened."""

    def _open_for(self, day) -> None:
        """Open the day's file, then delete files older than the retention."""
        super()._open_for(day)
        prune(self.directory, self.base, log_days(), today=day)


def log_handler(log_dir) -> AgentLogHandler:
    """Create the agent's daily log handler for a folder.

    Args:
        log_dir: Log folder.

    Returns:
        The handler.
    """
    _state["log_dir"] = Path(log_dir)
    return AgentLogHandler(log_dir, LOG_BASE)


def apply(settings: Optional[Dict[str, Any]]) -> None:
    """Apply agent_settings from monitors.yaml (missing or invalid values are ignored).

    Args:
        settings: The agent_settings mapping, or None.
    """
    if not isinstance(settings, dict):
        return
    v = settings.get("log_retention_days")
    try:
        if isinstance(v, bool):
            raise ValueError
        days = max(1, min(365, int(v)))
    except (TypeError, ValueError):
        return
    if days != _state["log_days"]:
        logger.info("Log retention set to %d day(s) by the server", days)
        _state["log_days"] = days
    removed = prune(_state["log_dir"], LOG_BASE, days)
    if removed:
        logger.info("Deleted %d old log file(s)", len(removed))
