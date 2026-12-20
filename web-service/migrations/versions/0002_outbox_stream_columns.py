"""outbox_stream_columns"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("outbox_events", sa.Column("check_in_id", sa.Uuid(), nullable=True))
    op.add_column("outbox_events", sa.Column("attempt", sa.Integer(), nullable=True))
    op.create_index(
        "ix_outbox_undelivered",
        "outbox_events",
        ["id"],
        unique=False,
        postgresql_where=sa.text("delivered_at IS NULL"),
    )
    op.create_index(
        "uq_outbox_checkin_due",
        "outbox_events",
        ["check_in_id", "attempt"],
        unique=True,
        postgresql_where=sa.text("topic = 'checkin.due'"),
    )
    op.create_foreign_key(
        "outbox_events_check_in_id_fkey",
        "outbox_events",
        "check_ins",
        ["check_in_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    op.drop_constraint("outbox_events_check_in_id_fkey", "outbox_events", type_="foreignkey")
    op.drop_index(
        "uq_outbox_checkin_due", table_name="outbox_events", postgresql_where=sa.text("topic = 'checkin.due'")
    )
    op.drop_index(
        "ix_outbox_undelivered", table_name="outbox_events", postgresql_where=sa.text("delivered_at IS NULL")
    )
    op.drop_column("outbox_events", "attempt")
    op.drop_column("outbox_events", "check_in_id")
