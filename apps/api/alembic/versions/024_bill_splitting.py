"""Bill splitting: line and whole-bill splits, per-member shares, settle-ups."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "024_bill_splitting"
down_revision: str | None = "023_login_failures"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _uuid_pk() -> sa.Column:
    return sa.Column(
        "id",
        postgresql.UUID(as_uuid=True),
        primary_key=True,
        server_default=sa.text("gen_random_uuid()"),
    )


def _created_at() -> sa.Column:
    return sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
    )


_AUDIT_TYPES_BEFORE = (
    "'receipt_created', 'receipt_updated', "
    "'item_added', 'item_updated', 'item_removed', "
    "'payment_added', 'payment_updated', 'payment_removed', "
    "'receipt_approved', 'receipt_voided'"
)
_AUDIT_TYPES_SPLIT = (
    "'item_split_set', 'item_split_cleared', 'bill_split_set', 'bill_split_cleared', "
    "'settlement_created', 'settlement_deleted'"
)


def _set_audit_types(types: str) -> None:
    op.drop_constraint("audit_events_type_valid", "audit_events", type_="check")
    op.create_check_constraint(
        "audit_events_type_valid", "audit_events", f"event_type IN ({types})"
    )


def upgrade() -> None:
    _set_audit_types(f"{_AUDIT_TYPES_BEFORE}, {_AUDIT_TYPES_SPLIT}")
    # Settle-up events belong to a settlement, not a receipt. No FK: the
    # event must outlive a deleted settlement.
    op.alter_column("audit_events", "receipt_id", nullable=True)
    op.add_column(
        "audit_events",
        sa.Column("settlement_id", postgresql.UUID(as_uuid=True)),
    )
    op.create_check_constraint(
        "audit_events_subject_present",
        "audit_events",
        "receipt_id IS NOT NULL OR settlement_id IS NOT NULL",
    )
    op.add_column("receipt_items", sa.Column("split_type", sa.Text()))
    op.create_check_constraint(
        "receipt_items_split_type_valid",
        "receipt_items",
        "split_type IS NULL OR split_type IN ('equal', 'percentage', 'fixed', 'bill')",
    )
    op.add_column("receipts", sa.Column("split_type", sa.Text()))
    op.create_check_constraint(
        "receipts_split_type_valid",
        "receipts",
        "split_type IS NULL OR split_type IN ('equal', 'percentage', 'fixed')",
    )
    op.create_table(
        "receipt_bill_splits",
        _uuid_pk(),
        sa.Column("household_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("receipt_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("input_value", sa.Numeric(14, 2)),
        _created_at(),
        sa.UniqueConstraint(
            "receipt_id", "user_id", name="receipt_bill_splits_user_unique"
        ),
        sa.ForeignKeyConstraint(
            ["receipt_id", "household_id"],
            ["receipts.id", "receipts.household_id"],
            name="receipt_bill_splits_receipt_scope_fk",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["household_id", "user_id"],
            ["household_members.household_id", "household_members.user_id"],
            name="receipt_bill_splits_member_fk",
        ),
    )

    op.create_table(
        "receipt_item_shares",
        _uuid_pk(),
        sa.Column("household_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("receipt_item_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("input_value", sa.Numeric(14, 2)),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        _created_at(),
        sa.UniqueConstraint(
            "receipt_item_id", "user_id", name="receipt_item_shares_user_unique"
        ),
        sa.ForeignKeyConstraint(
            ["receipt_item_id", "household_id"],
            ["receipt_items.id", "receipt_items.household_id"],
            name="receipt_item_shares_item_scope_fk",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["household_id", "user_id"],
            ["household_members.household_id", "household_members.user_id"],
            name="receipt_item_shares_member_fk",
        ),
    )
    op.create_index(
        "receipt_item_shares_household_user_idx",
        "receipt_item_shares",
        ["household_id", "user_id"],
    )

    op.create_table(
        "settlements",
        _uuid_pk(),
        sa.Column(
            "household_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("households.id", name="settlements_household_fk"),
            nullable=False,
        ),
        sa.Column("from_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("to_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("settled_on", sa.Date(), nullable=False),
        sa.Column("note", sa.Text()),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        _created_at(),
        sa.ForeignKeyConstraint(
            ["household_id", "from_user_id"],
            ["household_members.household_id", "household_members.user_id"],
            name="settlements_from_member_fk",
        ),
        sa.ForeignKeyConstraint(
            ["household_id", "to_user_id"],
            ["household_members.household_id", "household_members.user_id"],
            name="settlements_to_member_fk",
        ),
        sa.ForeignKeyConstraint(
            ["household_id", "created_by_user_id"],
            ["household_members.household_id", "household_members.user_id"],
            name="settlements_creator_member_fk",
        ),
        sa.CheckConstraint(
            "from_user_id <> to_user_id", name="settlements_parties_differ"
        ),
        sa.CheckConstraint("amount > 0", name="settlements_amount_positive"),
        sa.CheckConstraint(
            "currency ~ '^[A-Z]{3}$'", name="settlements_currency_valid"
        ),
    )
    op.create_index(
        "settlements_household_settled_on_idx",
        "settlements",
        ["household_id", sa.text("settled_on DESC")],
    )


def downgrade() -> None:
    # audit_events is append-only; the trigger allows a flagged purge.
    op.execute("SET LOCAL app.allow_audit_purge = 'on'")
    op.execute(f"DELETE FROM audit_events WHERE event_type IN ({_AUDIT_TYPES_SPLIT})")
    op.drop_constraint("audit_events_subject_present", "audit_events", type_="check")
    op.drop_column("audit_events", "settlement_id")
    op.alter_column("audit_events", "receipt_id", nullable=False)
    _set_audit_types(_AUDIT_TYPES_BEFORE)
    op.drop_index("settlements_household_settled_on_idx", table_name="settlements")
    op.drop_table("settlements")
    op.drop_index(
        "receipt_item_shares_household_user_idx", table_name="receipt_item_shares"
    )
    op.drop_table("receipt_item_shares")
    op.drop_table("receipt_bill_splits")
    op.drop_constraint("receipts_split_type_valid", "receipts", type_="check")
    op.drop_column("receipts", "split_type")
    op.drop_constraint("receipt_items_split_type_valid", "receipt_items", type_="check")
    op.drop_column("receipt_items", "split_type")
