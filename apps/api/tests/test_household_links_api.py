"""Linking households (specs/cross-household/spec.md X1-X5, X15)."""

from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import select

from app.models import AuditEvent, Household, HouseholdLink, HouseholdMember, User
from app.services.invitation import accept_existing_user_invitation, create_invitation
from tests.households import IsolatedHousehold


@dataclass(frozen=True)
class Other:
    household_id: UUID
    owner: UUID
    owner_email: str
    member: UUID
    guest: UUID


def _person(household: IsolatedHousehold, household_id: UUID, role: str) -> UUID:
    session = household.session
    email = None if role == "guest" else f"{uuid4()}@example.test"
    user = User(auth_subject=f"links-test:{uuid4()}", email=email, display_name=role)
    session.add(user)
    session.flush()
    session.add(HouseholdMember(household_id=household_id, user_id=user.id, role=role))
    session.flush()
    return user.id


def _other(household: IsolatedHousehold, name: str = "Müller") -> Other:
    session = household.session
    other = Household(name=f"{name} {uuid4().hex[:6]}")
    session.add(other)
    session.flush()
    owner = _person(household, other.id, "owner")
    owner_user = session.get(User, owner)
    assert owner_user is not None and owner_user.email
    return Other(
        household_id=other.id,
        owner=owner,
        owner_email=owner_user.email,
        member=_person(household, other.id, "member"),
        guest=_person(household, other.id, "guest"),
    )


def _as_other(household: IsolatedHousehold, other: Other, role: str = "owner") -> None:
    user = other.owner if role == "owner" else other.member
    household.act_as(role, user_id=user, household_id=other.household_id)


def _links(household: IsolatedHousehold) -> list[dict]:
    response = household.client.get("/household-links")
    assert response.status_code == 200, response.text
    return response.json()


def _linked(household: IsolatedHousehold, household_id: UUID) -> dict[UUID, bool]:
    return {
        m.user_id: m.is_active
        for m in household.session.scalars(
            select(HouseholdMember).where(
                HouseholdMember.household_id == household_id,
                HouseholdMember.role == "linked",
            )
        )
    }


def _events(household: IsolatedHousehold, household_id: UUID) -> list[str]:
    return list(
        household.session.scalars(
            select(AuditEvent.event_type)
            .where(
                AuditEvent.household_id == household_id,
                AuditEvent.event_type.like("link_%"),
            )
            .order_by(AuditEvent.sequence_number)
        )
    )


def _request(household: IsolatedHousehold, email: str) -> UUID:
    response = household.client.post("/household-links", json={"email": email})
    assert response.status_code == 202, response.text
    (link,) = [
        item
        for item in _links(household)
        if item["direction"] == "outgoing" and item["invited_email"] == email.lower()
    ]
    return UUID(link["id"])


def _link(household: IsolatedHousehold, other: Other) -> UUID:
    household.act_as()
    link_id = _request(household, other.owner_email)
    _as_other(household, other)
    response = household.client.post(f"/household-links/{link_id}/accept")
    assert response.status_code == 204, response.text
    household.act_as()
    return link_id


# X1, X2


def test_request_is_listed_on_both_sides(isolated_household: IsolatedHousehold) -> None:
    other = _other(isolated_household)

    link_id = _request(isolated_household, other.owner_email.upper())
    again = isolated_household.client.post(
        "/household-links", json={"email": other.owner_email}
    )

    assert again.status_code == 202
    (mine,) = _links(isolated_household)
    assert (mine["status"], mine["direction"], mine["other_household_id"]) == (
        "pending",
        "outgoing",
        None,
    )
    _as_other(isolated_household, other, "member")  # any member sees it
    (theirs,) = _links(isolated_household)
    assert theirs["id"] == str(link_id)
    assert theirs["direction"] == "incoming"
    assert theirs["invited_email"] is None
    assert theirs["other_household_id"] == str(isolated_household.household_id)
    assert theirs["requested_by_name"] == "Isolated Test Owner"
    assert _events(isolated_household, isolated_household.household_id) == [
        "link_requested"
    ]


