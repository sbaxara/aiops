# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A monitor whose monitors.yaml entry has `threshold_config: null` (or `config: null`) still
runs: both are read as empty dicts (DCA-accepted url monitors used to fail with
'NoneType' object has no attribute 'get')."""
import sys
from pathlib import Path
from types import SimpleNamespace

AGENT = Path(__file__).resolve().parents[1]
if str(AGENT) not in sys.path:
    sys.path.insert(0, str(AGENT))

from axara.agent.monitors import url_monitor  # noqa: E402


def test_url_monitor_with_null_thresholds(monkeypatch):
    """threshold_config: null -> {} and the check passes on HTTP 200."""
    monkeypatch.setattr(url_monitor.requests, "request",
                        lambda *a, **k: SimpleNamespace(status_code=200, text="ok"))
    mon = url_monitor.UrlMonitor({"monitor_config_id": "m1", "name": "custom-java_web-01_axara_url",
                                  "type": "url", "threshold_config": None,
                                  "config": {"url": "http://localhost:8080/"}})
    assert mon.threshold_config == {}
    assert mon.check()["status"] == "pass"
    other = url_monitor.UrlMonitor({"monitor_config_id": "m2", "name": "x", "type": "url",
                                    "threshold_config": None, "thresholds": {"a": 1}, "config": None})
    assert other.threshold_config == {"a": 1} and other.extra_config == {}
