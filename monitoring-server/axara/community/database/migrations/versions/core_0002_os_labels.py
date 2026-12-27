# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""OS names in display form.

Revision ID: core_0002_os_labels
Revises: core_base_community
Create Date: 2026-12-28

Agents now report servers.os_type as "Linux", "Windows" or "MacOS" (common.os_names.os_label)
and the server stores that form. Rows registered earlier hold "linux", "windows" or "darwin";
this rewrites them to the same form. Data only: no schema change.
"""
from typing import Sequence, Union

from alembic import op

revision: str = 'core_0002_os_labels'
down_revision: Union[str, None] = 'core_base_community'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Rewrite lower-case OS names to Linux / Windows / MacOS."""
    op.execute("UPDATE servers SET os_type = 'Linux' WHERE lower(os_type) = 'linux' AND os_type <> 'Linux'")
    op.execute("UPDATE servers SET os_type = 'Windows' "
               "WHERE lower(os_type) = 'windows' AND os_type <> 'Windows'")
    op.execute("UPDATE servers SET os_type = 'MacOS' "
               "WHERE lower(os_type) IN ('darwin', 'macos') AND os_type <> 'MacOS'")


def downgrade() -> None:
    """Back to the lower-case names agents sent before 28 Dec 2026."""
    op.execute("UPDATE servers SET os_type = 'linux' WHERE os_type = 'Linux'")
    op.execute("UPDATE servers SET os_type = 'windows' WHERE os_type = 'Windows'")
    op.execute("UPDATE servers SET os_type = 'darwin' WHERE os_type = 'MacOS'")