def test_unknown_email_gives_the_same_answer(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    unknown = client.post("/household-links", json={"email": "nobody@example.test"})
    invalid = client.post("/household-links", json={"email": "not-an-email"})

    assert unknown.status_code == 202
    assert unknown.content == b""
    assert invalid.status_code == 422


# X3


def test_accept_links_everyone_who_can_log_in(
    isolated_household: IsolatedHousehold,
) -> None:
    mine = isolated_household.household_id
    my_member = isolated_household.add_member()
    my_guest = isolated_household.add_member(role="guest")
    other = _other(isolated_household)
    link_id = _request(isolated_household, other.owner_email)

    _as_other(isolated_household, other, "member")
    forbidden = isolated_household.client.post(f"/household-links/{link_id}/accept")
    _as_other(isolated_household, other)
    accepted = isolated_household.client.post(f"/household-links/{link_id}/accept")

    assert forbidden.status_code == 403
    assert accepted.status_code == 204
    assert _linked(isolated_household, mine) == {other.owner: True, other.member: True}
    assert _linked(isolated_household, other.household_id) == {
        isolated_household.user_id: True,
        my_member: True,
    }
    assert my_guest not in _linked(isolated_household, other.household_id)
    (link,) = _links(isolated_household)
    assert (link["status"], link["other_household_id"]) == ("accepted", str(mine))
    assert _events(isolated_household, mine) == ["link_requested", "link_accepted"]
    assert _events(isolated_household, other.household_id) == ["link_accepted"]


def test_only_the_addressed_household_can_answer(
    isolated_household: IsolatedHousehold,
) -> None:
    other = _other(isolated_household)
    stranger = _other(isolated_household, "Stranger")
    link_id = _request(isolated_household, other.owner_email)

    _as_other(isolated_household, stranger)
    assert _links(isolated_household) == []
    for action in ("accept", "decline"):
        response = isolated_household.client.post(
            f"/household-links/{link_id}/{action}"
        )
        assert response.status_code == 404
    isolated_household.act_as()  # nor can the household that asked
    response = isolated_household.client.post(f"/household-links/{link_id}/accept")
    assert response.status_code == 404


def test_a_second_link_between_the_same_households_conflicts(
    isolated_household: IsolatedHousehold,
) -> None:
    other = _other(isolated_household)
    _link(isolated_household, other)
    me = isolated_household.session.get(User, isolated_household.user_id)
    assert me is not None and me.email

    _as_other(isolated_household, other)
    reverse = _request(isolated_household, me.email)
    isolated_household.act_as()
    response = isolated_household.client.post(f"/household-links/{reverse}/accept")

    assert response.status_code == 409


def test_decline_and_cancel(isolated_household: IsolatedHousehold) -> None:
    client = isolated_household.client
    other = _other(isolated_household)
    declined = _request(isolated_household, other.owner_email)
    _as_other(isolated_household, other)
    assert client.post(f"/household-links/{declined}/decline").status_code == 204

    isolated_household.act_as()
    cancelled = _request(isolated_household, other.owner_email)
    colleague = isolated_household.add_member()
    isolated_household.act_as("member", user_id=colleague)
    assert client.post(f"/household-links/{cancelled}/cancel").status_code == 403
    isolated_household.act_as()
    assert client.post(f"/household-links/{cancelled}/cancel").status_code == 204

    statuses = {
        link.id: link.status
        for link in isolated_household.session.scalars(select(HouseholdLink))
        if link.id in (declined, cancelled)
    }
    assert statuses == {declined: "declined", cancelled: "cancelled"}
    assert _links(isolated_household) == []
    assert _linked(isolated_household, isolated_household.household_id) == {}
    assert _events(isolated_household, other.household_id) == ["link_declined"]
    mine = _events(isolated_household, isolated_household.household_id)
    assert mine.count("link_declined") == 1 and mine[-1] == "link_cancelled"


# X4, X5


def test_people_joining_and_leaving_follow_the_link(
    isolated_household: IsolatedHousehold,
) -> None:
    session = isolated_household.session
    mine = isolated_household.household_id
    other = _other(isolated_household)
    _link(isolated_household, other)

    _as_other(isolated_household, other)
    removed = isolated_household.client.delete(f"/household/members/{other.member}")
    assert removed.status_code == 204, removed.text
    assert _linked(isolated_household, mine)[other.member] is False

    newcomer = User(
        auth_subject=f"links-test:{uuid4()}",
        email=f"{uuid4()}@example.test",
        display_name="Newcomer",
    )
    session.add(newcomer)
    session.flush()
    assert newcomer.email
    _, token = create_invitation(
        session,
        household_id=other.household_id,
        invited_by_user_id=other.owner,
        email=newcomer.email,
        role="member",
        invitation_hours=24,
    )
    accept_existing_user_invitation(session, token=token, user_id=newcomer.id)
    assert _linked(isolated_household, mine)[newcomer.id] is True


def test_a_linked_person_can_join_for_real(
    isolated_household: IsolatedHousehold,
) -> None:
    session = isolated_household.session
    mine = isolated_household.household_id
    other = _other(isolated_household)
    _link(isolated_household, other)

    _, token = create_invitation(
        session,
        household_id=mine,
        invited_by_user_id=isolated_household.user_id,
        email=other.owner_email,
        role="member",
        invitation_hours=24,
    )
    accept_existing_user_invitation(session, token=token, user_id=other.owner)

    membership = session.get(
        HouseholdMember, {"household_id": mine, "user_id": other.owner}
    )
    assert membership is not None
    assert (membership.role, membership.is_active) == ("member", True)


def test_linked_people_are_not_removed_as_members(
    isolated_household: IsolatedHousehold,
) -> None:
    other = _other(isolated_household)
    _link(isolated_household, other)

    response = isolated_household.client.delete(f"/household/members/{other.owner}")

    assert response.status_code == 404


def test_unlink_ends_the_link_but_keeps_history(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    mine = isolated_household.household_id
    other = _other(isolated_household)
    link_id = _link(isolated_household, other)

    colleague = isolated_household.add_member()
    isolated_household.act_as("member", user_id=colleague)
    assert client.post(f"/household-links/{link_id}/unlink").status_code == 403
    _as_other(isolated_household, other)  # either side may unlink
    assert client.post(f"/household-links/{link_id}/unlink").status_code == 204

    assert set(_linked(isolated_household, mine).values()) == {False}
    assert set(_linked(isolated_household, other.household_id).values()) == {False}
    assert _links(isolated_household) == []
    assert _events(isolated_household, mine)[-1] == "link_unlinked"
    assert _events(isolated_household, other.household_id)[-1] == "link_unlinked"
    assert client.post(f"/household-links/{link_id}/unlink").status_code == 404

    _link(isolated_household, other)  # and they can link again
    assert set(_linked(isolated_household, mine).values()) == {True}
