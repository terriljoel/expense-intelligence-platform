"""Links between households (specs/cross-household/spec.md X1-X5, X15).

An accepted link gives every person who can open one household (owner or
member) a `linked` membership in the other, so splits, balances and
settle-ups work for them as for guests. The `linked` memberships are not
stored per link: `sync_linked_memberships` recomputes them from the
accepted links, so a person reachable through two links is handled once.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    ExpenseGroup,
    ExpenseGroupPerson,
    Household,
    HouseholdLink,
    HouseholdMember,
    User,
)
from app.models.household import ACCESS_ROLES
from app.services.receipt import record_audit_event

LINKED_ROLE = "linked"


class HouseholdLinkNotFoundError(Exception):
    """The link does not exist or is not visible to this household."""


class HouseholdLinkForbiddenError(Exception):
    """This person may not change the link."""


class HouseholdLinkConflictError(Exception):
    """The link is not in a state that allows the change."""


@dataclass(frozen=True)
class LinkView:
    """A link as one household sees it."""

    link: HouseholdLink
    direction: str  # "outgoing" (we asked) or "incoming" (we were asked)
    other_household_id: UUID | None
    other_household_name: str | None
    requested_by_name: str | None


def linked_household_ids(session: Session, household_id: UUID) -> list[UUID]:
    """Households with an accepted link to this one."""
    rows = session.execute(
        select(
            HouseholdLink.requester_household_id, HouseholdLink.target_household_id
        ).where(
            HouseholdLink.status == "accepted",
            or_(
                HouseholdLink.requester_household_id == household_id,
                HouseholdLink.target_household_id == household_id,
            ),
        )
    ).all()
    return [
        target if requester == household_id else requester
        for requester, target in rows
        if target is not None
    ]


def ever_linked_household_ids(session: Session, household_id: UUID) -> list[UUID]:
    """Households linked to this one now or before (their history stays, X5)."""
    rows = session.execute(
        select(
            HouseholdLink.requester_household_id, HouseholdLink.target_household_id
        ).where(
            HouseholdLink.status.in_(("accepted", "unlinked")),
            or_(
                HouseholdLink.requester_household_id == household_id,
                HouseholdLink.target_household_id == household_id,
            ),
        )
    ).all()
    others = {
        target if requester == household_id else requester
        for requester, target in rows
        if target is not None
    }
    return sorted(others)


def linked_people_households(session: Session, household_id: UUID) -> dict[UUID, str]:
    """For each linked person of this household: the name of their own household."""
    others = ever_linked_household_ids(session, household_id)
    if not others:
        return {}
    linked = set(
        session.scalars(
            select(HouseholdMember.user_id).where(
                HouseholdMember.household_id == household_id,
                HouseholdMember.role == LINKED_ROLE,
            )
        )
    )
    result: dict[UUID, str] = {}
    rows = session.execute(
        select(HouseholdMember.user_id, Household.name)
        .join(Household, Household.id == HouseholdMember.household_id)
        .where(
            HouseholdMember.household_id.in_(others),
            HouseholdMember.user_id.in_(linked),
            HouseholdMember.role.in_(ACCESS_ROLES),
        )
        .order_by(HouseholdMember.is_active.desc(), Household.name)
    )
    for user_id, name in rows:
        result.setdefault(user_id, name)
    return result


def sync_linked_memberships(session: Session, household_id: UUID) -> None:
    """Make this household's `linked` memberships match its accepted links (X3-X5).

    Everyone who can open a linked household gets an active `linked`
    membership here, unless they already belong here in their own right.
    Everyone else's `linked` membership is deactivated; history stays.
    """
    others = linked_household_ids(session, household_id)
    wanted: set[UUID] = set()
    if others:
        wanted = set(
            session.scalars(
                select(HouseholdMember.user_id).where(
                    HouseholdMember.household_id.in_(others),
                    HouseholdMember.is_active.is_(True),
                    HouseholdMember.role.in_(ACCESS_ROLES),
                )
            )
        )
    existing = {
        membership.user_id: membership
        for membership in session.scalars(
            select(HouseholdMember).where(HouseholdMember.household_id == household_id)
        )
    }
    for user_id, membership in existing.items():
        if membership.role == LINKED_ROLE:
            membership.is_active = user_id in wanted
    for user_id in wanted - existing.keys():
        session.add(
            HouseholdMember(
                household_id=household_id, user_id=user_id, role=LINKED_ROLE
            )
        )
    session.flush()


def sync_links_after_membership_change(session: Session, household_id: UUID) -> None:
    """Someone joined or left `household_id`: update the households linked to it (X4)."""
    for other in linked_household_ids(session, household_id):
        sync_linked_memberships(session, other)


def request_link(
    session: Session, *, household_id: UUID, actor_user_id: UUID, email: str
) -> None:
    """Ask the person with `email` to link their household with ours (X1).

    The answer never tells whether the email has an account. A repeated
    request while one is pending changes nothing.
    """
    pending = session.scalar(
        select(HouseholdLink.id).where(
            HouseholdLink.requester_household_id == household_id,
            HouseholdLink.invited_email == email,
            HouseholdLink.status == "pending",
        )
    )
    if pending is not None:
        return
    link = HouseholdLink(
        requester_household_id=household_id,
        requested_by_user_id=actor_user_id,
        invited_email=email,
    )
    session.add(link)
    session.flush()
    _audit(session, link, household_id, actor_user_id, "link_requested")


def _audit(
    session: Session,
    link: HouseholdLink,
    household_id: UUID,
    actor_user_id: UUID,
    event_type: str,
    extra: dict[str, object] | None = None,
) -> None:
    record_audit_event(
        session,
        household_id=household_id,
        actor_user_id=actor_user_id,
        event_type=event_type,
        event_data={
            "link_id": str(link.id),
            "requester_household_id": str(link.requester_household_id),
            "target_household_id": (
                str(link.target_household_id) if link.target_household_id else None
            ),
            **(extra or {}),
        },
    )


def _audit_both(
    session: Session, link: HouseholdLink, actor_user_id: UUID, event_type: str
) -> None:
    """X15: a link event is recorded in each household it concerns."""
    _audit(session, link, link.requester_household_id, actor_user_id, event_type)
    if link.target_household_id is not None:
        _audit(session, link, link.target_household_id, actor_user_id, event_type)


def _member_emails(household_id: UUID) -> Select[tuple[str]]:
    """Emails of the people who can open this household."""
    return (
        select(func.lower(User.email))
        .join(HouseholdMember, HouseholdMember.user_id == User.id)
        .where(
            HouseholdMember.household_id == household_id,
            HouseholdMember.is_active.is_(True),
            HouseholdMember.role.in_(ACCESS_ROLES),
            User.email.is_not(None),
        )
    )


def _is_incoming(session: Session, link: HouseholdLink, household_id: UUID) -> bool:
    """A pending request addressed to someone in this household (X2)."""
    if link.status != "pending" or link.requester_household_id == household_id:
        return False
    return link.invited_email in set(session.scalars(_member_emails(household_id)))


def list_links(session: Session, *, household_id: UUID) -> list[LinkView]:
    """Outgoing requests, incoming requests and links of this household (X2)."""
    links = session.scalars(
        select(HouseholdLink)
        .where(
            or_(
                HouseholdLink.requester_household_id == household_id,
                HouseholdLink.target_household_id == household_id,
                and_(
                    HouseholdLink.status == "pending",
                    HouseholdLink.invited_email.in_(_member_emails(household_id)),
                ),
            ),
            HouseholdLink.status.in_(("pending", "accepted")),
        )
        .order_by(HouseholdLink.created_at.desc())
    ).all()
    names = {
        household.id: household.name
        for household in session.scalars(
            select(Household).where(
                Household.id.in_(
                    {link.requester_household_id for link in links}
                    | {
                        link.target_household_id
                        for link in links
                        if link.target_household_id
                    }
                )
            )
        )
    }
    requesters = {
        user.id: user.display_name
        for user in session.scalars(
            select(User).where(
                User.id.in_({link.requested_by_user_id for link in links})
            )
        )
    }
    views = []
    for link in links:
        outgoing = link.requester_household_id == household_id
        other = link.target_household_id if outgoing else link.requester_household_id
        views.append(
            LinkView(
                link=link,
                direction="outgoing" if outgoing else "incoming",
                other_household_id=other,
                other_household_name=names.get(other) if other else None,
                requested_by_name=requesters.get(link.requested_by_user_id),
            )
        )
    return views


def _get_link(session: Session, link_id: UUID) -> HouseholdLink:
    link = session.get(HouseholdLink, link_id, with_for_update=True)
    if link is None:
        raise HouseholdLinkNotFoundError
    return link


def accept_link(
    session: Session, *, link_id: UUID, household_id: UUID, actor_user_id: UUID
) -> HouseholdLink:
    """An owner/admin accepts an incoming request for their household (X3)."""
    link = _get_link(session, link_id)
    if not _is_incoming(session, link, household_id):
        raise HouseholdLinkNotFoundError
    if household_id in linked_household_ids(session, link.requester_household_id):
        raise HouseholdLinkConflictError
    link.target_household_id = household_id
    link.status = "accepted"
    link.responded_by_user_id = actor_user_id
    link.responded_at = datetime.now(UTC)
    try:
        with session.begin_nested():
            session.flush()
    except IntegrityError as exc:  # a link between the two was accepted meanwhile
        raise HouseholdLinkConflictError from exc
    sync_linked_memberships(session, household_id)
    sync_linked_memberships(session, link.requester_household_id)
    _audit_both(session, link, actor_user_id, "link_accepted")
    return link


def decline_link(
    session: Session, *, link_id: UUID, household_id: UUID, actor_user_id: UUID
) -> None:
    """An owner/admin declines an incoming request (X3)."""
    link = _get_link(session, link_id)
    if not _is_incoming(session, link, household_id):
        raise HouseholdLinkNotFoundError
    link.status = "declined"
    link.responded_by_user_id = actor_user_id
    link.responded_at = datetime.now(UTC)
    session.flush()
    _audit(session, link, household_id, actor_user_id, "link_declined")
    # The decliner is not a member of the asking household, and audit actors
    # must be members there: record it under the person who asked, naming
    # the household that declined.
    _audit(
        session,
        link,
        link.requester_household_id,
        link.requested_by_user_id,
        "link_declined",
        {"declined_by_household_id": str(household_id)},
    )


def cancel_link(
    session: Session,
    *,
    link_id: UUID,
    household_id: UUID,
    actor_user_id: UUID,
    is_admin: bool,
) -> None:
    """The requester, or an owner/admin of their household, withdraws a request."""
    link = _get_link(session, link_id)
    if link.requester_household_id != household_id or link.status != "pending":
        raise HouseholdLinkNotFoundError
    if not is_admin and link.requested_by_user_id != actor_user_id:
        raise HouseholdLinkForbiddenError
    link.status = "cancelled"
    link.responded_by_user_id = actor_user_id
    link.responded_at = datetime.now(UTC)
    session.flush()
    _audit(session, link, household_id, actor_user_id, "link_cancelled")


def unlink(
    session: Session, *, link_id: UUID, household_id: UUID, actor_user_id: UUID
) -> None:
    """An owner/admin of either household ends an accepted link (X5)."""
    link = _get_link(session, link_id)
    if link.status != "accepted" or household_id not in (
        link.requester_household_id,
        link.target_household_id,
    ):
        raise HouseholdLinkNotFoundError
    assert link.target_household_id is not None
    if _share_open_group(
        session, link.requester_household_id, link.target_household_id
    ):
        raise HouseholdLinkConflictError
    link.status = "unlinked"
    link.unlinked_by_user_id = actor_user_id
    link.unlinked_at = datetime.now(UTC)
    session.flush()
    sync_linked_memberships(session, link.requester_household_id)
    sync_linked_memberships(session, link.target_household_id)
    _audit_both(session, link, actor_user_id, "link_unlinked")


def _share_open_group(session: Session, first: UUID, second: UUID) -> bool:
    """specs/groups GR11: an open group of one has people of the other."""
    for home, other in ((first, second), (second, first)):
        theirs = select(HouseholdMember.user_id).where(
            HouseholdMember.household_id == other,
            HouseholdMember.role.in_(ACCESS_ROLES),
        )
        found = session.scalar(
            select(ExpenseGroup.id)
            .join(ExpenseGroupPerson, ExpenseGroupPerson.group_id == ExpenseGroup.id)
            .join(
                HouseholdMember,
                (HouseholdMember.household_id == ExpenseGroupPerson.household_id)
                & (HouseholdMember.user_id == ExpenseGroupPerson.user_id),
            )
            .where(
                ExpenseGroup.household_id == home,
                ExpenseGroup.status == "open",
                HouseholdMember.role == LINKED_ROLE,
                ExpenseGroupPerson.user_id.in_(theirs),
            )
            .limit(1)
        )
        if found is not None:
            return True
    return False
