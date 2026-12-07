"""Settle-ups and household balances (spec R12-R16, specs/bill-splitting/spec.md)."""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    Household,
    HouseholdMember,
    Receipt,
    ReceiptItem,
    Settlement,
    User,
)
from app.services.money import round_money
from app.models.household import ACCESS_ROLES
from app.services.household_link import (
    ever_linked_household_ids,
    linked_people_households,
)
from app.services.receipt import record_audit_event
from app.services.split import payer_shares


class SettlementNotFoundError(Exception):
    """The settle-up is missing or belongs to another household (HTTP 404)."""


class SettlementForbiddenError(Exception):
    """The actor may not record or delete this settle-up (HTTP 403)."""


class SettlementValidationError(Exception):
    """The settle-up parties are invalid (HTTP 422)."""


@dataclass
class MemberBalance:
    user_id: UUID
    display_name: str | None
    is_active: bool
    household_name: str | None = None  # a linked person's own household (X9)
    paid: Decimal = Decimal("0.00")
    consumed: Decimal = Decimal("0.00")
    settlements_sent: Decimal = Decimal("0.00")
    settlements_received: Decimal = Decimal("0.00")

    @property
    def net(self) -> Decimal:
        """Positive: the member is owed money."""
        return round_money(
            self.paid
            - self.consumed
            + self.settlements_sent
            - self.settlements_received
        )

    @property
    def has_activity(self) -> bool:
        return any(
            (
                self.paid,
                self.consumed,
                self.settlements_sent,
                self.settlements_received,
            )
        )


@dataclass
class CurrencyBalance:
    currency: str
    members: list[MemberBalance] = field(default_factory=list)


def create_settlement(
    session: Session,
    *,
    household_id: UUID,
    actor_user_id: UUID,
    actor_is_admin: bool,
    from_user_id: UUID,
    to_user_id: UUID,
    amount: Decimal,
    currency: str,
    settled_on: date,
    note: str | None,
    group_id: UUID | None = None,
) -> Settlement:
    """Record "from paid to"; only a party or a household admin may (R13).

    `group_id`: a settle-up within an expense group (specs/groups GR8).
    """
    if from_user_id == to_user_id:
        raise SettlementValidationError("A settle-up needs two different members")
    if not actor_is_admin and actor_user_id not in (from_user_id, to_user_id):
        raise SettlementForbiddenError
    members = set(
        session.scalars(
            select(HouseholdMember.user_id).where(
                HouseholdMember.household_id == household_id,
                HouseholdMember.user_id.in_((from_user_id, to_user_id)),
            )
        )
    )
    if members != {from_user_id, to_user_id}:
        raise SettlementValidationError("Both people must be household members")

    settlement = Settlement(
        household_id=household_id,
        from_user_id=from_user_id,
        to_user_id=to_user_id,
        amount=round_money(amount),
        currency=currency,
        settled_on=settled_on,
        note=note,
        group_id=group_id,
        created_by_user_id=actor_user_id,
    )
    session.add(settlement)
    session.flush()
    session.refresh(settlement)
    record_audit_event(
        session,
        household_id=household_id,
        actor_user_id=actor_user_id,
        settlement_id=settlement.id,
        event_type="settlement_created",
        event_data=_snapshot(settlement),
    )
    return settlement


def list_settlements(session: Session, *, household_id: UUID) -> list[Settlement]:
    """The household's settle-ups, newest first (R14, R16)."""
    return list(
        session.scalars(
            select(Settlement)
            .where(Settlement.household_id == household_id)
            .order_by(Settlement.settled_on.desc(), Settlement.created_at.desc())
        )
    )


