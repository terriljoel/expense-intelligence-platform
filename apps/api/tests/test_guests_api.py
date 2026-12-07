"""Guest endpoints (spec G1-G5, G10, G11; specs/guest-members/spec.md)."""

from uuid import UUID, uuid4

from sqlalchemy import select

from app.models import AuditEvent, Household, HouseholdMember, User, UserCredential
from tests.households import IsolatedHousehold


def _add(household: IsolatedHousehold, name: str = "Sam") -> dict:
    response = household.client.post("/household/guests", json={"display_name": name})
    assert response.status_code == 201, response.text
    return response.json()


def _guest_events(household: IsolatedHousehold) -> list[tuple[str, dict]]:
    return [
        (event.event_type, event.event_data)
        for event in household.session.scalars(
            select(AuditEvent)
            .where(
                AuditEvent.household_id == household.household_id,
                AuditEvent.event_type.like("guest_%"),
            )
            .order_by(AuditEvent.sequence_number)
        )
    ]


def test_any_member_adds_a_guest(isolated_household: IsolatedHousehold) -> None:
    member = isolated_household.add_member()
    isolated_household.act_as("member", user_id=member)

    guest = _add(isolated_household, "  Sam  ")

    assert guest["display_name"] == "Sam"
    assert guest["role"] == "guest"
    assert guest["email"] is None
    members = isolated_household.client.get("/household/members").json()
    assert {m["user_id"]: m["role"] for m in members}[guest["user_id"]] == "guest"
    session = isolated_household.session
    user = session.get(User, UUID(guest["user_id"]))
    assert user is not None and user.email is None
    assert session.get(UserCredential, user.id) is None
    assert _guest_events(isolated_household) == [
        ("guest_added", {"guest_id": guest["user_id"], "display_name": "Sam"})
    ]


def test_guest_names_must_be_present_and_unique(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    _add(isolated_household, "Sam")

    assert (
        client.post("/household/guests", json={"display_name": "  "}).status_code == 422
    )
    assert (
        client.post("/household/guests", json={"display_name": "sam"}).status_code
        == 409
    )
    # The owner's display name is taken too.
    assert (
        client.post(
            "/household/guests", json={"display_name": "isolated test owner"}
        ).status_code
        == 409
    )


def test_rename_a_guest(isolated_household: IsolatedHousehold) -> None:
    client = isolated_household.client
    guest = _add(isolated_household, "Sam")
    _add(isolated_household, "Kim")

    response = client.patch(
        f"/household/guests/{guest['user_id']}", json={"display_name": "Samira"}
    )

    assert response.status_code == 200, response.text
    assert response.json()["display_name"] == "Samira"
    conflict = client.patch(
        f"/household/guests/{guest['user_id']}", json={"display_name": "KIM"}
    )
    assert conflict.status_code == 409
    assert (
        "guest_renamed",
        {"guest_id": guest["user_id"], "old": "Sam", "new": "Samira"},
    ) in (_guest_events(isolated_household))


def test_remove_a_guest_keeps_the_name_free(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    guest = _add(isolated_household, "Sam")

    assert client.delete(f"/household/guests/{guest['user_id']}").status_code == 204
    assert client.delete(f"/household/guests/{guest['user_id']}").status_code == 404

    members = client.get("/household/members").json()
    assert guest["user_id"] not in {m["user_id"] for m in members}
    membership = isolated_household.session.scalar(
        select(HouseholdMember).where(HouseholdMember.user_id == UUID(guest["user_id"]))
    )
    assert membership is not None and membership.is_active is False
    assert _add(isolated_household, "Sam")["user_id"] != guest["user_id"]
    assert [event for event, _ in _guest_events(isolated_household)] == [
        "guest_added",
        "guest_removed",
        "guest_added",
    ]


def test_removed_guest_cannot_join_new_splits(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    guest = _add(isolated_household)
    receipt = client.post(
        "/receipts",
        json={"purchase_date": "2026-12-01", "currency": "EUR", "stated_total": "0"},
    ).json()
    client.post(
        f"/receipts/{receipt['id']}/items",
        json={
            "position": 1,
            "line_type": "product",
            "description": "Pizza",
            "line_total": "9.00",
        },
    )
    client.delete(f"/household/guests/{guest['user_id']}")

    response = client.put(
        f"/receipts/{receipt['id']}/split",
        json={"split_type": "equal", "shares": [{"user_id": guest["user_id"]}]},
    )

    assert response.status_code == 422


def test_only_guests_can_be_renamed_or_removed_here(
    isolated_household: IsolatedHousehold,
) -> None:
    client = isolated_household.client
    member = isolated_household.add_member()

    for target in (member, uuid4()):
        assert (
            client.patch(
                f"/household/guests/{target}", json={"display_name": "X"}
            ).status_code
            == 404
        )
        assert client.delete(f"/household/guests/{target}").status_code == 404


def test_guests_get_no_role_or_password(isolated_household: IsolatedHousehold) -> None:
    client = isolated_household.client
    guest = _add(isolated_household)

    response = client.patch(
        f"/household/members/{guest['user_id']}", json={"role": "owner"}
    )
    assert response.status_code == 404
    member = isolated_household.add_member()
    assert (
        client.patch(f"/household/members/{member}", json={"role": "guest"}).status_code
        == 422
    )
    isolated_household.act_as("owner", is_global_admin=True)
    response = client.put(
        f"/household/members/{guest['user_id']}/password",
        json={"password": "a-long-enough-password"},
    )
    assert response.status_code == 404
    assert (
        isolated_household.session.get(UserCredential, UUID(guest["user_id"])) is None
    )


def test_other_households_guests_are_out_of_reach(
    isolated_household: IsolatedHousehold,
) -> None:
    session = isolated_household.session
    other = Household(name=f"Other {uuid4().hex[:8]}")
    stranger = User(auth_subject=f"guest:{uuid4()}", display_name="Stranger")
    session.add_all([other, stranger])
    session.flush()
    session.add(
        HouseholdMember(household_id=other.id, user_id=stranger.id, role="guest")
    )
    session.flush()
    client = isolated_household.client

    assert stranger.id not in {
        UUID(m["user_id"]) for m in client.get("/household/members").json()
    }
    assert (
        client.patch(
            f"/household/guests/{stranger.id}", json={"display_name": "Y"}
        ).status_code
        == 404
    )
    assert client.delete(f"/household/guests/{stranger.id}").status_code == 404
    # Another household's guest can share a name with ours.
    assert _add(isolated_household, "Stranger")["display_name"] == "Stranger"
