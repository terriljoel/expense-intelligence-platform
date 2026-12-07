"""Bill splitting (spec: specs/bill-splitting/spec.md).

The first half is pure split maths; the second half applies it to receipts.
The maths are pure functions. They work in whole cents and turn
cents back into money only in ``_from_cents``, so shares always sum exactly
and rounding happens in one place.
"""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from math import floor
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    HouseholdMember,
    Receipt,
    ReceiptBillSplit,
    ReceiptItem,
    ReceiptItemShare,
)
from app.services.money import round_money
from app.services.receipt import (
    get_editable_receipt,
    get_receipt_item,
    record_audit_event,
)

SPLIT_TYPES = ("equal", "percentage", "fixed")
HUNDRED_PERCENT = Decimal("100")


class SplitValidationError(Exception):
    """The requested split is not valid for the line (maps to HTTP 422)."""


@dataclass(frozen=True)
class ShareInput:
    """One beneficiary: a percentage or fixed amount, or None for equal."""

    user_id: UUID
    value: Decimal | None = None


def compute_shares(
    split_type: str, line_total: Decimal, inputs: Sequence[ShareInput]
) -> dict[UUID, Decimal]:
    """Return each beneficiary's share; the shares sum exactly to ``line_total``.

    Leftover cents go by largest remainder, ties to the lowest ``user_id``
    (spec R1-R4). Raises ``SplitValidationError`` for an invalid split.
    """
    if split_type not in SPLIT_TYPES:
        raise SplitValidationError(f"Unknown split type: {split_type}")
    if not _is_cents(line_total):
        raise SplitValidationError("Line total must be in whole cents")
    if not inputs:
        raise SplitValidationError("A split needs at least one beneficiary")
    user_ids = [share.user_id for share in inputs]
    if len(set(user_ids)) != len(user_ids):
        raise SplitValidationError("A beneficiary can appear only once")

    if split_type == "equal":
        return _allocate(line_total, {user_id: Fraction(1) for user_id in user_ids})
    values = _required_values(inputs)
    if split_type == "percentage":
        _check_percentages(values)
        return _allocate(line_total, {u: Fraction(v) for u, v in values.items()})
    _check_fixed_amounts(line_total, values)
    return {user_id: round_money(values[user_id]) for user_id in sorted(values)}


def compute_bill_shares(
    split_type: str,
    line_totals: Mapping[UUID, Decimal],
    inputs: Sequence[ShareInput],
) -> dict[UUID, dict[UUID, Decimal]]:
    """Spread a whole-bill split over the lines: ``{line_id: {user_id: share}}``.

    Each member's shares across the lines sum exactly to their share of the
    bill total (``compute_shares`` on the bill total, so fixed amounts must
    sum to it), each line's shares sum exactly to its total, and every share
    is within 0.01 of its exact proportion (spec R7).
    """
    if not line_totals:
        raise SplitValidationError("The receipt has no lines to split")
    if not all(_is_cents(total) for total in line_totals.values()):
        raise SplitValidationError("Line totals must be in whole cents")
    bill_total = sum(line_totals.values(), Decimal(0))
    targets = compute_shares(split_type, bill_total, inputs)
    # Equal weighs everyone 1; percentage and fixed weigh by the entered
    # value (compute_shares has checked that each one is present).
    weights = {
        share.user_id: Fraction(abs(share.value or Decimal(0)))
        if split_type != "equal"
        else Fraction(1)
        for share in inputs
    }
    users = sorted(weights)
    weight_sum = sum(weights.values(), Fraction(0))

    # Start every share at the floor of its exact proportion, then hand out
    # each line's leftover cents to the members furthest below their bill
    # target (Ryser's greedy; ties: larger remainder, then lower user_id).
    missing = {user_id: _to_cents(targets[user_id]) for user_id in users}
    rows: dict[UUID, tuple[dict[UUID, Fraction], dict[UUID, int]]] = {}
    for line_id, total in line_totals.items():
        exact = {u: _to_cents(total) * weights[u] / weight_sum for u in users}
        floors = {u: floor(value) for u, value in exact.items()}
        for user_id in users:
            missing[user_id] -= floors[user_id]
        rows[line_id] = (exact, floors)
    for line_id, (exact, allocated) in rows.items():
        leftover = _to_cents(line_totals[line_id]) - sum(allocated.values())
        ranked = sorted(users, key=lambda u: (-missing[u], allocated[u] - exact[u], u))
        for user_id in ranked[:leftover]:
            allocated[user_id] += 1
            missing[user_id] -= 1
    if any(missing.values()):  # impossible if the maths above is right
        raise RuntimeError("Whole-bill split did not reconcile")
    return {
        line_id: {u: _from_cents(allocated[u]) for u in users}
        for line_id, (_, allocated) in rows.items()
    }


