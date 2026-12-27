"""consent_sms_and_location: invitations, codes, alerts, the text queue, and location sharing off until chosen"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sms_codes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("purpose", sa.Text(), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("phone_e164", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_sms_codes_phone_e164"), "sms_codes", ["phone_e164"], unique=False)
    op.create_index("ix_sms_codes_subject", "sms_codes", ["subject_id", "created_at"], unique=False)
    op.create_table(
        "contact_invitations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("contact_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("phone_e164", sa.Text(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "open",
                "accepted",
                "declined",
                "unknown_person",
                "superseded",
                "expired",
                name="invitationstatus",
            ),
            nullable=False,
        ),
        sa.Column("terms_version", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reminded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("responded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["contact_id"], ["emergency_contacts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_contact_invitations_contact_id"), "contact_invitations", ["contact_id"], unique=False
    )
    op.create_index(op.f("ix_contact_invitations_user_id"), "contact_invitations", ["user_id"], unique=False)
    op.create_index(
        "ix_invitations_phone_created", "contact_invitations", ["phone_e164", "created_at"], unique=False
    )
    op.create_table(
        "alerts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("journey_id", sa.Uuid(), nullable=False),
        sa.Column("contact_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["contact_id"], ["emergency_contacts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["journey_id"], ["journeys.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_alerts_journey_id"), "alerts", ["journey_id"], unique=False)
    op.create_table(
        "sms_messages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("to_e164", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("contact_id", sa.Uuid(), nullable=True),
        sa.Column("journey_id", sa.Uuid(), nullable=True),
        sa.Column("alert_id", sa.Uuid(), nullable=True),
        sa.Column("invitation_id", sa.Uuid(), nullable=True),
        sa.Column("code_id", sa.Uuid(), nullable=True),
        sa.Column("dedupe_key", sa.Text(), nullable=False),
        sa.Column(
            "status",
            sa.Enum("queued", "sending", "sent", "delivered", "failed", "cancelled", name="smsstatus"),
            nullable=False,
        ),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("provider_sid", sa.Text(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["alert_id"], ["alerts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["code_id"], ["sms_codes.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["contact_id"], ["emergency_contacts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["invitation_id"], ["contact_invitations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["journey_id"], ["journeys.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dedupe_key"),
    )
    op.create_index(op.f("ix_sms_messages_contact_id"), "sms_messages", ["contact_id"], unique=False)
    op.create_index(
        "ix_sms_unsent",
        "sms_messages",
        ["next_attempt_at"],
        unique=False,
        postgresql_where=sa.text("status IN ('queued', 'sending')"),
    )
    # Contacts already saved get the starting choices; the defaults are only for them.
    offered = """'{"calls": true, "journey": true, "location": false}'::jsonb"""
    for name, value in (("traveller_permissions", offered), ("contact_permissions", "'{}'::jsonb")):
        op.add_column(
            "emergency_contacts",
            sa.Column(name, postgresql.JSONB(), nullable=False, server_default=sa.text(value)),
        )
        op.alter_column("emergency_contacts", name, server_default=None)
    # Sharing was on by default but nothing was ever collected, so nobody has really chosen it yet.
    op.execute("UPDATE journey_defaults SET share_location = false")
    op.execute("UPDATE users SET location_sharing_default = 'off'")


def downgrade() -> None:
    op.drop_column("emergency_contacts", "contact_permissions")
    op.drop_column("emergency_contacts", "traveller_permissions")
    op.drop_index(
        "ix_sms_unsent",
        table_name="sms_messages",
        postgresql_where=sa.text("status IN ('queued', 'sending')"),
    )
    op.drop_index(op.f("ix_sms_messages_contact_id"), table_name="sms_messages")
    op.drop_table("sms_messages")
    op.drop_index(op.f("ix_alerts_journey_id"), table_name="alerts")
    op.drop_table("alerts")
    op.drop_index("ix_invitations_phone_created", table_name="contact_invitations")
    op.drop_index(op.f("ix_contact_invitations_user_id"), table_name="contact_invitations")
    op.drop_index(op.f("ix_contact_invitations_contact_id"), table_name="contact_invitations")
    op.drop_table("contact_invitations")
    op.drop_index("ix_sms_codes_subject", table_name="sms_codes")
    op.drop_index(op.f("ix_sms_codes_phone_e164"), table_name="sms_codes")
    op.drop_table("sms_codes")
    op.execute("DROP TYPE smsstatus")
    op.execute("DROP TYPE invitationstatus")
