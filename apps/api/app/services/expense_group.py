"""Expense groups: trips, events, shared costs (specs/groups/spec.md).

A group belongs to the household that created it (its home household). Its
people are memberships of that household: members, guests and the `linked`
people of linked households. So the existing composite foreign keys hold,
and someone who belongs to two households is still one person in a group.
"""

from dataclasses import dataclass
from datetime import date
from uuid import UUID

from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.orm import Session

from app.models import (
    ExpenseGroup,
    ExpenseGroupPerson,
    Household,
    HouseholdMember,
    Receipt,
    Settlement,
    User,
)
from app.models.household import ACCESS_ROLES
from app.services.group_balance import group_nets
from app.services.household_link import linked_people_households
from app.services.receipt import record_audit_event


class ExpenseGroupNotFoundError(Exception):
    """The group does not exist or is not visible to this person."""


class ExpenseGroupForbiddenError(Exception):
    """This person may not change the group."""


class ExpenseGroupConflictError(Exception):
    """The group is not in a state that allows the change."""


class ExpenseGroupValidationError(Exception):
    """The request breaks a rule of groups (422)."""


@dataclass(frozen=True)
class GroupActor:
    """Who is acting: the request principal, reduced to what groups need."""

    user_id: UUID
    household_id: UUID
    is_admin: bool  # owner/global admin of `household_id`


@dataclass(frozen=True)
class GroupPersonView:
    user_id: UUID
    display_name: str | None
    household_name: str | None  # the household they belong to in their own right
    role: str  # their membership in the home household: owner, member, guest, linked
    is_active: bool
    is_manager: bool


@dataclass(frozen=True)
class GroupView:
    group: ExpenseGroup
    household_name: str
    people: list[GroupPersonView]
    can_manage: bool
    my_share_household_id: UUID | None = None  # GR15


def can_manage(group: ExpenseGroup, actor: GroupActor) -> bool:
    """GR2/GR10: the manager, or an owner/admin of the home household."""
    return actor.user_id == group.manager_user_id or (
        actor.is_admin and actor.household_id == group.household_id
    )


def _is_person(session: Session, group_id: UUID, user_id: UUID) -> bool:
    return (
        session.scalar(
            select(ExpenseGroupPerson.user_id).where(
                ExpenseGroupPerson.group_id == group_id,
                ExpenseGroupPerson.user_id == user_id,
            )
        )
        is not None
    )


def get_group(
    session: Session, *, group_id: UUID, actor: GroupActor, for_update: bool = False
) -> ExpenseGroup:
    """GR3: visible to its people and to owners/admins of its home household."""
    group = session.get(ExpenseGroup, group_id, with_for_update=for_update)
    if group is None:
        raise ExpenseGroupNotFoundError
    if not (
        _is_person(session, group.id, actor.user_id)
        or (actor.is_admin and actor.household_id == group.household_id)
    ):
        raise ExpenseGroupNotFoundError
    return group


def _audit(
    session: Session,
    group: ExpenseGroup,
    actor_user_id: UUID,
    event_type: str,
    extra: dict[str, object] | None = None,
) -> None:
    """GR12: group events are recorded in the home household."""
    record_audit_event(
        session,
        household_id=group.household_id,
        actor_user_id=actor_user_id,
        event_type=event_type,
        event_data={"group_id": str(group.id), "name": group.name, **(extra or {})},
    )


def create_group(
    session: Session,
    *,
    actor: GroupActor,
    actor_role: str,
    name: str,
    kind: str,
    currency: str,
    starts_on: date | None,
    ends_on: date | None,
) -> ExpenseGroup:
    """GR1: an owner or member creates a group with themselves in it."""
    if actor_role not in ACCESS_ROLES and not actor.is_admin:
        raise ExpenseGroupForbiddenError
    if starts_on and ends_on and ends_on < starts_on:
        raise ExpenseGroupValidationError("The end date is before the start date")
    group = ExpenseGroup(
        household_id=actor.household_id,
        name=name,
        kind=kind,
        currency=currency,
        starts_on=starts_on,
        ends_on=ends_on,
        manager_user_id=actor.user_id,
        created_by_user_id=actor.user_id,
    )
    session.add(group)
    session.flush()
    session.add(
        ExpenseGroupPerson(
            group_id=group.id, household_id=group.household_id, user_id=actor.user_id
        )
    )
    session.flush()
    session.refresh(group)
    _audit(session, group, actor.user_id, "group_created", {"kind": kind})
    return group


