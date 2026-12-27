# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""OS names: the agent registers Linux / Windows / MacOS, and OS tests ignore case."""
import sys
from pathlib import Path

import pytest
import yaml

AGENT = Path(__file__).resolve().parents[1]
if str(AGENT) not in sys.path:
    sys.path.insert(0, str(AGENT))

from axara.agent.core import agent as agent_mod  # noqa: E402
from axara.agent.core.os_names import is_linux, is_windows, os_family, os_label  # noqa: E402


@pytest.mark.parametrize("value,family,label", [
    ("Linux", "linux", "Linux"), ("linux", "linux", "Linux"), ("WINDOWS", "windows", "Windows"),
    ("Darwin", "macos", "MacOS"), ("macos", "macos", "MacOS"), ("FreeBSD", "freebsd", "Freebsd"),
    (None, "", ""), ("  ", "", "")])
def test_family_and_label(value, family, label):
    """os_family is lower case, os_label the display form, for any input case."""
    assert os_family(value) == family and os_label(value) == label


def test_is_windows_and_is_linux_ignore_case():
    """The OS tests accept the old lower-case and the new display names."""
    assert is_windows("Windows") and is_windows("windows") and not is_windows("Linux")
    assert is_linux("Linux") and is_linux("linux") and not is_linux("Windows") and not is_linux(None)


@pytest.mark.parametrize("system,sent", [("Linux", "Linux"), ("Windows", "Windows"), ("Darwin", "MacOS")])
def test_registration_sends_the_display_name(tmp_path, monkeypatch, system, sent):
    """The registration request carries os_type Linux / Windows / MacOS."""
    boot = tmp_path / "bootstrap.yaml"
    boot.write_text(yaml.safe_dump({"central_server": {"url": "https://srv"}, "application": {"name": "a"}}))
    captured = {}

    class Sender:
        """Records the registration request and refuses it."""

        def __init__(self, **_kw):
            """Accept the sender options."""
            self.last_error = "refused"

        def register_agent(self, data, enrolment_token=None):
            """Record the data."""
            captured.update(data)
            return None
    monkeypatch.setattr(agent_mod, "APISender", Sender)
    monkeypatch.setattr(agent_mod.platform, "system", lambda: system)
    a = object.__new__(agent_mod.MonitoringAgent)
    a.bootstrap_file = boot
    monkeypatch.setattr(a, "_get_primary_ip", lambda: "10.0.0.5", raising=False)
    monkeypatch.setattr(a, "_get_agent_version", lambda: "2.0.0", raising=False)
    monkeypatch.setattr(a, "_detect_capabilities", lambda: [], raising=False)
    assert a._register_and_configure("axe_token") is False
    assert captured["os_type"] == sent
