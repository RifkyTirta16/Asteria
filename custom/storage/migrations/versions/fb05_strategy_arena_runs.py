"""Add M5 Strategy Arena persisted runs table (`arena_runs`).

Revision ID: fb05
Revises: fb04
Create Date: 2026-12-28 01:05:00
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "fb05"
down_revision: Union[str, None] = "fb04"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "arena_runs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=24), server_default=sa.text("'completed'"), nullable=False),
        sa.Column("symbols_json", sa.JSON(), nullable=False),
        sa.Column("profiles_json", sa.JSON(), nullable=False),
        sa.Column("dataset_hash", sa.String(length=64), nullable=False),
        sa.Column("assumptions_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("incomplete", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("manifest_json", sa.JSON(), nullable=False),
        sa.Column("result_json", sa.JSON(), nullable=False),
        sa.Column("dataset_json", sa.JSON(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_arena_runs_run_id"), "arena_runs", ["run_id"], unique=True)
    op.create_index(op.f("ix_arena_runs_user_id"), "arena_runs", ["user_id"], unique=False)
    op.create_index(op.f("ix_arena_runs_dataset_hash"), "arena_runs", ["dataset_hash"], unique=False)
    op.create_index(
        op.f("ix_arena_runs_assumptions_fingerprint"),
        "arena_runs",
        ["assumptions_fingerprint"],
        unique=False,
    )
    op.create_index(op.f("ix_arena_runs_created_at"), "arena_runs", ["created_at"], unique=False)
    op.create_index("ix_arena_runs_user_created", "arena_runs", ["user_id", "created_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_arena_runs_user_created", table_name="arena_runs")
    op.drop_index(op.f("ix_arena_runs_created_at"), table_name="arena_runs")
    op.drop_index(op.f("ix_arena_runs_assumptions_fingerprint"), table_name="arena_runs")
    op.drop_index(op.f("ix_arena_runs_dataset_hash"), table_name="arena_runs")
    op.drop_index(op.f("ix_arena_runs_user_id"), table_name="arena_runs")
    op.drop_index(op.f("ix_arena_runs_run_id"), table_name="arena_runs")
    op.drop_table("arena_runs")