def delete_settlement(
    session: Session,
    *,
    household_id: UUID,
    settlement_id: UUID,
    actor_user_id: UUID,
    actor_is_admin: bool,
) -> None:
    """Delete a settle-up; only its creator or a household admin may (R14)."""
    settlement = session.scalar(
        select(Settlement)
        .where(
            Settlement.id == settlement_id,
            Settlement.household_id == household_id,
        )
        .with_for_update()
    )
    if settlement is None:
        raise SettlementNotFoundError
    if not actor_is_admin and settlement.created_by_user_id != actor_user_id:
        raise SettlementForbiddenError
    snapshot = _snapshot(settlement)
    session.delete(settlement)
    session.flush()
    record_audit_event(
        session,
        household_id=household_id,
        actor_user_id=actor_user_id,
        settlement_id=settlement_id,
        event_type="settlement_deleted",
        event_data=snapshot,
    )


def receipt_consumption(receipt: Receipt) -> dict[UUID, Decimal]:
    """Each person's share of one receipt; the shares sum to what was paid.

    Split lines count their shares; unsplit lines, and any gap between
    payments and lines, go to the payers pro rata (R5). Needs the receipt's
    payments and its items' shares loaded.
    """
    payments = [(p.user_id, p.amount) for p in receipt.payments]
    if not payments:
        return {}  # cannot be approved; nobody paid, nobody owes
    consumed: dict[UUID, Decimal] = defaultdict(Decimal)
    for item in receipt.items:
        if item.split_type is None:
            shares = payer_shares(item.line_total, payments)
        else:
            shares = {share.user_id: share.amount for share in item.shares}
        for user_id, amount in shares.items():
            consumed[user_id] += amount
    paid_total = sum((amount for _, amount in payments), Decimal(0))
    gap = paid_total - sum(item.line_total for item in receipt.items)
    if gap:
        for user_id, amount in payer_shares(gap, payments).items():
            consumed[user_id] += amount
    return dict(consumed)


def household_balances(
    session: Session, *, household_id: UUID
) -> list[CurrencyBalance]:
    """Each member's net per currency; the nets in a currency sum to 0 (R12).

    Counts approved receipts only. Split lines count their shares; unsplit
    lines, and any gap between payments and lines, go to the payers pro rata
    (R5), so every receipt's consumption equals what was paid for it.
    """
    people = {
        membership.user_id: (user.display_name, membership.is_active)
        for membership, user in session.execute(
            select(HouseholdMember, User)
            .join(User, User.id == HouseholdMember.user_id)
            .where(HouseholdMember.household_id == household_id)
        )
    }
    ledgers: dict[str, dict[UUID, MemberBalance]] = {}
    linked_households = linked_people_households(session, household_id)

    def row(currency: str, user_id: UUID) -> MemberBalance:
        ledger = ledgers.setdefault(currency, {})
        if user_id not in ledger:
            name, active = people.get(user_id, (None, False))
            ledger[user_id] = MemberBalance(
                user_id, name, active, linked_households.get(user_id)
            )
        return ledger[user_id]

    # Group money is settled within its group (specs/groups GR9).
    receipts = session.scalars(
        select(Receipt)
        .where(
            Receipt.household_id == household_id,
            Receipt.status == "approved",
            Receipt.group_id.is_(None),
        )
        .options(
            selectinload(Receipt.payments),
            selectinload(Receipt.items).selectinload(ReceiptItem.shares),
        )
    )
    for receipt in receipts:
        for payment in receipt.payments:
            row(receipt.currency, payment.user_id).paid += payment.amount
        for user_id, amount in receipt_consumption(receipt).items():
            row(receipt.currency, user_id).consumed += amount

    for settlement in list_settlements(session, household_id=household_id):
        if settlement.group_id is not None:
            continue
        row(
            settlement.currency, settlement.from_user_id
        ).settlements_sent += settlement.amount
        row(
            settlement.currency, settlement.to_user_id
        ).settlements_received += settlement.amount

    balances = []
    for currency in sorted(ledgers):
        for user_id, (_, active) in people.items():
            # Linked people appear only once they share something (X9).
            if active and user_id not in linked_households:
                row(currency, user_id)
        members = [
            balance
            for balance in ledgers[currency].values()
            if balance.is_active or balance.has_activity
        ]
        members.sort(key=lambda balance: (balance.display_name or "", balance.user_id))
        balances.append(CurrencyBalance(currency, members))
    return balances


