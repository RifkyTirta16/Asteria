"""M8 verified private Telegram links and durable poll cursors."""

import sqlalchemy as sa
from alembic import op

revision = "fb07"
down_revision = "fb06"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "telegram_pollers",
        sa.Column("bot_id", sa.String(24), primary_key=True),
        sa.Column("username", sa.String(32), nullable=False),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("next_update", sa.BigInteger(), nullable=False),
    )
    op.create_table(
        "telegram_links",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("bot_id", sa.String(24), sa.ForeignKey("telegram_pollers.bot_id"), nullable=False),
        sa.Column("start_digest", sa.String(64), unique=True),
        sa.Column("code_digest", sa.String(64)),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("chat_digest", sa.String(64), unique=True),
        sa.Column("chat_ciphertext", sa.Text()),
        sa.Column("encrypted_dek", sa.Text()),
        sa.Column("linked_at", sa.DateTime(timezone=True)),
        sa.Column("notifications", sa.Boolean(), nullable=False),
        sa.Column("last_status_at", sa.DateTime(timezone=True)),
        sa.Column("last_notice_at", sa.DateTime(timezone=True)),
        sa.Column("last_signature", sa.String(128)),
        sa.Column("delivery_failed", sa.Boolean(), nullable=False),
    )
    op.create_index("ix_telegram_links_bot_id", "telegram_links", ["bot_id"])


def downgrade() -> None:
    op.drop_table("telegram_links")
    op.drop_table("telegram_pollers")
