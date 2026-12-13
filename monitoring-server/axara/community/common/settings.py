# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Read the server settings sections that change how incidents and retention behave.

The settings are saved by any API worker; each worker re-reads them from the database at most
every CACHE_SECONDS, so a change applies everywhere within that time without a DB read for
every metric.
"""
import threading
import time
from typing import Any, Dict

CACHE_SECONDS = 30
MIN_RETENTION_DAYS = 100       # metrics and incidents are kept at least this long (reports)
LOG_DAYS_RANGE = (1, 365)

_lock = threading.Lock()
_cache: Dict[str, Any] = {"at": 0.0, "config": {}}


def _config() -> Dict[str, Any]:
    """The server settings, refreshed from the database at most every CACHE_SECONDS."""
    now = time.monotonic()
    with _lock:
        if now - _cache["at"] < CACHE_SECONDS and _cache["config"]:
            return _cache["config"]
    try:
        from axara.community.api.routes.config import get_server_config
        cfg = get_server_config() or {}
    except Exception:
        cfg = {}
    with _lock:
        _cache.update(at=now, config=cfg)
    return cfg


def clear_cache() -> None:
    """Forget the cached settings (after a save in this worker, and in tests)."""
    with _lock:
        _cache.update(at=0.0, config={})


def _int(value: Any, default: int, lo: int, hi: int) -> int:
    """A whole number within [lo, hi], or the default when the value is not a number.

    Args:
        value: Saved value.
        default: Fallback.
        lo: Smallest allowed.
        hi: Largest allowed.

    Returns:
        The number.
    """
    try:
        if isinstance(value, bool):
            raise ValueError
        n = int(float(value))
    except (TypeError, ValueError, OverflowError):
        return default
    return max(lo, min(hi, n))


def incident_settings(config: Dict[str, Any] = None) -> Dict[str, Any]:
    """The incident section, with defaults and ranges applied.

    Args:
        config: Settings to read (default: the current settings).

    Returns:
        {"deduplication_window_minutes": int (0-10080), "consecutive_failures": int (1-100),
         "auto_resolve_enabled": bool}.
    """
    sec = ((config if config is not None else _config()).get("incident") or {})
    auto = sec.get("auto_resolve_enabled", True)
    return {
        "deduplication_window_minutes": _int(sec.get("deduplication_window_minutes", 60), 60, 0, 10080),
        "consecutive_failures": _int(sec.get("consecutive_failures", 3), 3, 1, 100),
        "auto_resolve_enabled": auto if isinstance(auto, bool) else str(auto).lower() not in ("0", "false", "no", "off"),
    }


def retention_settings(config: Dict[str, Any] = None) -> Dict[str, int]:
    """The retention section, with defaults and limits applied.

    Args:
        config: Settings to read (default: the current settings).

    Returns:
        {"metrics_days": int (>= 100), "incidents_days": int (>= 100), "logs_days": int (1-365)}.
    """
    sec = ((config if config is not None else _config()).get("retention") or {})
    big = 36500
    return {
        "metrics_days": _int(sec.get("metrics_days", MIN_RETENTION_DAYS), MIN_RETENTION_DAYS, MIN_RETENTION_DAYS, big),
        "incidents_days": _int(sec.get("incidents_days", MIN_RETENTION_DAYS), MIN_RETENTION_DAYS, MIN_RETENTION_DAYS, big),
        "logs_days": _int(sec.get("logs_days", 14), 14, *LOG_DAYS_RANGE),
    }