def update_group(
    session: Session,
    *,
    group_id: UUID,
    actor: GroupActor,
    changes: dict[str, object],
) -> ExpenseGroup:
    """Rename a group or change its kind or dates (manager or home admin)."""
    group = get_group(session, group_id=group_id, actor=actor, for_update=True)
    if not can_manage(group, actor):
        raise ExpenseGroupForbiddenError
    for field in ("name", "kind", "starts_on", "ends_on"):
        if field in changes:
            setattr(group, field, changes[field])
    if group.starts_on and group.ends_on and group.ends_on < group.starts_on:
        raise ExpenseGroupValidationError("The end date is before the start date")
    session.flush()
    session.refresh(group)
    _audit(session, group, actor.user_id, "group_updated", {"fields": sorted(changes)})
    return group


def list_groups(session: Session, *, actor: GroupActor) -> list[ExpenseGroup]:
    """GR3: groups I am in (from any household), and my household's if I am admin."""
    mine = select(ExpenseGroupPerson.group_id).where(
        ExpenseGroupPerson.user_id == actor.user_id
    )
    condition: ColumnElement[bool] = ExpenseGroup.id.in_(mine)
    if actor.is_admin:
        condition = or_(condition, ExpenseGroup.household_id == actor.household_id)
    return list(
        session.scalars(
            select(ExpenseGroup)
            .where(condition)
            .order_by(
                ExpenseGroup.status,  # open before closed
                ExpenseGroup.starts_on.desc().nulls_last(),
                ExpenseGroup.created_at.desc(),
            )
        )
    )


def own_household_names(session: Session, household_id: UUID) -> dict[UUID, str]:
    """For each person of the home household: the household they belong to."""
    home = session.get(Household, household_id)
    names = (
        {
            user_id: home.name
            for user_id in session.scalars(
                select(HouseholdMember.user_id).where(
                    HouseholdMember.household_id == household_id,
                    HouseholdMember.role.in_((*ACCESS_ROLES, "guest")),
                )
            )
        }
        if home
        else {}
    )
    names.update(linked_people_households(session, household_id))
    return names


def _people(
    session: Session, group: ExpenseGroup, user_ids: set[UUID] | None = None
) -> list[GroupPersonView]:
    """People of the home household; by default those in the group."""
    query = (
        select(HouseholdMember, User)
        .join(User, User.id == HouseholdMember.user_id)
        .where(HouseholdMember.household_id == group.household_id)
    )
    if user_ids is None:
        query = query.join(
            ExpenseGroupPerson,
            (ExpenseGroupPerson.household_id == HouseholdMember.household_id)
            & (ExpenseGroupPerson.user_id == HouseholdMember.user_id)
            & (ExpenseGroupPerson.group_id == group.id),
        )
    else:
        query = query.where(HouseholdMember.user_id.in_(user_ids))
    households = own_household_names(session, group.household_id)
    people = [
        GroupPersonView(
            user_id=user.id,
            display_name=user.display_name,
            household_name=households.get(user.id),
            role=membership.role,
            is_active=membership.is_active,
            is_manager=user.id == group.manager_user_id,
        )
        for membership, user in session.execute(query)
    ]
    # Grouped by household, the home household first, then by name.
    home = households.get(group.manager_user_id)
    people.sort(
        key=lambda p: (
            p.household_name != home,
            p.household_name or "",
            p.display_name or "",
            p.user_id,
        )
    )
    return people


def group_view(session: Session, group: ExpenseGroup, actor: GroupActor) -> GroupView:
    home = session.get(Household, group.household_id)
    me = session.get(ExpenseGroupPerson, (group.id, actor.user_id))
    return GroupView(
        group=group,
        household_name=home.name if home else "",
        people=_people(session, group),
        can_manage=can_manage(group, actor),
        my_share_household_id=me.share_household_id if me else None,
    )


