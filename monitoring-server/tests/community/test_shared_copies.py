# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Files the server and the agent each keep a copy of must stay identical.

The agent is installed on its own, so it cannot import server code: a few modules exist
twice. The monitor scripts matter most: every few minutes agents compare their scripts with
the server's monitor_templates by checksum and download the server's copy when they differ,
so a stale server copy replaces the agent's newer one (on 28 Dec 2026 db_monitor 1.2.0 and an
old base_monitor were being pushed over 1.3.0 and the null-threshold fix).
"""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
TEMPLATES = ROOT / "monitoring-server" / "config" / "monitor_templates"
AGENT_MONITORS = ROOT / "monitoring-agent" / "axara" / "agent" / "monitors"
PAIRS = [
    ("monitoring-server/axara/community/common/daily_log.py", "monitoring-agent/axara/agent/utils/daily_log.py"),
    ("monitoring-server/axara/community/common/os_names.py", "monitoring-agent/axara/agent/core/os_names.py"),
]


def _names(folder: Path):
    """Python file names of a folder."""
    return sorted(p.name for p in folder.glob("*.py"))


def test_every_agent_monitor_has_a_server_template_and_back():
    """The server offers exactly the monitor scripts the agent ships."""
    assert _names(TEMPLATES) == _names(AGENT_MONITORS)


@pytest.mark.parametrize("name", _names(AGENT_MONITORS))
def test_monitor_template_is_the_agents_script(name):
    """Each server template is byte-for-byte the agent's script (checksums must match)."""
    assert (TEMPLATES / name).read_bytes() == (AGENT_MONITORS / name).read_bytes(), \
        f"monitor_templates/{name} differs from agent/monitors/{name}: copy the newer one over"


@pytest.mark.parametrize("server,agent", PAIRS)
def test_shared_module_copies_match(server, agent):
    """Modules kept by both sides are identical."""
    assert (ROOT / server).read_bytes() == (ROOT / agent).read_bytes(), f"{server} differs from {agent}"
