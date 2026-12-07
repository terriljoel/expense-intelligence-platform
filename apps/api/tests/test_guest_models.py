"""Database guarantees for guest members (spec: specs/guest-members/spec.md)."""

from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from app.models import AuditEvent, HouseholdMember, User
from tests.households import IsolatedHousehold


def _guest(household: IsolatedHousehold) -> User:
    guest = User(auth_subject=f"guest:{uuid4()}", display_name="Sam")
    household.session.add(guest)
    household.session.flush()
    household.session.add(
        HouseholdMember(
            household_id=household.household_id, user_id=guest.id, role="guest"
        )
    )
    household.session.flush()
    return guest


def test_guest_role_is_allowed(isolated_household: IsolatedHousehold) -> None:
    guest = _guest(isolated_household)

    assert guest.email is None


def test_unknown_role_is_still_rejected(isolated_household: IsolatedHousehold) -> None:
    session = isolated_household.session
    user = User(auth_subject=f"guest:{uuid4()}", display_name="Kim")
    session.add(user)
    session.flush()
    savepoint = session.begin_nested()
    session.add(
        HouseholdMember(
            household_id=isolated_household.household_id,
            user_id=user.id,
            role="visitor",
        )
    )
    with pytest.raises(IntegrityError):
        session.flush()
    savepoint.rollback()


@pytest.mark.parametrize(
    "event_type", ["guest_added", "guest_renamed", "guest_removed"]
)
def test_guest_events_need_no_receipt_or_settlement(
    isolated_household: IsolatedHousehold, event_type: str
) -> None:
    guest = _guest(isolated_household)
    event = AuditEvent(
        household_id=isolated_household.household_id,
        actor_user_id=isolated_household.user_id,
        event_type=event_type,
        event_data={"guest_id": str(guest.id)},
    )
    isolated_household.session.add(event)
    isolated_household.session.flush()

    assert event.receipt_id is None and event.settlement_id is None


def test_other_events_still_need_a_subject(
    isolated_household: IsolatedHousehold,
) -> None:
    session = isolated_household.session
    savepoint = session.begin_nested()
    session.add(
        AuditEvent(
            household_id=isolated_household.household_id,
            actor_user_id=isolated_household.user_id,
            event_type="item_added",
        )
    )
    with pytest.raises(IntegrityError):
        session.flush()
    savepoint.rollback()
