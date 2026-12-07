"""Bills of expense groups (specs/groups/spec.md GR4, GR5).

A group bill is an ordinary receipt with the group's `group_id`, recorded in
the household of whoever paid (cross-household X8). It counts in the group
once approved; `check_group_bill` runs at approval.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    ExpenseGroup,
    ExpenseGroupPerson,
    Household,
    HouseholdMember,
    Merchant,
    Receipt,
    ReceiptItem,
    User,
)
from app.services.expense_group import (
    ExpenseGroupConflictError,
    ExpenseGroupNotFoundError,
    ExpenseGroupValidationError,
    GroupActor,
    get_group,
)
from app.services.household_link import linked_household_ids
from app.services.payment_method import PaymentMethodNotFoundError
from app.services.receipt import (
    ReceiptNotFoundError,
    add_receipt_item,
    add_receipt_payment,
    approve_receipt,
    create_receipt,
    get_receipt,
    record_audit_event,
)
from app.services.settlement import receipt_consumption
from app.services.share_household import own_households, receipt_choices
from app.services.split import ShareInput, SplitValidationError, set_bill_split


@dataclass(frozen=True)
class BillPerson:
    user_id: UUID
    display_name: str | None
    amount: Decimal


@dataclass(frozen=True)
class GroupBill:
    """GR5: a bill as the group sees it; never lines, images or notes."""

    id: UUID
    household_id: UUID
    household_name: str
    is_ours: bool  # recorded in the acting household: it can be opened
    status: str
    purchase_date: date
    description: str | None
    category: str
    total: Decimal
    currency: str
    paid_by: list[BillPerson]
    shares: list[BillPerson]
    my_share_household_id: UUID | None = None


def _people(session: Session, group_id: UUID) -> set[UUID]:
    return set(
        session.scalars(
            select(ExpenseGroupPerson.user_id).where(
                ExpenseGroupPerson.group_id == group_id
            )
        )
    )


def _check_household(session: Session, group: ExpenseGroup, household_id: UUID) -> None:
    """The recording household is the home one or linked to it."""
    if household_id != group.household_id and household_id not in (
        linked_household_ids(session, group.household_id)
    ):
        raise ExpenseGroupValidationError(
            "Bills can only be recorded by this group's household or a linked one"
        )


def check_group_bill(session: Session, receipt: Receipt) -> None:
    """GR4: before a group bill counts, it must fit its group."""
    group = session.get(ExpenseGroup, receipt.group_id)
    if group is None:
        raise ExpenseGroupValidationError("The group does not exist")
    if group.status != "open":
        raise ExpenseGroupConflictError("The group is closed")
    _check_household(session, group, receipt.household_id)
    if receipt.currency != group.currency:
        raise ExpenseGroupValidationError(f"This group's bills are in {group.currency}")
    session.refresh(receipt, ["payments", "items"])
    involved = {payment.user_id for payment in receipt.payments} | set(
        receipt_consumption(receipt)
    )
    if not involved <= _people(session, group.id):
        raise ExpenseGroupValidationError(
            "Everyone who pays or shares a group bill must be in the group"
        )


def add_quick_bill(
    session: Session,
    *,
    group_id: UUID,
    actor: GroupActor,
    description: str,
    amount: Decimal,
    purchase_date: date,
    category: str,
    payer_user_id: UUID,
    payment_method_id: UUID | None,
    split_type: str,
    shares: list[ShareInput],
    record_in_household_id: UUID | None = None,
) -> Receipt:
    """GR4: a one-line bill, recorded in the actor's household and approved.

    Built from the ordinary receipt services, so the audit trail and every
    receipt rule apply as for any receipt.
    """
    group = get_group(session, group_id=group_id, actor=actor)
    if group.status != "open":
        raise ExpenseGroupConflictError("The group is closed")
    household_id = record_in_household_id or actor.household_id
    if household_id != actor.household_id and household_id not in own_households(
        session, actor.user_id
    ):
        raise ExpenseGroupValidationError(
            "You can only record a bill in a household you belong to"
        )
    _check_household(session, group, household_id)
    people = _people(session, group.id)
    if payer_user_id not in people or not {s.user_id for s in shares} <= people:
        raise ExpenseGroupValidationError(
            "Everyone who pays or shares a group bill must be in the group"
        )
    payer = session.get(HouseholdMember, (household_id, payer_user_id))
    if payer is None or payer.role == "linked" or not payer.is_active:
        raise ExpenseGroupValidationError(
            "The payer must belong to the household recording the bill"
        )
    if payer.role != "guest" and payment_method_id is None:
        raise ExpenseGroupValidationError("Choose how the bill was paid")

    receipt = create_receipt(
        session,
        household_id=household_id,
        created_by_user_id=actor.user_id,
        merchant_id=None,
        purchase_date=purchase_date,
        currency=group.currency,
        stated_total=amount,
        notes=None,
        category=category,
    )
    receipt.group_id = group.id
    session.flush()
    add_receipt_item(
        session,
        household_id=household_id,
        receipt_id=receipt.id,
        actor_user_id=actor.user_id,
        position=1,
        line_type="product",
        raw_description=None,
        description=description,
        raw_quantity_text=None,
        quantity=None,
        unit_price=None,
        line_total=amount,
    )
    try:
        add_receipt_payment(
            session,
            household_id=household_id,
            receipt_id=receipt.id,
            user_id=payer_user_id,
            payment_method_id=None if payer.role == "guest" else payment_method_id,
            amount=amount,
            actor_user_id=actor.user_id,
        )
    except PaymentMethodNotFoundError as exc:
        raise ExpenseGroupValidationError(
            "That payment method is not the payer's"
        ) from exc
    try:
        set_bill_split(
            session,
            household_id=household_id,
            receipt_id=receipt.id,
            actor_user_id=actor.user_id,
            split_type=split_type,
            inputs=shares,
        )
    except SplitValidationError as exc:
        raise ExpenseGroupValidationError(str(exc)) from exc
    return approve_receipt(
        session,
        household_id=household_id,
        receipt_id=receipt.id,
        actor_user_id=actor.user_id,
    )


def set_receipt_group(
    session: Session,
    *,
    receipt_id: UUID,
    group_id: UUID | None,
    actor: GroupActor,
) -> Receipt:
    """GR4: put one of our receipts into a group, or take it out.

    An approved receipt is checked at once; a draft when it is approved.
    """
    try:
        receipt = get_receipt(
            session,
            household_id=actor.household_id,
            receipt_id=receipt_id,
            for_update=True,
        )
    except ReceiptNotFoundError as exc:
        raise ExpenseGroupNotFoundError from exc
    if receipt.status == "voided":
        raise ExpenseGroupConflictError("A voided receipt cannot join a group")
    previous = receipt.group_id
    if group_id is not None:
        group = get_group(session, group_id=group_id, actor=actor)
        if group.status != "open":
            raise ExpenseGroupConflictError("The group is closed")
        _check_household(session, group, receipt.household_id)
    elif previous is not None:
        old = session.get(ExpenseGroup, previous)
        if old is not None and old.status != "open":
            raise ExpenseGroupConflictError("The group is closed")
    receipt.group_id = group_id
    session.flush()
    if group_id is not None and receipt.status == "approved":
        check_group_bill(session, receipt)
    if previous != group_id:
        record_audit_event(
            session,
            household_id=receipt.household_id,
            actor_user_id=actor.user_id,
            receipt_id=receipt.id,
            event_type="receipt_updated",
            event_data={
                "changes": {
                    "group_id": {
                        "from": str(previous) if previous else None,
                        "to": str(group_id) if group_id else None,
                    }
                }
            },
        )
    return receipt


def list_bills(
    session: Session, *, group_id: UUID, actor: GroupActor
) -> list[GroupBill]:
    """GR5: the group's bills across households; our drafts too, marked."""
    group = get_group(session, group_id=group_id, actor=actor)
    receipts = session.scalars(
        select(Receipt)
        .where(
            Receipt.group_id == group.id,
            or_(
                Receipt.status == "approved",
                (Receipt.household_id == actor.household_id)
                & (Receipt.status != "voided"),
            ),
        )
        .options(
            selectinload(Receipt.payments),
            selectinload(Receipt.items).selectinload(ReceiptItem.shares),
        )
        .order_by(Receipt.purchase_date.desc(), Receipt.created_at.desc())
    ).all()
    households = {
        household.id: household.name
        for household in session.scalars(
            select(Household).where(
                Household.id.in_({receipt.household_id for receipt in receipts})
            )
        )
    }
    merchants = {
        merchant.id: merchant.name
        for merchant in session.scalars(
            select(Merchant).where(
                Merchant.id.in_(
                    {r.merchant_id for r in receipts if r.merchant_id is not None}
                )
            )
        )
    }
    names = {
        user.id: user.display_name
        for user in session.scalars(
            select(User).where(
                User.id.in_(
                    {p.user_id for r in receipts for p in r.payments}
                    | {u for r in receipts for u in receipt_consumption(r)}
                )
            )
        )
    }

    def people(amounts: dict[UUID, Decimal]) -> list[BillPerson]:
        rows = [BillPerson(u, names.get(u), amount) for u, amount in amounts.items()]
        return sorted(rows, key=lambda row: (row.display_name or "", row.user_id))

    mine = receipt_choices(session, [r.id for r in receipts], actor.user_id)
    bills = []
    for receipt in receipts:
        paid: dict[UUID, Decimal] = {}
        for payment in receipt.payments:
            paid[payment.user_id] = (
                paid.get(payment.user_id, Decimal(0)) + payment.amount
            )
        description = (
            merchants.get(receipt.merchant_id) if receipt.merchant_id else None
        )
        if description is None and len(receipt.items) == 1:
            # A one-line bill's line is its title (quick bills, GR4).
            description = receipt.items[0].description
        bills.append(
            GroupBill(
                id=receipt.id,
                household_id=receipt.household_id,
                household_name=households.get(receipt.household_id, ""),
                is_ours=receipt.household_id == actor.household_id,
                status=receipt.status,
                purchase_date=receipt.purchase_date,
                description=description,
                category=receipt.category,
                total=receipt.stated_total,
                currency=receipt.currency,
                paid_by=people(paid),
                shares=people(receipt_consumption(receipt)),
                my_share_household_id=mine.get(receipt.id),
            )
        )
    return bills
