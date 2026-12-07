"""A `linked` membership never opens a household (specs/cross-household X6)."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import update

from app.api.dependencies import get_current_principal
from app.main import app
from app.models import AuthSession, Household, HouseholdMember, User, UserCredential
from app.services.auth import password_hash
from app.services.household import (
    HouseholdMemberNotFoundError,
    reset_member_password,
    update_member_role,
)
from tests.households import IsolatedHousehold

PASSWORD = "linked-household-password"


def _login_as(household: IsolatedHousehold, user_id: UUID) -> int:
    user = household.session.get(User, user_id)
    assert user is not None and user.email
    household.session.merge(
        UserCredential(user_id=user_id, password_hash=password_hash.hash(PASSWORD))
    )
    household.session.flush()
    app.dependency_overrides.pop(get_current_principal, None)
    response = household.client.post(
        "/auth/login", json={"email": user.email, "password": PASSWORD}
    )
    return response.status_code


def _other_household(household: IsolatedHousehold, *, linked: UUID) -> UUID:
    """Another household where `linked` has a linked membership."""
    session = household.session
    other = Household(name=f"Other {uuid4().hex[:6]}")
    session.add(other)
    session.flush()
    session.add(HouseholdMember(household_id=other.id, user_id=linked, role="linked"))
    session.flush()
    return other.id


def test_login_and_switching_ignore_linked_households(
    isolated_household: IsolatedHousehold,
) -> None:
    me = isolated_household.user_id
    other = _other_household(isolated_household, linked=me)
    client = isolated_household.client

    assert _login_as(isolated_household, me) == 200
    assert client.get("/auth/me").json()["household_id"] == str(
        isolated_household.household_id
    )
    listed = {h["household_id"] for h in client.get("/auth/households").json()}
    assert str(other) not in listed
    assert client.post(f"/auth/switch-household/{other}").status_code == 403


def test_a_session_pointing_at_a_linked_household_is_refused(
    isolated_household: IsolatedHousehold,
) -> None:
    me = isolated_household.user_id
    other = _other_household(isolated_household, linked=me)
    assert _login_as(isolated_household, me) == 200
    assert isolated_household.client.get("/receipts").status_code == 200

    isolated_household.session.execute(
        update(AuthSession).where(AuthSession.user_id == me).values(household_id=other)
    )
    isolated_household.session.flush()

    assert isolated_household.client.get("/receipts").status_code == 401
    assert isolated_household.client.get("/auth/me").status_code == 401


def test_someone_only_linked_cannot_log_in(
    isolated_household: IsolatedHousehold,
) -> None:
    linked_only = isolated_household.add_member(role="linked")

    assert _login_as(isolated_household, linked_only) == 401


@pytest.mark.parametrize("action", ["role", "password"])
def test_linked_people_get_no_role_or_password_here(
    isolated_household: IsolatedHousehold, action: str
) -> None:
    linked = isolated_household.add_member(role="linked")
    session = isolated_household.session
    household_id = isolated_household.household_id

    with pytest.raises(HouseholdMemberNotFoundError):
        if action == "role":
            update_member_role(
                session,
                household_id=household_id,
                actor_user_id=isolated_household.user_id,
                actor_role="owner",
                target_user_id=linked,
                new_role="owner",
            )
        else:
            reset_member_password(
                session, household_id=household_id, user_id=linked, password=PASSWORD
            )