def group_candidates(
    session: Session, *, group_id: UUID, actor: GroupActor
) -> list[GroupPersonView]:
    """GR2: who can still be added: active people of the home household."""
    group = get_group(session, group_id=group_id, actor=actor)
    if not can_manage(group, actor):
        raise ExpenseGroupForbiddenError
    already = set(
        session.scalars(
            select(ExpenseGroupPerson.user_id).where(
                ExpenseGroupPerson.group_id == group.id
            )
        )
    )
    available = set(
        session.scalars(
            select(HouseholdMember.user_id).where(
                HouseholdMember.household_id == group.household_id,
                HouseholdMember.is_active.is_(True),
            )
        )
    )
    return _people(session, group, available - already)


def _require_open(group: ExpenseGroup) -> None:
    if group.status != "open":
        raise ExpenseGroupConflictError("The group is closed")


def add_person(
    session: Session, *, group_id: UUID, actor: GroupActor, user_id: UUID
) -> None:
    """GR2: add an active member, guest or linked person of the home household."""
    group = get_group(session, group_id=group_id, actor=actor, for_update=True)
    if not can_manage(group, actor):
        raise ExpenseGroupForbiddenError
    _require_open(group)
    membership = session.get(HouseholdMember, (group.household_id, user_id))
    if membership is None or not membership.is_active:
        raise ExpenseGroupValidationError(
            "Only people of this household or of a linked household can join"
        )
    if _is_person(session, group.id, user_id):
        return
    session.add(
        ExpenseGroupPerson(
            group_id=group.id, household_id=group.household_id, user_id=user_id
        )
    )
    session.flush()
    _audit(
        session, group, actor.user_id, "group_person_added", {"user_id": str(user_id)}
    )


def remove_person(
    session: Session, *, group_id: UUID, actor: GroupActor, user_id: UUID
) -> None:
    """GR2: remove someone whose group balance is settled; never the manager."""
    group = get_group(session, group_id=group_id, actor=actor, for_update=True)
    if not can_manage(group, actor):
        raise ExpenseGroupForbiddenError
    _require_open(group)
    person = session.get(ExpenseGroupPerson, (group.id, user_id))
    if person is None:
        raise ExpenseGroupNotFoundError
    if user_id == group.manager_user_id:
        raise ExpenseGroupConflictError("The group's manager cannot be removed")
    if group_nets(session, group.id).get(user_id):
        raise ExpenseGroupConflictError("This person's group balance is not settled")
    session.delete(person)
    session.flush()
    _audit(
        session,
        group,
        actor.user_id,
        "group_person_removed",
        {"user_id": str(user_id)},
    )


def set_status(
    session: Session, *, group_id: UUID, actor: GroupActor, status: str
) -> ExpenseGroup:
    """GR10: close (no new bills or people) or reopen a group."""
    group = get_group(session, group_id=group_id, actor=actor, for_update=True)
    if not can_manage(group, actor):
        raise ExpenseGroupForbiddenError
    if group.status == status:
        return group
    group.status = status
    session.flush()
    session.refresh(group)
    _audit(
        session,
        group,
        actor.user_id,
        "group_closed" if status == "closed" else "group_reopened",
    )
    return group


def delete_group(session: Session, *, group_id: UUID, actor: GroupActor) -> None:
    """GR10: only a group without bills or settle-ups can be deleted."""
    group = get_group(session, group_id=group_id, actor=actor, for_update=True)
    if not can_manage(group, actor):
        raise ExpenseGroupForbiddenError
    used = session.scalar(
        select(Receipt.id).where(Receipt.group_id == group.id).limit(1)
    ) or session.scalar(
        select(Settlement.id).where(Settlement.group_id == group.id).limit(1)
    )
    if used is not None:
        raise ExpenseGroupConflictError("A group with bills cannot be deleted")
    _audit(session, group, actor.user_id, "group_deleted")
    session.delete(group)
    session.flush()
