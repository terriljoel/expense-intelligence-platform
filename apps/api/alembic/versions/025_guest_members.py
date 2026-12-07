"""Guest members: people without a login who can split, pay and settle up."""

from collections.abc import Sequence

from alembic import op


revision: str = "025_guest_members"
down_revision: str | None = "024_bill_splitting"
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


def _replace_check(table: str, name: str, condition: str) -> None:
    op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, condition)


def upgrade() -> None:
    _replace_check(
        "household_members",
        "household_members_role_valid",
        "role IN ('owner', 'member', 'guest')",
    )
    _replace_check(
        "audit_events",
        "audit_events_type_valid",
        f"event_type IN ({_AUDIT_TYPES_BEFORE}, {_AUDIT_TYPES_GUEST})",
    )
    # Guest events belong to the household, not to a receipt or settlement.
    _replace_check(
        "audit_events",
        "audit_events_subject_present",
        "receipt_id IS NOT NULL OR settlement_id IS NOT NULL "
        f"OR event_type IN ({_AUDIT_TYPES_GUEST})",
    )


def downgrade() -> None:
    # audit_events is append-only; the trigger allows a flagged purge.
    op.execute("SET LOCAL app.allow_audit_purge = 'on'")
    op.execute(f"DELETE FROM audit_events WHERE event_type IN ({_AUDIT_TYPES_GUEST})")
    _replace_check(
        "audit_events",
        "audit_events_subject_present",
        "receipt_id IS NOT NULL OR settlement_id IS NOT NULL",
    )
    _replace_check(
        "audit_events",
        "audit_events_type_valid",
        f"event_type IN ({_AUDIT_TYPES_BEFORE})",
    )
    # Guests cannot log in, so they survive as inactive former members and
    # keep their splits, payments and settle-ups.
    op.execute(
        "UPDATE household_members SET role = 'member', is_active = false "
        "WHERE role = 'guest'"
    )
    _replace_check(
        "household_members",
        "household_members_role_valid",
        "role IN ('owner', 'member')",
    )
