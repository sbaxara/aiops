# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""First-start race on platform_config (31 Dec 2026).

All uvicorn workers start together, so on a fresh database each one finds no
server_config row. Exactly one may create it (and log "defaults written"); the
others load that row. Defaults never overwrite a row that already exists, so
settings an admin saved are kept.

The Postgres tests need AXARA_TEST_PG_URL (an empty database they may fill and drop).
"""
import logging
import os
import sys
import threading
import types
from pathlib import Path

import pytest

SERVER = Path(__file__).resolve().parents[2]
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))
os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/axara-config-race-import.db")
os.environ.setdefault("SECRET_KEY", "test-secret")
sys.modules.setdefault("chromadb", types.ModuleType("chromadb"))

from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

PG_URL = os.getenv("AXARA_TEST_PG_URL")
pytestmark = pytest.mark.skipif(not PG_URL, reason="AXARA_TEST_PG_URL not set")

WROTE = "defaults written to DB"


@pytest.fixture
def pg():
    """Migrated test database (emptied before and after) and a session factory."""
    from axara.community.database import migrate
    from axara.community.plugins.registry import Registry
    e = create_engine(PG_URL, pool_size=10)

    def wipe():
        """Drop everything."""
        with e.begin() as c:
            c.execute(text("DROP SCHEMA public CASCADE"))
            c.execute(text("CREATE SCHEMA public"))
    wipe()
    migrate.upgrade(PG_URL, Registry())
    yield sessionmaker(bind=e)
    e.dispose()
    wipe()


def _rows(S):
    """All platform_config rows for server_config."""
    with S() as db:
        return db.execute(text(
            "SELECT value FROM platform_config WHERE key = 'server_config'")).all()


def test_one_insert_wins_and_loser_loads_winner(pg):
    """The second insert of defaults is refused and reports that it lost."""
    from axara.community.api.routes import config as c
    with pg() as a, pg() as b:
        first = c._default_server_config()
        first["incident"]["deduplication_window_minutes"] = 15
        assert c._insert_default_config(a, first) is True
        assert c._insert_default_config(b, c._default_server_config()) is False
    rows = _rows(pg)
    assert len(rows) == 1
    assert rows[0][0]["incident"]["deduplication_window_minutes"] == 15


def test_concurrent_first_start_logs_once(pg, caplog):
    """Eight workers loading at once: one row, one 'defaults written', all in step."""
    from axara.community.api.routes import config as c
    caplog.set_level(logging.DEBUG, logger=c.logger.name)
    barrier = threading.Barrier(8)
    errors = []

    def worker():
        """One worker's start-up load."""
        try:
            with pg() as db:
                barrier.wait()
                c.load_server_config_from_db(db)
        except Exception as e:  # pragma: no cover - reported below
            errors.append(e)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert len(_rows(pg)) == 1
    assert sum(WROTE in r.getMessage() for r in caplog.records) == 1
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


def test_saved_settings_never_overwritten_by_defaults(pg):
    """A row that exists (an admin's saved settings) is loaded, not replaced."""
    from axara.community.api.routes import config as c
    saved = c._default_server_config()
    saved["retention"]["metrics_days"] = 180
    with pg() as db:
        c._persist_config_to_db(db, saved)
        assert c._insert_default_config(db, c._default_server_config()) is False
        c.load_server_config_from_db(db)
    assert c._server_config["retention"]["metrics_days"] == 180
    assert _rows(pg)[0][0]["retention"]["metrics_days"] == 180


def test_loser_path_loads_winner_row(pg, monkeypatch):
    """A worker whose read missed the row but whose insert lost loads the winner's values."""
    from axara.community.api.routes import config as c
    winner = c._default_server_config()
    winner["llm"]["timeout"] = 120
    with pg() as db:
        c._persist_config_to_db(db, winner)
    real_read = c._read_saved_config
    calls = {"n": 0}

    def first_read_misses(db):
        """Simulate the race: the first read happens before the winner's commit."""
        calls["n"] += 1
        return None if calls["n"] == 1 else real_read(db)

    monkeypatch.setattr(c, "_read_saved_config", first_read_misses)
    with pg() as db:
        c.load_server_config_from_db(db)
    assert c._server_config["llm"]["timeout"] == 120
    assert len(_rows(pg)) == 1


def test_settings_save_and_read_after_first_start(pg, monkeypatch):
    """Start-up, PUT /config/server, then GET /config/server and a restart keep the save."""
    from axara.community import database
    from axara.community.api.routes import config as c
    monkeypatch.setattr(database, "SessionLocal", pg)
    with pg() as db:
        c.load_server_config_from_db(db)
        c.update_server_config({"incident": {"deduplication_window_minutes": 25},
                                "_env_locked": ["x"]}, db=db, _admin=None)
    c._server_config = c._default_server_config()  # another worker's stale cache
    got = c.get_server_config()
    assert got["incident"]["deduplication_window_minutes"] == 25
    assert "_env_locked" in got
    with pg() as db:  # restart
        c.load_server_config_from_db(db)
    assert c._server_config["incident"]["deduplication_window_minutes"] == 25
    assert "_env_locked" not in _rows(pg)[0][0]
    assert len(_rows(pg)) == 1
