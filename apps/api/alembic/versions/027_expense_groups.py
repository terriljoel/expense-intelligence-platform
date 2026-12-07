"""Expense groups: trips, events and shared costs across households."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = "027_expense_groups"
down_revision: str | None = "026_household_links"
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
_AUDIT_TYPES_NO_SUBJECT_BEFORE = (
    "'guest_added', 'guest_renamed', 'guest_removed', "
    "'link_requested', 'link_accepted', 'link_declined', "
    "'link_cancelled', 'link_unlinked'"
)
_AUDIT_TYPES_GROUP = (
    "'group_created', 'group_updated', 'group_person_added', "
    "'group_person_removed', 'group_closed', 'group_reopened', 'group_deleted'"
)

UUID = postgresql.UUID(as_uuid=True)


def _replace_check(table: str, name: str, condition: str) -> None:
    op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, condition)


def _audit_checks(with_groups: bool) -> None:
    no_subject = _AUDIT_TYPES_NO_SUBJECT_BEFORE
    if with_groups:
        no_subject = f"{no_subject}, {_AUDIT_TYPES_GROUP}"
    _replace_check(
        "audit_events",
        "audit_events_type_valid",
        f"event_type IN ({_AUDIT_TYPES_BEFORE}, {no_subject})",
    )
    # Group events belong to the household, not to a receipt.
    _replace_check(
        "audit_events",
        "audit_events_subject_present",
        "receipt_id IS NOT NULL OR settlement_id IS NOT NULL "
        f"OR event_type IN ({no_subject})",
    )


def upgrade() -> None:
    _audit_checks(with_groups=True)
    op.create_table(
        "expense_groups",
        sa.Column(
            "id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column(
            "household_id",
            UUID,
            sa.ForeignKey("households.id", name="expense_groups_household_fk"),
            nullable=False,
        ),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False, server_default="trip"),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("starts_on", sa.Date()),
        sa.Column("ends_on", sa.Date()),
        sa.Column("status", sa.Text(), nullable=False, server_default="open"),
        sa.Column("manager_user_id", UUID, nullable=False),
        sa.Column("created_by_user_id", UUID, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["household_id", "manager_user_id"],
            ["household_members.household_id", "household_members.user_id"],
            name="expense_groups_manager_member_fk",
        ),
        sa.ForeignKeyConstraint(
            ["household_id", "created_by_user_id"],
            ["household_members.household_id", "household_members.user_id"],
            name="expense_groups_creator_member_fk",
        ),
        sa.UniqueConstraint(
            "id", "household_id", name="expense_groups_id_household_unique"
        ),
        sa.CheckConstraint("btrim(name) <> ''", name="expense_groups_name_not_blank"),
        sa.CheckConstraint(
            "kind IN ('trip', 'event', 'flat', 'other')",
            name="expense_groups_kind_valid",
        ),
        sa.CheckConstraint(
            "currency ~ '^[A-Z]{3}$'", name="expense_groups_currency_valid"
        ),
        sa.CheckConstraint(
            "status IN ('open', 'closed')", name="expense_groups_status_valid"
        ),
        sa.CheckConstraint(
            "starts_on IS NULL OR ends_on IS NULL OR ends_on >= starts_on",
            name="expense_groups_dates_ordered",
        ),
    )
    op.create_index("expense_groups_household_idx", "expense_groups", ["household_id"])
    op.create_table(
        "expense_group_people",
        sa.Column("group_id", UUID, primary_key=True),
        sa.Column("household_id", UUID, nullable=False),
        sa.Column("user_id", UUID, primary_key=True),
        # GR15: where this person's shares of the group's bills count by default.
        sa.Column(
            "share_household_id",
            UUID,
            sa.ForeignKey("households.id", name="expense_group_people_share_fk"),
        ),
        sa.Column(
            "added_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["group_id", "household_id"],
            ["expense_groups.id", "expense_groups.household_id"],
            name="expense_group_people_group_fk",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["household_id", "user_id"],
            ["household_members.household_id", "household_members.user_id"],
            name="expense_group_people_member_fk",
        ),
    )
    op.create_index(
        "expense_group_people_user_idx", "expense_group_people", ["user_id"]
    )
    op.add_column(
        "receipts",
        sa.Column(
            "group_id",
            UUID,
            sa.ForeignKey(
                "expense_groups.id", name="receipts_group_fk", ondelete="SET NULL"
            ),
        ),
    )
    op.create_index(
        "receipts_group_idx",
        "receipts",
        ["group_id"],
        postgresql_where=sa.text("group_id IS NOT NULL"),
    )
    op.add_column(
        "settlements",
        sa.Column(
            "group_id",
            UUID,
            sa.ForeignKey("expense_groups.id", name="settlements_group_fk"),
        ),
    )
    op.create_index(
        "settlements_group_idx",
        "settlements",
        ["group_id"],
        postgresql_where=sa.text("group_id IS NOT NULL"),
    )
    op.create_table(
        "receipt_share_households",
        sa.Column(
            "receipt_id",
            UUID,
            sa.ForeignKey(
                "receipts.id",
                name="receipt_share_households_receipt_fk",
                ondelete="CASCADE",
            ),
            primary_key=True,
        ),
        sa.Column("user_id", UUID, primary_key=True),
        sa.Column("household_id", UUID, nullable=False),
        sa.ForeignKeyConstraint(
            ["household_id", "user_id"],
            ["household_members.household_id", "household_members.user_id"],
            name="receipt_share_households_member_fk",
        ),
    )


def downgrade() -> None:
    op.drop_table("receipt_share_households")
    op.drop_index("settlements_group_idx", table_name="settlements")
    op.drop_column("settlements", "group_id")
    op.drop_index("receipts_group_idx", table_name="receipts")
    op.drop_column("receipts", "group_id")
    op.drop_table("expense_group_people")
    op.drop_table("expense_groups")
    # audit_events is append-only; the trigger allows a flagged purge.
    op.execute("SET LOCAL app.allow_audit_purge = 'on'")
    op.execute(f"DELETE FROM audit_events WHERE event_type IN ({_AUDIT_TYPES_GROUP})")
    _audit_checks(with_groups=False)
