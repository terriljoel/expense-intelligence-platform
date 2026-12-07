"""Which household's spending a person's share is (specs/groups GR15).

Someone who belongs to several households chooses where their share of a
receipt counts. A share counts in exactly one household's dashboard:

1. the person's own choice for that receipt, if they still belong there;
2. else their default for the receipt's group, if they still belong there;
3. else the receipt's household, if they belong to it in their own right;
4. else (a linked person) their own household that is linked to the
   receipt's household: the active one first, then the one joined first.

Rules 3 and 4 are the cross-household rules (X13); without choices
nothing changes. Balances never depend on this (it is not a ledger).
"""

from collections.abc import Iterable
from decimal import Decimal
from uuid import UUID

from sqlalchemy import ColumnElement, exists, or_, select
from sqlalchemy.orm import Session

from app.models import (
    ExpenseGroupPerson,
    HouseholdMember,
    Receipt,
    ReceiptShareHousehold,
)
from app.models.household import ACCESS_ROLES
from app.services.household_link import LINKED_ROLE, ever_linked_household_ids
from app.services.settlement import receipt_consumption


class ShareHouseholdError(Exception):
    """The choice is not allowed (422)."""


class ShareHouseholdNotFoundError(Exception):
    """No such receipt or group with a share of this person (404)."""


def own_households(session: Session, user_id: UUID) -> list[UUID]:
    """Households this person can open (owner or member), active ones."""
    return list(
        session.scalars(
            select(HouseholdMember.household_id)
            .where(
                HouseholdMember.user_id == user_id,
                HouseholdMember.role.in_(ACCESS_ROLES),
                HouseholdMember.is_active.is_(True),
            )
            .order_by(HouseholdMember.joined_at, HouseholdMember.household_id)
        )
    )


def _check_choice(session: Session, user_id: UUID, household_id: UUID | None) -> None:
    if household_id is not None and household_id not in own_households(
        session, user_id
    ):
        raise ShareHouseholdError("You can only choose a household you belong to")


def set_receipt_share_household(
    session: Session, *, receipt_id: UUID, user_id: UUID, household_id: UUID | None
) -> None:
    """GR15: the person chooses where their share of this receipt counts."""
    receipt = session.get(Receipt, receipt_id)
    if receipt is None or receipt.status == "voided":
        raise ShareHouseholdNotFoundError
    if user_id not in receipt_consumption(receipt):
        raise ShareHouseholdNotFoundError
    _check_choice(session, user_id, household_id)
    choice = session.get(ReceiptShareHousehold, (receipt_id, user_id))
    if household_id is None:
        if choice is not None:
            session.delete(choice)
    elif choice is None:
        session.add(
            ReceiptShareHousehold(
                receipt_id=receipt_id, user_id=user_id, household_id=household_id
            )
        )
    else:
        choice.household_id = household_id
    session.flush()


def set_group_share_household(
    session: Session, *, group_id: UUID, user_id: UUID, household_id: UUID | None
) -> None:
    """GR15: the person's default for the bills of a group they are in."""
    person = session.get(ExpenseGroupPerson, (group_id, user_id))
    if person is None:
        raise ShareHouseholdNotFoundError
    _check_choice(session, user_id, household_id)
    person.share_household_id = household_id
    session.flush()


def receipt_choices(
    session: Session, receipt_ids: Iterable[UUID], user_id: UUID
) -> dict[UUID, UUID]:
    """This person's own choices (rule 1) for these receipts."""
    ids = list(receipt_ids)
    if not ids:
        return {}
    rows = session.execute(
        select(
            ReceiptShareHousehold.receipt_id, ReceiptShareHousehold.household_id
        ).where(
            ReceiptShareHousehold.receipt_id.in_(ids),
            ReceiptShareHousehold.user_id == user_id,
        )
    )
    return {receipt_id: household_id for receipt_id, household_id in rows}


