"""Store reproducible Gemini evaluation experiments.

Revision ID: 20261216_05
Revises: 20260827_06
Create Date: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261216_05"
down_revision: str | None = "20260827_06"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "evaluation_experiments" not in inspector.get_table_names():
        op.create_table(
            "evaluation_experiments",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("public_id", sa.String(length=36), nullable=False),
            sa.Column("model_name", sa.String(length=100), nullable=False),
            sa.Column("parameters_json", sa.Text(), nullable=False),
            sa.Column("case_count", sa.Integer(), nullable=False),
            sa.Column("completed_count", sa.Integer(), nullable=False),
            sa.Column("exact_match_rate", sa.Float(), nullable=True),
            sa.Column("within_one_rate", sa.Float(), nullable=True),
            sa.Column("mean_absolute_error", sa.Float(), nullable=True),
            sa.Column("total_latency_ms", sa.Integer(), nullable=False),
            sa.Column("estimated_savings_rub", sa.Float(), nullable=True),
            sa.Column("status", sa.String(length=20), nullable=False),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("public_id"),
        )
        op.create_index(
            "ix_evaluation_experiments_public_id",
            "evaluation_experiments",
            ["public_id"],
            unique=True,
        )
    inspector = sa.inspect(op.get_bind())
    if "evaluation_cases" not in inspector.get_table_names():
        op.create_table(
            "evaluation_cases",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("experiment_id", sa.Integer(), nullable=False),
            sa.Column("position", sa.Integer(), nullable=False),
            sa.Column("title", sa.String(length=200), nullable=False),
            sa.Column("role", sa.String(length=200), nullable=False),
            sa.Column("interview_question", sa.Text(), nullable=False),
            sa.Column("answer", sa.Text(), nullable=False),
            sa.Column("expected_score", sa.Integer(), nullable=False),
            sa.Column("actual_score", sa.Integer(), nullable=True),
            sa.Column("summary", sa.Text(), nullable=True),
            sa.Column("latency_ms", sa.Integer(), nullable=True),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.ForeignKeyConstraint(
                ["experiment_id"], ["evaluation_experiments.id"], ondelete="CASCADE"
            ),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(
            "ix_evaluation_cases_experiment_id",
            "evaluation_cases",
            ["experiment_id"],
            unique=False,
        )


def downgrade() -> None:
    op.drop_index("ix_evaluation_cases_experiment_id", table_name="evaluation_cases")
    op.drop_table("evaluation_cases")
    op.drop_index(
        "ix_evaluation_experiments_public_id", table_name="evaluation_experiments"
    )
    op.drop_table("evaluation_experiments")
