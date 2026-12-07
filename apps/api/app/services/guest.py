"""Guest members: named people without a login (spec specs/guest-members/spec.md).

A guest is a ``User`` with no email and no credential, so login is
impossible, plus a ``household_members`` row with role ``guest``. Splits,
payments, balances and settle-ups treat guests like members.
"""

from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import HouseholdMember, User
from app.services.receipt import record_audit_event

GUEST_ROLE = "guest"


class GuestNotFoundError(Exception):
    """Not an active guest of this household (HTTP 404)."""


class GuestNameConflictError(Exception):
    """Another active person in the household has this name (HTTP 409)."""


def add_guest(
    session: Session, *, household_id: UUID, actor_user_id: UUID, display_name: str
) -> tuple[HouseholdMember, User]:
    """Create a guest in the household (G1, G10)."""
    _ensure_name_free(session, household_id, display_name)
    user = User(auth_subject=f"guest:{uuid4()}", display_name=display_name)
    session.add(user)
    session.flush()
    membership = HouseholdMember(
        household_id=household_id, user_id=user.id, role=GUEST_ROLE
    )
    session.add(membership)
    session.flush()
    session.refresh(membership)
    _audit(
        session,
        household_id,
        actor_user_id,
        "guest_added",
        {"guest_id": str(user.id), "display_name": display_name},
    )
    return membership, user


def rename_guest(
    session: Session,
    *,
    household_id: UUID,
    actor_user_id: UUID,
    guest_id: UUID,
    display_name: str,
) -> tuple[HouseholdMember, User]:
    """Rename an active guest (G3, G10)."""
    membership, user = _active_guest(session, household_id, guest_id)
    if user.display_name != display_name:
        _ensure_name_free(session, household_id, display_name, except_user=guest_id)
        old = user.display_name
        user.display_name = display_name
        session.flush()
        _audit(
            session,
            household_id,
            actor_user_id,
            "guest_renamed",
            {"guest_id": str(guest_id), "old": old, "new": display_name},
        )
    return membership, user


def remove_guest(
    session: Session, *, household_id: UUID, actor_user_id: UUID, guest_id: UUID
) -> None:
    """Deactivate a guest; their history and balance stay (G4, G10)."""
    membership, user = _active_guest(session, household_id, guest_id)
    membership.is_active = False
    session.flush()
    _audit(
        session,
        household_id,
        actor_user_id,
        "guest_removed",
        {"guest_id": str(guest_id), "display_name": user.display_name},
    )


def get_active_guest(session: Session, *, household_id: UUID, guest_id: UUID) -> User:
    """The active guest's user, or ``GuestNotFoundError`` (G7, G11)."""
    return _active_guest(session, household_id, guest_id)[1]


def _active_guest(
    session: Session, household_id: UUID, guest_id: UUID
) -> tuple[HouseholdMember, User]:
    row = session.execute(
        select(HouseholdMember, User)
        .join(User, User.id == HouseholdMember.user_id)
        .where(
            HouseholdMember.household_id == household_id,
            HouseholdMember.user_id == guest_id,
            HouseholdMember.role == GUEST_ROLE,
            HouseholdMember.is_active.is_(True),
        )
        .with_for_update(of=HouseholdMember)
    ).one_or_none()
    if row is None:
        raise GuestNotFoundError
    return row[0], row[1]


def _ensure_name_free(
    session: Session,
    household_id: UUID,
    display_name: str,
    *,
    except_user: UUID | None = None,
) -> None:
    statement = (
        select(User.id)
        .join(HouseholdMember, HouseholdMember.user_id == User.id)
        .where(
            HouseholdMember.household_id == household_id,
            HouseholdMember.is_active.is_(True),
            func.lower(User.display_name) == display_name.lower(),
        )
    )
    if except_user is not None:
        statement = statement.where(User.id != except_user)
    if session.scalar(statement.limit(1)) is not None:
        raise GuestNameConflictError


def _audit(
    session: Session,
    household_id: UUID,
    actor_user_id: UUID,
    event_type: str,
    event_data: dict[str, object],
) -> None:
    record_audit_event(
        session,
        household_id=household_id,
        actor_user_id=actor_user_id,
        event_type=event_type,
        event_data=event_data,
    )
