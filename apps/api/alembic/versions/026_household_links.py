"""Household links: split expenses with people of another household."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = "026_household_links"
down_revision: str | None = "025_guest_members"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_AUDIT_TYPES_BEFORE = (
    "'receipt_created', 'receipt_updated', "
    "'item_added', 'item_updated', 'item_removed', "
    "'payment_added', 'payment_updated', 'payment_removed', "
    "'receipt_approved', 'receipt_voided', "
    "'item_split_set', 'item_split_cleared', 'bill_split_set', 'bill_split_cleared', "
    "'settlement_created', 'settlement_deleted'"
)
_AUDIT_TYPES_GUEST = "'guest_added', 'guest_renamed', 'guest_removed'"
_AUDIT_TYPES_LINK = (
    "'link_requested', 'link_accepted', 'link_declined', "
    "'link_cancelled', 'link_unlinked'"
)


def _replace_check(table: str, name: str, condition: str) -> None:
    op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, condition)


def upgrade() -> None:
    _replace_check(
        "household_members",
        "household_members_role_valid",
        "role IN ('owner', 'member', 'guest', 'linked')",
    )
    _replace_check(
        "audit_events",
        "audit_events_type_valid",
        f"event_type IN ({_AUDIT_TYPES_BEFORE}, {_AUDIT_TYPES_GUEST}, "
        f"{_AUDIT_TYPES_LINK})",
    )
    # Guest and link events belong to the household, not to a receipt.
    _replace_check(
        "audit_events",
        "audit_events_subject_present",
        "receipt_id IS NOT NULL OR settlement_id IS NOT NULL "
        f"OR event_type IN ({_AUDIT_TYPES_GUEST}, {_AUDIT_TYPES_LINK})",
    )
    op.create_table(
        "household_links",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "requester_household_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("households.id", name="household_links_requester_fk"),
            nullable=False,
        ),
        sa.Column(
            "requested_by_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", name="household_links_requested_by_fk"),
            nullable=False,
        ),
        sa.Column("invited_email", sa.Text(), nullable=False),
        sa.Column(
            "target_household_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("households.id", name="household_links_target_fk"),
        ),
        sa.Column("status", sa.Text(), nullable=False, server_default="pending"),
        sa.Column(
            "responded_by_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", name="household_links_responded_by_fk"),
        ),
        sa.Column("responded_at", sa.DateTime(timezone=True)),
        sa.Column(
            "unlinked_by_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", name="household_links_unlinked_by_fk"),
        ),
        sa.Column("unlinked_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'declined', 'cancelled', 'unlinked')",
            name="household_links_status_valid",
        ),
        sa.CheckConstraint(
            "invited_email = lower(btrim(invited_email)) AND invited_email <> ''",
            name="household_links_email_normalized",
        ),
        sa.CheckConstraint(
            "target_household_id IS NULL "
            "OR target_household_id <> requester_household_id",
            name="household_links_not_self",
        ),
        sa.CheckConstraint(
            "(status IN ('accepted', 'unlinked')) = (target_household_id IS NOT NULL)",
            name="household_links_target_when_linked",
        ),
    )
    op.create_index(
        "household_links_one_pending",
        "household_links",
        ["requester_household_id", "invited_email"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.execute(
        "CREATE UNIQUE INDEX household_links_one_active_pair ON household_links "
        "(LEAST(requester_household_id, target_household_id), "
        "GREATEST(requester_household_id, target_household_id)) "
        "WHERE status = 'accepted'"
    )
    op.create_index(
        "household_links_target_idx", "household_links", ["target_household_id"]
    )


def downgrade() -> None:
    op.drop_table("household_links")
    # audit_events is append-only; the trigger allows a flagged purge.
    op.execute("SET LOCAL app.allow_audit_purge = 'on'")
    op.execute(f"DELETE FROM audit_events WHERE event_type IN ({_AUDIT_TYPES_LINK})")
    _replace_check(
        "audit_events",
        "audit_events_subject_present",
        "receipt_id IS NOT NULL OR settlement_id IS NOT NULL "
        f"OR event_type IN ({_AUDIT_TYPES_GUEST})",
    )
    _replace_check(
        "audit_events",
        "audit_events_type_valid",
        f"event_type IN ({_AUDIT_TYPES_BEFORE}, {_AUDIT_TYPES_GUEST})",
    )
    # Linked people keep their splits and settle-ups as former guests: no
    # login is possible through a guest membership either.
    op.execute(
        "UPDATE household_members SET role = 'guest', is_active = false "
        "WHERE role = 'linked'"
    )
    _replace_check(
        "household_members",
        "household_members_role_valid",
        "role IN ('owner', 'member', 'guest')",
    )