def has_choices(session: Session, household_id: UUID) -> bool:
    """Whether any choice moves a share into or out of this household."""
    ours = select(Receipt.id).where(Receipt.household_id == household_id)
    return bool(
        session.scalar(
            select(
                exists().where(
                    or_(
                        ReceiptShareHousehold.household_id == household_id,
                        ReceiptShareHousehold.receipt_id.in_(ours),
                    )
                )
                | exists().where(
                    ExpenseGroupPerson.share_household_id.is_not(None),
                    or_(
                        ExpenseGroupPerson.share_household_id == household_id,
                        ExpenseGroupPerson.group_id.in_(
                            select(Receipt.group_id).where(
                                Receipt.household_id == household_id
                            )
                        ),
                    ),
                )
            )
        )
    )


def candidate_receipts_filter(
    session: Session, household_id: UUID
) -> ColumnElement[bool]:
    """Receipts whose shares may count here: ours, linked households', and
    those whose people chose this household (GR15)."""
    chosen_groups = select(ExpenseGroupPerson.group_id).where(
        ExpenseGroupPerson.share_household_id == household_id
    )
    chosen_receipts = select(ReceiptShareHousehold.receipt_id).where(
        ReceiptShareHousehold.household_id == household_id
    )
    return or_(
        Receipt.household_id.in_(
            [household_id, *ever_linked_household_ids(session, household_id)]
        ),
        Receipt.id.in_(chosen_receipts),
        Receipt.group_id.in_(chosen_groups),
    )


def share_households(
    session: Session,
    receipts: list[Receipt],
    consumption: dict[UUID, dict[UUID, Decimal]],
) -> dict[tuple[UUID, UUID], UUID | None]:
    """For each (receipt, person) with a share: the household it counts in."""
    people = {user_id for shares in consumption.values() for user_id in shares}
    if not people:
        return {}
    memberships: dict[UUID, list[tuple[UUID, str, bool]]] = {}
    for household_id, user_id, role, active in session.execute(
        select(
            HouseholdMember.household_id,
            HouseholdMember.user_id,
            HouseholdMember.role,
            HouseholdMember.is_active,
        )
        .where(HouseholdMember.user_id.in_(people))
        .order_by(
            HouseholdMember.is_active.desc(),
            HouseholdMember.joined_at,
            HouseholdMember.household_id,
        )
    ):
        memberships.setdefault(user_id, []).append((household_id, role, active))

    def real(user_id: UUID) -> list[UUID]:
        return [h for h, role, _ in memberships.get(user_id, []) if role != LINKED_ROLE]

    def belongs(user_id: UUID, household_id: UUID | None) -> bool:
        return household_id is not None and any(
            h == household_id and role in ACCESS_ROLES and active
            for h, role, active in memberships.get(user_id, [])
        )

    receipt_ids = [r.id for r in receipts]
    choices = {
        (receipt_id, user_id): household_id
        for receipt_id, user_id, household_id in session.execute(
            select(
                ReceiptShareHousehold.receipt_id,
                ReceiptShareHousehold.user_id,
                ReceiptShareHousehold.household_id,
            ).where(ReceiptShareHousehold.receipt_id.in_(receipt_ids))
        )
    }
    group_ids = {r.group_id for r in receipts if r.group_id is not None}
    defaults = (
        {
            (group_id, user_id): household_id
            for group_id, user_id, household_id in session.execute(
                select(
                    ExpenseGroupPerson.group_id,
                    ExpenseGroupPerson.user_id,
                    ExpenseGroupPerson.share_household_id,
                ).where(
                    ExpenseGroupPerson.group_id.in_(group_ids),
                    ExpenseGroupPerson.share_household_id.is_not(None),
                )
            )
        }
        if group_ids
        else {}
    )
    linked: dict[UUID, set[UUID]] = {}

    result: dict[tuple[UUID, UUID], UUID | None] = {}
    for receipt in receipts:
        for user_id in consumption.get(receipt.id, {}):
            chosen = choices.get((receipt.id, user_id))
            if chosen is None and receipt.group_id is not None:
                chosen = defaults.get((receipt.group_id, user_id))
            if belongs(user_id, chosen):
                result[(receipt.id, user_id)] = chosen
                continue
            own = real(user_id)
            if receipt.household_id in own:
                result[(receipt.id, user_id)] = receipt.household_id
                continue
            if receipt.household_id not in linked:
                linked[receipt.household_id] = set(
                    ever_linked_household_ids(session, receipt.household_id)
                )
            result[(receipt.id, user_id)] = next(
                (h for h in own if h in linked[receipt.household_id]), None
            )
    return result
