"""Money in expense groups (specs/groups/spec.md GR6-GR9).

A group's bills are receipts with its `group_id`, recorded in whichever
household paid; its settle-ups are settlements with its `group_id`, kept in
the home household's ledger. Balances are per person, across households.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    ExpenseGroup,
    ExpenseGroupPerson,
    Receipt,
    ReceiptItem,
    Settlement,
    User,
)
from app.services.money import round_money
from app.services.settlement import (
    SettlementForbiddenError,
    SettlementValidationError,
    create_settlement,
    receipt_consumption,
)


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


@dataclass
class PersonBalance:
    user_id: UUID
    display_name: str | None
    household_name: str | None
    paid: Decimal = Decimal("0.00")
    share: Decimal = Decimal("0.00")
    sent: Decimal = Decimal("0.00")  # settle-ups this person paid
    received: Decimal = Decimal("0.00")

    @property
    def net(self) -> Decimal:
        """Positive: the person gets money back."""
        return round_money(self.paid - self.share + self.sent - self.received)


@dataclass(frozen=True)
class Transfer:
    from_user_id: UUID
    to_user_id: UUID
    amount: Decimal


@dataclass(frozen=True)
class GroupBalance:
    currency: str
    total: Decimal
    people: list[PersonBalance]
    suggestions: list[Transfer]
    settlements: list[Settlement]


def settle_up_plan(people: list[PersonBalance]) -> list[Transfer]:
    """GR7: the largest debtor pays the largest creditor, until all are even.

    Ties break by name, then id, so the plan is the same every time.
    """

    def order(person: PersonBalance) -> tuple[str, UUID]:
        return (person.display_name or "", person.user_id)

    owed = {p.user_id: p.net for p in people if p.net}
    by_id = {p.user_id: p for p in people}
    plan: list[Transfer] = []
    while True:
        debtors = sorted(
            (u for u, net in owed.items() if net < 0),
            key=lambda u: (owed[u], order(by_id[u])),
        )
        creditors = sorted(
            (u for u, net in owed.items() if net > 0),
            key=lambda u: (-owed[u], order(by_id[u])),
        )
        if not debtors or not creditors:
            return plan
        debtor, creditor = debtors[0], creditors[0]
        amount = min(-owed[debtor], owed[creditor])
        plan.append(Transfer(debtor, creditor, amount))
        owed[debtor] += amount
        owed[creditor] -= amount


def group_balance(session: Session, group: ExpenseGroup) -> GroupBalance:
    """GR6: per person paid, share, settled and net; the nets sum to 0."""
    names: dict[UUID, str | None] = {
        user.id: user.display_name
        for user in session.scalars(
            select(User)
            .join(ExpenseGroupPerson, ExpenseGroupPerson.user_id == User.id)
            .where(ExpenseGroupPerson.group_id == group.id)
        )
    }
    households = _household_names(session, group.household_id)
    rows: dict[UUID, PersonBalance] = {}

    def row(user_id: UUID) -> PersonBalance:
        if user_id not in rows:
            if user_id not in names:  # someone no longer in the group
                user = session.get(User, user_id)
                names[user_id] = user.display_name if user else None
            rows[user_id] = PersonBalance(
                user_id, names[user_id], households.get(user_id)
            )
        return rows[user_id]

    for user_id in names:
        row(user_id)
    total = Decimal(0)
    for receipt in group_receipts(session, group.id):
        total += receipt.stated_total
        for payment in receipt.payments:
            row(payment.user_id).paid += payment.amount
        for user_id, amount in receipt_consumption(receipt).items():
            row(user_id).share += amount
    settlements = group_settlements(session, group.id)
    for settlement in settlements:
        row(settlement.from_user_id).sent += settlement.amount
        row(settlement.to_user_id).received += settlement.amount
    people = sorted(
        rows.values(), key=lambda p: (-p.net, p.display_name or "", p.user_id)
    )
    return GroupBalance(
        currency=group.currency,
        total=round_money(total),
        people=people,
        suggestions=settle_up_plan(people),
        settlements=settlements,
    )


def _household_names(session: Session, household_id: UUID) -> dict[UUID, str]:
    # Imported here: expense_group imports this module for group_nets.
    from app.services.expense_group import own_household_names

    return own_household_names(session, household_id)


def record_group_settlement(
    session: Session,
    *,
    group: ExpenseGroup,
    actor_user_id: UUID,
    actor_can_manage: bool,
    from_user_id: UUID,
    to_user_id: UUID,
    amount: Decimal,
    settled_on: date,
    note: str | None,
) -> Settlement:
    """GR8: a payment between two group people, in the home household's ledger.

    Either party, the manager or an owner/admin of the home household may
    record it; it is allowed in a closed group too.
    """
    people = set(
        session.scalars(
            select(ExpenseGroupPerson.user_id).where(
                ExpenseGroupPerson.group_id == group.id
            )
        )
    )
    if not {from_user_id, to_user_id} <= people:
        raise SettlementValidationError("Both people must be in the group")
    if not actor_can_manage and actor_user_id not in (from_user_id, to_user_id):
        raise SettlementForbiddenError
    return create_settlement(
        session,
        household_id=group.household_id,
        actor_user_id=actor_user_id,
        actor_is_admin=True,  # checked above for the group's rules
        from_user_id=from_user_id,
        to_user_id=to_user_id,
        amount=amount,
        currency=group.currency,
        settled_on=settled_on,
        note=note,
        group_id=group.id,
    )
