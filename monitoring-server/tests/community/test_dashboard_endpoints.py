# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Every helper in the dashboard's services/api.js `endpoints` is used by a page, and every
`endpoints.<name>` a page calls exists (unused helpers were removed on 28 Dec 2026)."""
import re
from pathlib import Path

DASHBOARD = Path(__file__).resolve().parents[2] / "dashboard" / "src"


def _defined():
    """Names in the endpoints object."""
    text = (DASHBOARD / "services" / "api.js").read_text(encoding="utf-8")
    body = text[text.index("export const endpoints = {"):]
    body = body[:body.index("\n};")]
    return set(re.findall(r"^\s+([A-Za-z]\w*)\s*:", body, re.M))


def _called():
    """endpoints.<name> used by the dashboard sources."""
    names = set()
    for p in DASHBOARD.rglob("*.js*"):
        if p.name != "api.js":
            names |= set(re.findall(r"\bendpoints\.([A-Za-z]\w*)", p.read_text(encoding="utf-8")))
    return names


def test_every_endpoint_helper_is_used():
    """No helper is left without a caller."""
    assert _defined() - _called() == set()


def test_every_called_helper_exists():
    """No page calls a helper that does not exist."""
    assert _called() - _defined() == set()