@dataclass
class Counterpart:
    user_id: UUID
    display_name: str | None
    net: Decimal


@dataclass
class LinkedBalance:
    """Our people in another household's ledger (X10)."""

    household_id: UUID
    household_name: str
    currency: str
    ours: list[MemberBalance]
    counterparts: list[Counterpart]
    settlements: list[Settlement]


def _own_people(session: Session, household_id: UUID) -> set[UUID]:
    """People who belong (or belonged) to this household in their own right."""
    return set(
        session.scalars(
            select(HouseholdMember.user_id).where(
                HouseholdMember.household_id == household_id,
                HouseholdMember.role.in_(ACCESS_ROLES),
            )
        )
    )


def linked_balances(session: Session, *, household_id: UUID) -> list[LinkedBalance]:
    """What our people owe or are owed in linked households' ledgers (X10).

    Only our people's rows are returned in full. Of the other household we
    show just the names and nets of its people with the opposite sign: the
    ones to settle with.
    """
    ours = _own_people(session, household_id)
    result = []
    for other_id in ever_linked_household_ids(session, household_id):
        other = session.get(Household, other_id)
        theirs = _own_people(session, other_id)
        settlements = [
            settlement
            for settlement in list_settlements(session, household_id=other_id)
            if {settlement.from_user_id, settlement.to_user_id} & ours
            and settlement.group_id is None
        ]
        for balance in household_balances(session, household_id=other_id):
            mine = [
                member
                for member in balance.members
                if member.user_id in ours and member.has_activity
            ]
            if not mine:
                continue
            total = sum((member.net for member in mine), Decimal(0))
            counterparts = [
                Counterpart(member.user_id, member.display_name, member.net)
                for member in balance.members
                if member.user_id in theirs
                and member.user_id not in ours
                and member.net
                and (member.net > 0) == (total < 0)
            ]
            result.append(
                LinkedBalance(
                    household_id=other_id,
                    household_name=other.name if other else "",
                    currency=balance.currency,
                    ours=mine,
                    counterparts=counterparts,
                    settlements=[
                        s for s in settlements if s.currency == balance.currency
                    ],
                )
            )
    return result


def record_settlement(
    session: Session,
    *,
    household_id: UUID,
    ledger_household_id: UUID | None,
    actor_user_id: UUID,
    actor_is_admin: bool,
    from_user_id: UUID,
    to_user_id: UUID,
    amount: Decimal,
    currency: str,
    settled_on: date,
    note: str | None,
) -> Settlement:
    """Record a settle-up in our ledger, or in a linked household's (X11).

    In a linked household's ledger one party must be one of our people; the
    recorder is a party, or an owner/admin of our household.
    """
    if ledger_household_id is None or ledger_household_id == household_id:
        ledger_household_id = household_id
    elif ledger_household_id not in ever_linked_household_ids(session, household_id):
        raise SettlementValidationError("That household is not linked to yours")
    elif not {from_user_id, to_user_id} & _own_people(session, household_id):
        raise SettlementValidationError("One of the two must be from your household")
    return create_settlement(
        session,
        household_id=ledger_household_id,
        actor_user_id=actor_user_id,
        actor_is_admin=actor_is_admin,
        from_user_id=from_user_id,
        to_user_id=to_user_id,
        amount=amount,
        currency=currency,
        settled_on=settled_on,
        note=note,
    )


def _snapshot(settlement: Settlement) -> dict[str, object]:
    return {
        "from_user_id": str(settlement.from_user_id),
        "to_user_id": str(settlement.to_user_id),
        "amount": str(settlement.amount),
        "currency": settlement.currency,
        "settled_on": settlement.settled_on.isoformat(),
        "group_id": str(settlement.group_id) if settlement.group_id else None,
    }