def payer_shares(
    line_total: Decimal, payments: Iterable[tuple[UUID, Decimal]]
) -> dict[UUID, Decimal]:
    """Assign an unsplit line to the payers in proportion to what each paid (R5).

    A member with several payments counts once with their total. No
    payments means no shares.
    """
    paid: dict[UUID, Decimal] = defaultdict(Decimal)
    for user_id, amount in payments:
        paid[user_id] += amount
    if not paid:
        return {}
    return _allocate(line_total, {u: Fraction(amount) for u, amount in paid.items()})


def _allocate(total: Decimal, weights: Mapping[UUID, Fraction]) -> dict[UUID, Decimal]:
    """Largest-remainder allocation of ``total`` in cents, by positive weights."""
    cents = _to_cents(total)
    sign = -1 if cents < 0 else 1
    magnitude = abs(cents)
    weight_sum = sum(weights.values(), Fraction(0))
    exact = {u: magnitude * weight / weight_sum for u, weight in weights.items()}
    allocated = {u: floor(value) for u, value in exact.items()}
    leftover = magnitude - sum(allocated.values())
    by_remainder = sorted(weights, key=lambda u: (allocated[u] - exact[u], u))
    for user_id in by_remainder[:leftover]:
        allocated[user_id] += 1
    return {
        user_id: _from_cents(sign * allocated[user_id]) for user_id in sorted(weights)
    }


def _to_cents(value: Decimal) -> int:
    return int(value * 100)


def _from_cents(cents: int) -> Decimal:
    return round_money(Decimal(cents) / 100)


def _is_cents(value: Decimal) -> bool:
    return round_money(value) == value


def _required_values(inputs: Sequence[ShareInput]) -> dict[UUID, Decimal]:
    values: dict[UUID, Decimal] = {}
    for share in inputs:
        if share.value is None:
            raise SplitValidationError("Every beneficiary needs a value")
        if not _is_cents(share.value):
            raise SplitValidationError("Values may have at most two decimals")
        values[share.user_id] = share.value
    return values


def _check_percentages(values: Mapping[UUID, Decimal]) -> None:
    if any(value <= 0 for value in values.values()):
        raise SplitValidationError("Each percentage must be greater than 0")
    if sum(values.values()) != HUNDRED_PERCENT:
        raise SplitValidationError("Percentages must add up to exactly 100")


def _check_fixed_amounts(line_total: Decimal, values: Mapping[UUID, Decimal]) -> None:
    if line_total == 0:
        raise SplitValidationError("A zero line cannot be split by fixed amounts")
    positive = line_total > 0
    if any((value > 0) != positive or value == 0 for value in values.values()):
        raise SplitValidationError("Each fixed amount must have the line's sign")
    if sum(values.values()) != line_total:
        raise SplitValidationError("Fixed amounts must add up to the line total")


# --- Applying splits to receipts -------------------------------------------


class SplitScopeConflictError(Exception):
    """A line split was changed while a whole-bill split is set (HTTP 409)."""


@dataclass(frozen=True)
class BillShare:
    user_id: UUID
    value: Decimal | None
    amount: Decimal  # the member's total across all lines


@dataclass(frozen=True)
class BillSplitResult:
    split_type: str
    shares: list[BillShare]


