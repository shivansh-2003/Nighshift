"""refresh_reuse_and_rate_limits"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "rate_limit_hits",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("hit_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_rate_limit_key_hit", "rate_limit_hits", ["key", "hit_at"], unique=False)
    op.add_column("auth_sessions", sa.Column("previous_refresh_hash", sa.Text(), nullable=True))
    op.create_index(
        op.f("ix_auth_sessions_previous_refresh_hash"),
        "auth_sessions",
        ["previous_refresh_hash"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_auth_sessions_previous_refresh_hash"), table_name="auth_sessions")
    op.drop_column("auth_sessions", "previous_refresh_hash")
    op.drop_index("ix_rate_limit_key_hit", table_name="rate_limit_hits")
    op.drop_table("rate_limit_hits")
