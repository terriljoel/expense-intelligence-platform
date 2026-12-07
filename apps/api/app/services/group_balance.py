"""Money in expense groups (specs/groups/spec.md GR6-GR9).

A group's bills are receipts with its `group_id`, recorded in whichever
household paid; its settle-ups are settlements with its `group_id`, kept in
the home household's ledger. Balances are per person, across households.
"""

from collections import defaultdict
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import Receipt, ReceiptItem, Settlement
from app.services.money import round_money
from app.services.settlement import receipt_consumption


def group_receipts(session: Session, group_id: UUID) -> list[Receipt]:
    """The group's approved bills, in every household, oldest first."""
    return list(
        session.scalars(
            select(Receipt)
            .where(Receipt.group_id == group_id, Receipt.status == "approved")
            .options(
                selectinload(Receipt.payments),
                selectinload(Receipt.items).selectinload(ReceiptItem.shares),
            )
            .order_by(Receipt.purchase_date, Receipt.created_at)
        )
    )


def group_settlements(session: Session, group_id: UUID) -> list[Settlement]:
    """The group's settle-ups, newest first."""
    return list(
        session.scalars(
            select(Settlement)
            .where(Settlement.group_id == group_id)
            .order_by(Settlement.settled_on.desc(), Settlement.created_at.desc())
        )
    )


def group_nets(session: Session, group_id: UUID) -> dict[UUID, Decimal]:
    """Each person's net in the group; positive: they are owed money (GR6)."""
    nets: dict[UUID, Decimal] = defaultdict(Decimal)
    for receipt in group_receipts(session, group_id):
        for payment in receipt.payments:
            nets[payment.user_id] += payment.amount
        for user_id, amount in receipt_consumption(receipt).items():
            nets[user_id] -= amount
    for settlement in group_settlements(session, group_id):
        nets[settlement.from_user_id] += settlement.amount
        nets[settlement.to_user_id] -= settlement.amount
    return {user_id: round_money(net) for user_id, net in nets.items()}
