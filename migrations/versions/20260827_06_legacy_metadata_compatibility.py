"""Preserve compatibility with databases created by legacy desktop builds.

Revision ID: 20260827_06
Revises: 20260811_05
Create Date: 2026-08-27

Some distributed desktop builds stamped this revision after adding optional
interview metadata columns.  Current releases do not depend on those columns,
but Alembic still needs the revision in its graph to upgrade those databases.
The migration is intentionally non-destructive so existing user data and any
legacy columns remain untouched.
"""

from collections.abc import Sequence

revision: str = "20260827_06"
down_revision: str | None = "20260811_05"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
