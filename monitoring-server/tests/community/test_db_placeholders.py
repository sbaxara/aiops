# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Agent registration creates a disabled placeholder database monitor for each engine the
agent can check, Redis, Oracle and SQL Server included (the Community edition has no DCA to
propose them)."""
import os
import sys
import types
from pathlib import Path
from types import SimpleNamespace

SERVER = Path(__file__).resolve().parents[2]
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))
os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/axara-placeholders-import.db")
os.environ.setdefault("SECRET_KEY", "test-secret")
sys.modules.setdefault("chromadb", types.ModuleType("chromadb"))

from axara.community.api.routes import agents  # noqa: E402


class _Repo:
    """Records what registration would create."""

    def __init__(self):
        """Start empty."""
        self.made = []

    def find_or_create(self, application_id, server_id, monitor_type, defaults):
        """Record one monitor and return it."""
        self.made.append((monitor_type, defaults))
        return defaults


def test_placeholders_for_every_database_engine():
    """Each database capability gives one disabled placeholder with its engine and port."""
    repo = _Repo()
    caps = ["mysql", "postgres", "mongodb", "redis", "oracle", "mssql"]
    agents._create_monitor_configs(None, repo, SimpleNamespace(id="a"), SimpleNamespace(id="s"), caps)
    dbs = {d["subtype"]: d for t, d in repo.made if t == "database"}
    assert set(dbs) == set(caps)
    assert all(d["enabled"] is False for d in dbs.values())
    assert (dbs["redis"]["config"]["port"], dbs["redis"]["config"]["db_index"]) == (6379, 0)
    assert dbs["oracle"]["config"]["port"] == 1521 and dbs["oracle"]["name"] == "Oracle Monitor"
    assert dbs["mssql"]["config"]["port"] == 1433 and dbs["mssql"]["config"]["instance"] == ""
    assert dbs["mssql"]["config"]["tls"] is False


def test_no_placeholder_without_the_driver():
    """An agent that reports no database driver gets no database placeholders."""
    repo = _Repo()
    agents._create_monitor_configs(None, repo, SimpleNamespace(id="a"), SimpleNamespace(id="s"), ["cpu"])
    assert not [t for t, _ in repo.made if t == "database"]