def set_item_split(
    session: Session,
    *,
    household_id: UUID,
    receipt_id: UUID,
    item_id: UUID,
    actor_user_id: UUID,
    split_type: str,
    inputs: Sequence[ShareInput],
) -> ReceiptItem:
    """Split one line of a draft receipt (R1-R3, R8, R9, R7a)."""
    receipt = get_editable_receipt(
        session, household_id=household_id, receipt_id=receipt_id
    )
    if receipt.split_type is not None:
        raise SplitScopeConflictError
    item = get_receipt_item(
        session,
        household_id=household_id,
        receipt_id=receipt_id,
        item_id=item_id,
        for_update=True,
    )
    amounts = compute_shares(split_type, item.line_total, inputs)
    _require_active_members(session, household_id, amounts)
    values = {share.user_id: share.value for share in inputs}
    _replace_item_shares(
        session,
        item,
        split_type,
        amounts,
        values if split_type != "equal" else {},
    )
    record_audit_event(
        session,
        household_id=household_id,
        actor_user_id=actor_user_id,
        receipt_id=receipt_id,
        event_type="item_split_set",
        event_data={
            "item_id": str(item.id),
            "split_type": split_type,
            "shares": _audit_amounts(amounts),
        },
    )
    return item


def clear_item_split(
    session: Session,
    *,
    household_id: UUID,
    receipt_id: UUID,
    item_id: UUID,
    actor_user_id: UUID,
) -> None:
    """Remove a line's split; it falls back to the payers (R6). Idempotent."""
    receipt = get_editable_receipt(
        session, household_id=household_id, receipt_id=receipt_id
    )
    if receipt.split_type is not None:
        raise SplitScopeConflictError
    item = get_receipt_item(
        session,
        household_id=household_id,
        receipt_id=receipt_id,
        item_id=item_id,
        for_update=True,
    )
    if item.split_type is None:
        return
    _clear_item(session, item, actor_user_id=actor_user_id, reason="cleared")


def set_bill_split(
    session: Session,
    *,
    household_id: UUID,
    receipt_id: UUID,
    actor_user_id: UUID,
    split_type: str,
    inputs: Sequence[ShareInput],
) -> BillSplitResult:
    """Split the whole bill and derive every line's shares (R7)."""
    receipt = get_editable_receipt(
        session, household_id=household_id, receipt_id=receipt_id
    )
    items = _receipt_items(session, receipt)
    per_line = compute_bill_shares(
        split_type, {item.id: item.line_total for item in items}, inputs
    )
    users = {share.user_id for share in inputs}
    _require_active_members(session, household_id, users)

    receipt.bill_split.clear()
    session.flush()
    receipt.split_type = split_type
    receipt.bill_split.extend(
        ReceiptBillSplit(
            household_id=household_id,
            user_id=share.user_id,
            input_value=(_stored_value(share.value) if split_type != "equal" else None),
        )
        for share in sorted(inputs, key=lambda share: share.user_id)
    )
    for item in items:
        _replace_item_shares(session, item, "bill", per_line[item.id], {})
    session.flush()
    result = _bill_result(receipt, items)
    record_audit_event(
        session,
        household_id=household_id,
        actor_user_id=actor_user_id,
        receipt_id=receipt_id,
        event_type="bill_split_set",
        event_data={
            "split_type": split_type,
            "shares": {str(s.user_id): str(s.amount) for s in result.shares},
        },
    )
    return result


def clear_bill_split(
    session: Session,
    *,
    household_id: UUID,
    receipt_id: UUID,
    actor_user_id: UUID,
) -> None:
    """Remove the whole-bill split; every line falls back to R5 (R7a)."""
    receipt = get_editable_receipt(
        session, household_id=household_id, receipt_id=receipt_id
    )
    if receipt.split_type is None:
        return
    _drop_bill_split(session, receipt, actor_user_id=actor_user_id, reason="cleared")


