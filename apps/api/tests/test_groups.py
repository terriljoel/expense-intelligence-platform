"""Expense groups: create, people, access, close, delete (specs/groups GR1-GR3, GR10-GR12)."""

from typing import Any
from uuid import UUID

from sqlalchemy import select, update

from app.models import AuditEvent, Receipt
from tests.households import IsolatedHousehold
from tests.test_household_links_api import _as_other, _link, _other, _person
from tests.test_member_spending import _receipt


def _create(household: IsolatedHousehold, **values: Any) -> dict:
    body = {"name": "Lisbon trip", "kind": "trip", "currency": "eur", **values}
    response = household.client.post("/groups", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _add(household: IsolatedHousehold, group_id: str, user_id: UUID) -> int:
    return household.client.post(
        f"/groups/{group_id}/people", json={"user_id": str(user_id)}
    ).status_code


def _people(group: dict) -> set[str]:
    return {person["user_id"] for person in group["people"]}


def _events(household: IsolatedHousehold) -> list[str]:
    return list(
        household.session.scalars(
            select(AuditEvent.event_type)
            .where(
                AuditEvent.household_id == household.household_id,
                AuditEvent.event_type.like("group_%"),
            )
            .order_by(AuditEvent.sequence_number)
        )
    )


# GR1


def test_a_member_creates_a_group_and_manages_it(
    isolated_household: IsolatedHousehold,
) -> None:
    alex = isolated_household.add_member()
    isolated_household.act_as("member", user_id=alex)

    group = _create(isolated_household, starts_on="2027-05-12", ends_on="2027-05-16")

    assert group["currency"] == "EUR"
    assert group["status"] == "open"
    assert group["manager_user_id"] == str(alex)
    assert group["can_manage"] is True
    assert _people(group) == {str(alex)}
    assert _events(isolated_household) == ["group_created"]


def test_dates_must_be_in_order(isolated_household: IsolatedHousehold) -> None:
    response = isolated_household.client.post(
        "/groups",
        json={
            "name": "Back to front",
            "currency": "EUR",
            "starts_on": "2027-05-16",
            "ends_on": "2027-05-12",
        },
    )

    assert response.status_code == 422


def test_blank_names_and_unknown_kinds_are_refused(
    isolated_household: IsolatedHousehold,
) -> None:
    for body in ({"name": "  "}, {"name": "Party", "kind": "holiday"}):
        response = isolated_household.client.post("/groups", json=body)
        assert response.status_code == 422, body


# GR2


def test_people_from_this_and_linked_households_can_join(
    isolated_household: IsolatedHousehold,
) -> None:
    alex = isolated_household.add_member()
    guest = _person(isolated_household, isolated_household.household_id, "guest")
    other = _other(isolated_household)
    _link(isolated_household, other)
    group = _create(isolated_household)

    candidates = isolated_household.client.get(
        f"/groups/{group['id']}/candidates"
    ).json()
    by_id = {person["user_id"]: person for person in candidates}
    assert set(by_id) == {str(alex), str(guest), str(other.owner), str(other.member)}
    assert by_id[str(other.owner)]["role"] == "linked"
    assert by_id[str(other.owner)]["household_name"].startswith("Müller")

    for user_id in (alex, guest, other.owner):
        assert _add(isolated_household, group["id"], user_id) == 204
    assert _add(isolated_household, group["id"], alex) == 204  # again: no change

    group = isolated_household.client.get(f"/groups/{group['id']}").json()
    assert _people(group) == {
        str(isolated_household.user_id),
        str(alex),
        str(guest),
        str(other.owner),
    }
    # The home household's people come first.
    assert group["people"][-1]["user_id"] == str(other.owner)
    assert _events(isolated_household) == ["group_created"] + ["group_person_added"] * 3


def test_people_of_unlinked_households_cannot_join(
    isolated_household: IsolatedHousehold,
) -> None:
    other = _other(isolated_household)  # not linked
    group = _create(isolated_household)

    assert _add(isolated_household, group["id"], other.owner) == 422
    assert _add(isolated_household, group["id"], other.guest) == 422


def test_only_the_manager_or_an_owner_changes_people(
    isolated_household: IsolatedHousehold,
) -> None:
    alex = isolated_household.add_member()
    sam = isolated_household.add_member()
    group = _create(isolated_household)
    assert _add(isolated_household, group["id"], alex) == 204

    isolated_household.act_as("member", user_id=alex)
    assert _add(isolated_household, group["id"], sam) == 403
    response = isolated_household.client.patch(
        f"/groups/{group['id']}", json={"name": "Mine now"}
    )
    assert response.status_code == 403

    isolated_household.act_as("member", user_id=alex)
    alex_group = _create(isolated_household, name="Alex's party")
    isolated_household.act_as()  # the owner manages every group of the household
    assert _add(isolated_household, alex_group["id"], sam) == 204


def test_the_manager_stays_and_open_balances_block_removal(
    isolated_household: IsolatedHousehold,
) -> None:
    alex = isolated_household.add_member()
    sam = isolated_household.add_member()
    group = _create(isolated_household)
    for user_id in (alex, sam):
        assert _add(isolated_household, group["id"], user_id) == 204
    _receipt(
        isolated_household,
        ["20.00"],
        isolated_household.user_id,
        {"split_type": "equal", "shares": [{"user_id": str(alex)}]},
    )
    isolated_household.session.execute(
        update(Receipt)
        .where(Receipt.household_id == isolated_household.household_id)
        .values(group_id=UUID(group["id"]))
    )
    client = isolated_household.client

    owner = client.delete(f"/groups/{group['id']}/people/{isolated_household.user_id}")
    in_debt = client.delete(f"/groups/{group['id']}/people/{alex}")
    settled = client.delete(f"/groups/{group['id']}/people/{sam}")

    assert (owner.status_code, in_debt.status_code, settled.status_code) == (
        409,
        409,
        204,
    )
    assert str(sam) not in _people(client.get(f"/groups/{group['id']}").json())


# GR3


def test_linked_people_see_groups_they_are_in(
    isolated_household: IsolatedHousehold,
) -> None:
    other = _other(isolated_household)
    _link(isolated_household, other)
    group = _create(isolated_household)
    _create(isolated_household, name="Not for Jana")
    assert _add(isolated_household, group["id"], other.owner) == 204

    _as_other(isolated_household, other)
    listed = isolated_household.client.get("/groups").json()
    one = isolated_household.client.get(f"/groups/{group['id']}")

    assert [item["id"] for item in listed] == [group["id"]]
    assert one.status_code == 200
    assert one.json()["can_manage"] is False
    assert one.json()["household_id"] == str(isolated_household.household_id)


def test_others_cannot_see_a_group(isolated_household: IsolatedHousehold) -> None:
    alex = isolated_household.add_member()
    other = _other(isolated_household)
    _link(isolated_household, other)
    group = _create(isolated_household)

    isolated_household.act_as("member", user_id=alex)  # same household, not in it
    assert isolated_household.client.get("/groups").json() == []
    assert isolated_household.client.get(f"/groups/{group['id']}").status_code == 404

    _as_other(isolated_household, other, "member")  # linked, not in it
    assert isolated_household.client.get(f"/groups/{group['id']}").status_code == 404
    assert _add(isolated_household, group["id"], other.member) == 404


# GR10


def test_a_closed_group_takes_no_new_people_until_reopened(
    isolated_household: IsolatedHousehold,
) -> None:
    alex = isolated_household.add_member()
    group = _create(isolated_household)
    client = isolated_household.client

    closed = client.post(f"/groups/{group['id']}/close").json()
    blocked = _add(isolated_household, group["id"], alex)
    reopened = client.post(f"/groups/{group['id']}/reopen").json()

    assert closed["status"] == "closed"
    assert blocked == 409
    assert reopened["status"] == "open"
    assert _add(isolated_household, group["id"], alex) == 204
    assert _events(isolated_household) == [
        "group_created",
        "group_closed",
        "group_reopened",
        "group_person_added",
    ]


def test_edit_name_kind_and_dates(isolated_household: IsolatedHousehold) -> None:
    group = _create(isolated_household)
    client = isolated_household.client

    changed = client.patch(
        f"/groups/{group['id']}",
        json={"name": "Porto trip", "kind": "event", "starts_on": "2027-06-01"},
    )
    backwards = client.patch(
        f"/groups/{group['id']}",
        json={"starts_on": "2027-06-10", "ends_on": "2027-06-01"},
    )

    assert changed.status_code == 200
    assert (changed.json()["name"], changed.json()["kind"]) == ("Porto trip", "event")
    assert backwards.status_code == 422


def test_only_groups_without_bills_can_be_deleted(
    isolated_household: IsolatedHousehold,
) -> None:
    empty = _create(isolated_household, name="Never happened")
    used = _create(isolated_household)
    _receipt(isolated_household, ["9.00"], isolated_household.user_id)
    isolated_household.session.execute(
        update(Receipt)
        .where(Receipt.household_id == isolated_household.household_id)
        .values(group_id=UUID(used["id"]))
    )
    client = isolated_household.client

    assert client.delete(f"/groups/{empty['id']}").status_code == 204
    assert client.delete(f"/groups/{used['id']}").status_code == 409
    assert client.get(f"/groups/{empty['id']}").status_code == 404
    assert "group_deleted" in _events(isolated_household)


# GR11


def test_unlinking_waits_until_shared_groups_are_closed(
    isolated_household: IsolatedHousehold,
) -> None:
    other = _other(isolated_household)
    link_id = _link(isolated_household, other)
    group = _create(isolated_household)
    assert _add(isolated_household, group["id"], other.member) == 204
    client = isolated_household.client

    refused = client.post(f"/household-links/{link_id}/unlink")
    _as_other(isolated_household, other)
    refused_there = client.post(f"/household-links/{link_id}/unlink")
    isolated_household.act_as()
    client.post(f"/groups/{group['id']}/close")
    allowed = client.post(f"/household-links/{link_id}/unlink")

    assert (refused.status_code, refused_there.status_code) == (409, 409)
    assert allowed.status_code == 204
    # Jana's side still sees the closed group they were in.
    _as_other(isolated_household, other, "member")
    assert client.get(f"/groups/{group['id']}").status_code == 200


def test_reset_removes_the_households_groups_and_frees_other_bills(
    isolated_household: IsolatedHousehold,
) -> None:
    other = _other(isolated_household)
    _link(isolated_household, other)
    group = _create(isolated_household)
    assert _add(isolated_household, group["id"], other.owner) == 204
    _as_other(isolated_household, other)
    _receipt(
        isolated_household, ["12.00"], other.owner, household_id=other.household_id
    )
    session = isolated_household.session
    session.execute(
        update(Receipt)
        .where(Receipt.household_id == other.household_id)
        .values(group_id=UUID(group["id"]))
    )
    isolated_household.act_as()
    client = isolated_household.client
    phrase = client.get("/maintenance/preview").json()["confirmation_phrase"]

    response = client.post("/maintenance/reset", json={"confirmation": phrase})

    assert response.status_code == 200, response.text
    assert client.get("/groups").json() == []
    theirs = session.scalars(
        select(Receipt.group_id).where(Receipt.household_id == other.household_id)
    ).all()
    assert theirs == [None]
