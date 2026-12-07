"""Receipts of linked households that our people share (cross-household X12).

Read-only summaries: merchant name, date, category, total, who paid and
everyone's share. Never lines, payment methods, images or notes.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import Household, HouseholdMember, Merchant, Receipt, ReceiptItem, User
from app.models.household import ACCESS_ROLES
from app.models.split import ReceiptItemShare
from app.services.household_link import (
    LINKED_ROLE,
    ever_linked_household_ids,
    linked_people_households,
)
from app.services.settlement import receipt_consumption


@dataclass(frozen=True)
class SharedPerson:
    user_id: UUID
    display_name: str | None
    household_name: str | None
    amount: Decimal


@dataclass(frozen=True)
class SharedReceipt:
    id: UUID
    household_id: UUID
    household_name: str
    merchant_name: str | None
    purchase_date: date
    category: str
    stated_total: Decimal
    currency: str
    paid_by: list[SharedPerson]
    shares: list[SharedPerson]


def shared_receipts(session: Session, *, household_id: UUID) -> list[SharedReceipt]:
    """Approved receipts of linked households with a share for one of our people."""
    ours = set(
        session.scalars(
            select(HouseholdMember.user_id).where(
                HouseholdMember.household_id == household_id,
                HouseholdMember.role.in_(ACCESS_ROLES),
            )
        )
    )
    result: list[SharedReceipt] = []
    for other_id in ever_linked_household_ids(session, household_id):
        other = session.get(Household, other_id)
        assert other is not None
        linked_there = set(
            session.scalars(
                select(HouseholdMember.user_id).where(
                    HouseholdMember.household_id == other_id,
                    HouseholdMember.role == LINKED_ROLE,
                    HouseholdMember.user_id.in_(ours),
                )
            )
        )
        if not linked_there:
            continue
        shared = (
            select(ReceiptItem.receipt_id)
            .join(ReceiptItemShare, ReceiptItemShare.receipt_item_id == ReceiptItem.id)
            .where(ReceiptItemShare.user_id.in_(linked_there))
        )
        receipts = list(
            session.scalars(
                select(Receipt)
                .where(
                    Receipt.household_id == other_id,
                    Receipt.status == "approved",
                    Receipt.id.in_(shared),
                )
                .options(
                    selectinload(Receipt.payments),
                    selectinload(Receipt.items).selectinload(ReceiptItem.shares),
                )
            )
        )
        if not receipts:
            continue
        their_linked = linked_people_households(session, other_id)
        names = {
            user.id: user.display_name
            for user in session.scalars(
                select(User).where(
                    User.id.in_(
                        {p.user_id for r in receipts for p in r.payments}
                        | {
                            s.user_id
                            for r in receipts
                            for i in r.items
                            for s in i.shares
                        }
                    )
                )
            )
        }
        merchants = {
            merchant.id: merchant.name
            for merchant in session.scalars(
                select(Merchant).where(
                    Merchant.id.in_({r.merchant_id for r in receipts if r.merchant_id})
                )
            )
        }

        def person(user_id: UUID, amount: Decimal) -> SharedPerson:
            return SharedPerson(
                user_id=user_id,
                display_name=names.get(user_id),
                household_name=their_linked.get(user_id, other.name),
                amount=amount,
            )

        for receipt in receipts:
            paid: dict[UUID, Decimal] = {}
            for payment in receipt.payments:
                paid[payment.user_id] = (
                    paid.get(payment.user_id, Decimal(0)) + payment.amount
                )
            result.append(
                SharedReceipt(
                    id=receipt.id,
                    household_id=other_id,
                    household_name=other.name,
                    merchant_name=(
                        merchants.get(receipt.merchant_id)
                        if receipt.merchant_id
                        else None
                    ),
                    purchase_date=receipt.purchase_date,
                    category=receipt.category,
                    stated_total=receipt.stated_total,
                    currency=receipt.currency,
                    paid_by=[person(u, a) for u, a in paid.items()],
                    shares=sorted(
                        (person(u, a) for u, a in receipt_consumption(receipt).items()),
                        key=lambda p: (-p.amount, p.display_name or ""),
                    ),
                )
            )
    result.sort(key=lambda r: (r.purchase_date, str(r.id)), reverse=True)
    return result