def resync_after_line_change(
    session: Session,
    *,
    receipt: Receipt,
    item: ReceiptItem | None,
    actor_user_id: UUID,
) -> None:
    """Keep shares in step after a line is added, re-priced or deleted (R10).

    ``item`` is the changed line, or None when a line was deleted. A
    whole-bill split is re-derived, or dropped if it no longer fits; a line's
    own equal or percentage split is recomputed and a fixed one is cleared.
    """
    if receipt.split_type is not None:
        items = _receipt_items(session, receipt)
        inputs = [ShareInput(s.user_id, s.input_value) for s in receipt.bill_split]
        try:
            per_line = compute_bill_shares(
                receipt.split_type,
                {line.id: line.line_total for line in items},
                inputs,
            )
        except SplitValidationError:
            _drop_bill_split(
                session,
                receipt,
                actor_user_id=actor_user_id,
                reason="line_changed",
            )
            return
        for line in items:
            _replace_item_shares(session, line, "bill", per_line[line.id], {})
        return
    if item is None or item.split_type is None:
        return
    if item.split_type == "fixed":
        _clear_item(session, item, actor_user_id=actor_user_id, reason="line_changed")
        return
    inputs = [ShareInput(s.user_id, s.input_value) for s in item.shares]
    amounts = compute_shares(item.split_type, item.line_total, inputs)
    values = {share.user_id: share.value for share in inputs}
    _replace_item_shares(session, item, item.split_type, amounts, values)


def _receipt_items(session: Session, receipt: Receipt) -> list[ReceiptItem]:
    return list(
        session.scalars(
            select(ReceiptItem)
            .where(
                ReceiptItem.receipt_id == receipt.id,
                ReceiptItem.household_id == receipt.household_id,
            )
            .order_by(ReceiptItem.position)
            .with_for_update()
        )
    )


def _require_active_members(
    session: Session, household_id: UUID, user_ids: Iterable[UUID]
) -> None:
    wanted = set(user_ids)
    active = set(
        session.scalars(
            select(HouseholdMember.user_id).where(
                HouseholdMember.household_id == household_id,
                HouseholdMember.user_id.in_(wanted),
                HouseholdMember.is_active.is_(True),
            )
        )
    )
    if active != wanted:
        raise SplitValidationError("Every beneficiary must be an active member")


def _replace_item_shares(
    session: Session,
    item: ReceiptItem,
    split_type: str,
    amounts: Mapping[UUID, Decimal],
    values: Mapping[UUID, Decimal | None],
) -> None:
    # Flush the removals first: the new rows reuse (item, user) keys.
    item.shares.clear()
    session.flush()
    item.split_type = split_type
    item.shares.extend(
        ReceiptItemShare(
            household_id=item.household_id,
            user_id=user_id,
            input_value=_stored_value(values.get(user_id)),
            amount=amount,
        )
        for user_id, amount in sorted(amounts.items())
    )
    session.flush()


def _clear_item(
    session: Session, item: ReceiptItem, *, actor_user_id: UUID, reason: str
) -> None:
    item.shares.clear()
    item.split_type = None
    session.flush()
    record_audit_event(
        session,
        household_id=item.household_id,
        actor_user_id=actor_user_id,
        receipt_id=item.receipt_id,
        event_type="item_split_cleared",
        event_data={"item_id": str(item.id), "reason": reason},
    )


def _drop_bill_split(
    session: Session, receipt: Receipt, *, actor_user_id: UUID, reason: str
) -> None:
    for item in _receipt_items(session, receipt):
        if item.split_type == "bill":
            item.shares.clear()
            item.split_type = None
    receipt.bill_split.clear()
    receipt.split_type = None
    session.flush()
    record_audit_event(
        session,
        household_id=receipt.household_id,
        actor_user_id=actor_user_id,
        receipt_id=receipt.id,
        event_type="bill_split_cleared",
        event_data={"reason": reason},
    )


def _bill_result(receipt: Receipt, items: Sequence[ReceiptItem]) -> BillSplitResult:
    totals: dict[UUID, Decimal] = defaultdict(Decimal)
    for item in items:
        for share in item.shares:
            totals[share.user_id] += share.amount
    return BillSplitResult(
        split_type=receipt.split_type or "",
        shares=[
            BillShare(
                user_id=row.user_id,
                value=row.input_value,
                amount=round_money(totals[row.user_id]),
            )
            for row in receipt.bill_split
        ],
    )


def _stored_value(value: Decimal | None) -> Decimal | None:
    return None if value is None else round_money(value)


def _audit_amounts(amounts: Mapping[UUID, Decimal]) -> dict[str, str]:
    return {str(user_id): str(amount) for user_id, amount in amounts.items()}
