# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Incidents: failure count and last failure time (deduplication).

Revision ID: v34_core_failures
Revises: v32_core_base

A monitor that keeps failing while its incident is open updates that incident instead of
opening another: failure_count counts the failures it covers, last_failure_at is the latest.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = 'v34_core_failures'
down_revision: Union[str, None] = 'v32_core_base'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add the two columns; existing incidents count one failure, at their creation time."""
    op.add_column('incidents', sa.Column('failure_count', sa.Integer(), nullable=False, server_default='1'))
    op.add_column('incidents', sa.Column('last_failure_at', sa.DateTime(timezone=True), nullable=True))
    op.execute("UPDATE incidents SET last_failure_at = created_at WHERE last_failure_at IS NULL")


def downgrade() -> None:
    """Remove the two columns."""
    op.drop_column('incidents', 'last_failure_at')
    op.drop_column('incidents', 'failure_count')
