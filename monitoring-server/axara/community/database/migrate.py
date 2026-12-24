# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Apply the database migrations of the core and of every installed plugin.

The schema is one Alembic history with branches: the core branch (label `core`, in
database/migrations/versions) and one branch per plugin that has its own tables, each depending on the core baseline. Plain `alembic upgrade head`
only knows the core folder, so the server runs migrations through this module
(`python manage.py migrate`), which adds the folders plugins register
(Registry.add_migration_dir) and upgrades every branch head.

A database created before v3.2 carries a revision of the old single chain. v3.2 starts
from a fresh baseline with no upgrade path, so such a database is refused with a clear
message instead of failing halfway through a migration.

The server also checks the schema when it starts (ensure_schema): a database with every
revision applied is left alone; a new database, or one missing revisions, gets only the
missing ones, applied by one worker under a PostgreSQL advisory lock while the others wait.
A server never runs against an out-of-date schema. AXARA_AUTO_MIGRATE=0 turns the automatic
step off: the server then refuses to start and names the command to run.
"""
import logging
import os
from pathlib import Path
from typing import List, Optional

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text

import axara.community

logger = logging.getLogger(__name__)

# Located from the package's __init__.py, which stays a plain source file in every build. This
# module's own __file__ is not usable: in a compiled image (Nuitka) it is reported below the
# compiled package, e.g. /app/axara/community/axara/community/database/migrate.py.
MIGRATIONS = Path(axara.community.__file__).resolve().parent / "database" / "migrations"
CORE_VERSIONS = MIGRATIONS / "versions"

# Revisions of the pre-v3.2 migration chain (removed at the v3.2 baseline).
LEGACY_REVISIONS = frozenset({
    "f746779f978d", "a1b2c3d4e5f6", "b2c3d4e5f6a7", "c3d4e5f6a7b8", "d4e5f6a7b8c9",
    "e5f6a7b8c9d0", "f6a7b8c9d0e1", "a7b8c9d0e1f2", "b8c9d0e1f2a3", "c9d0e1f2a3b4",
    "d0e1f2a3b4c5", "e1f2a3b4c5d6",
})

# Revisions of the v3.2 chain, replaced on 25 Dec 2026 by the single baselines
# core_base_community and core_base_enterprise (same schema, new revision IDs).
SUPERSEDED_REVISIONS = frozenset({
    "v32_core_base", "v34_core_failures",
    "v32_ent_base", "v33_ent_sre", "v34_ent_null_thresholds", "v35_ent_dca_changes",
})


# PostgreSQL advisory lock key for start-up migrations (one worker migrates, the rest wait).
MIGRATION_LOCK_KEY = 0x4158_4D47


class LegacySchemaError(RuntimeError):
    """The database was created by an earlier build whose migration history is gone (before
    v3.2, or the v3.2 chain replaced by the baselines) and cannot be upgraded."""


class PendingMigrationsError(RuntimeError):
    """The database is missing revisions and automatic migration is turned off."""


def database_url() -> str:
    """The database URL from the environment.

    Returns:
        DATABASE_URL.

    Raises:
        RuntimeError: when DATABASE_URL is not set.
    """
    url = os.getenv("DATABASE_URL", "").strip()
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    return url


def version_dirs(registry=None) -> List[Path]:
    """Migration folders: the core folder, then each plugin's.

    Args:
        registry: Plugin registry; the server's registry when None.

    Returns:
        Folder paths.
    """
    if registry is None:
        from axara.community.plugins.loader import get_registry
        registry = get_registry()
    return [CORE_VERSIONS, *registry.migration_dirs()]


def alembic_config(url: Optional[str] = None, registry=None) -> Config:
    """An Alembic configuration covering the core and every plugin branch.

    Args:
        url: Database URL; DATABASE_URL when None.
        registry: Plugin registry; the server's registry when None.

    Returns:
        The configuration (no alembic.ini needed).

    Raises:
        RuntimeError: when no database URL is available.
    """
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    cfg.set_main_option("version_path_separator", "os")
    cfg.set_main_option("version_locations", os.pathsep.join(str(d) for d in version_dirs(registry)))
    # ConfigParser interpolation: a literal % (e.g. in a URL-encoded password) must be doubled.
    cfg.set_main_option("sqlalchemy.url", (url or database_url()).replace("%", "%%"))
    return cfg


def stored_revisions(url: str) -> List[str]:
    """Revisions recorded in the database's alembic_version table.

    Args:
        url: Database URL.

    Returns:
        Revision ids (empty for a new database).
    """
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            if not inspect(conn).has_table("alembic_version"):
                return []
            return [r[0] for r in conn.execute(text("SELECT version_num FROM alembic_version"))]
    finally:
        engine.dispose()


def check_not_legacy(url: str) -> None:
    """Refuse a database whose revisions this build no longer has: created before v3.2, or by
    a build from before the migrations were replaced by the single baselines.

    Args:
        url: Database URL.

    Raises:
        LegacySchemaError: when the database is at such a revision.
    """
    stored = set(stored_revisions(url))
    old = sorted(stored & LEGACY_REVISIONS)
    if old:
        raise LegacySchemaError(
            f"This database was created by Axara AIOps before v3.2 (revision {', '.join(old)}). "
            "v3.2 starts from a new database schema and cannot upgrade it. Back up what you need, "
            "then install into a new, empty database.")
    old = sorted(stored & SUPERSEDED_REVISIONS)
    if old:
        raise LegacySchemaError(
            f"This database was created by an earlier Axara AIOps build (revision {', '.join(old)}), "
            "whose database migrations have since been replaced by a single baseline. It cannot be "
            "upgraded. Back up what you need, then install into a new, empty database.")


def upgrade(url: Optional[str] = None, registry=None) -> None:
    """Bring the database to the latest revision of every branch.

    Args:
        url: Database URL; DATABASE_URL when None.
        registry: Plugin registry; the server's registry when None.

    Raises:
        LegacySchemaError: when the database predates v3.2.
        RuntimeError: when no database URL is available.
    """
    url = url or database_url()
    check_not_legacy(url)
    cfg = alembic_config(url, registry)
    logger.info("migrating: %s", cfg.get_main_option("version_locations"))
    command.upgrade(cfg, "heads")


def pending_revisions(url: str, registry=None) -> List[str]:
    """Revisions of the core and plugin branches not yet applied to the database.

    Args:
        url: Database URL.
        registry: Plugin registry; the server's registry when None.

    Returns:
        Revision ids, oldest first (every revision for a new database; empty when current).
    """
    script = ScriptDirectory.from_config(alembic_config(url, registry))
    current = tuple(stored_revisions(url))
    applied = {r.revision for r in script.iterate_revisions(current, "base")} if current else set()
    return [r.revision for r in reversed(list(script.walk_revisions())) if r.revision not in applied]


def _auto_migrate() -> bool:
    """Whether start-up may apply missing migrations (AXARA_AUTO_MIGRATE, default on).

    Returns:
        False only for 0, false, no or off.
    """
    return os.getenv("AXARA_AUTO_MIGRATE", "1").strip().lower() not in ("0", "false", "no", "off")


def ensure_schema(url: Optional[str] = None, registry=None, auto: Optional[bool] = None) -> List[str]:
    """Make sure the database schema is current before the server serves requests.

    Leaves a current database alone. Otherwise takes a PostgreSQL advisory lock (workers
    starting together wait for each other), checks again and applies only what is still
    missing. Other databases than PostgreSQL (development and tests) are not checked.

    Args:
        url: Database URL; DATABASE_URL when None.
        registry: Plugin registry; the server's registry when None.
        auto: Apply missing migrations; AXARA_AUTO_MIGRATE when None.

    Returns:
        The revisions this call applied (empty when the schema was current).

    Raises:
        LegacySchemaError: when the database predates v3.2.
        PendingMigrationsError: when revisions are missing and automatic migration is off.
        Exception: when a migration fails (the server must not start).
    """
    url = url or database_url()
    if not url.startswith("postgresql"):
        logger.debug("schema check skipped for a non-PostgreSQL database")
        return []
    check_not_legacy(url)
    missing = pending_revisions(url, registry)
    if not missing:
        logger.info("Database schema is up to date.")
        return []
    if not (_auto_migrate() if auto is None else auto):
        raise PendingMigrationsError(
            f"The database is missing {len(missing)} migration(s) ({', '.join(missing)}) and "
            "AXARA_AUTO_MIGRATE is off. Run: docker compose run --rm monitoring-server "
            "python manage.py migrate")
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT pg_advisory_lock(:k)"), {"k": MIGRATION_LOCK_KEY})
            conn.commit()
            try:
                missing = pending_revisions(url, registry)    # another worker may have done it
                if missing:
                    logger.warning("Database schema: applying %d missing migration(s): %s",
                                   len(missing), ", ".join(missing))
                    upgrade(url, registry)
                    logger.info("Database schema is up to date.")
                return missing
            finally:
                conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": MIGRATION_LOCK_KEY})
                conn.commit()
    finally:
        engine.dispose()


def main() -> int:
    """`python manage.py migrate` entry point.

    Returns:
        0 on success, 1 when the database is refused or a migration fails.
    """
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        upgrade()
    except LegacySchemaError as e:
        print(f"ERROR: {e}")
        return 1
    except Exception as e:
        print(f"ERROR: migration failed: {e}")
        return 1
    print("Database schema is up to date.")
    return 0
