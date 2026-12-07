"""Receipts that start in a group (specs/groups GR17)."""

from uuid import UUID, uuid4

from app.models import Receipt

from tests.households import IsolatedHousehold
from tests.test_groups import _add, _create
from tests.test_household_links_api import _as_other, _link, _other


def _post(household: IsolatedHousehold, group_id: str, **values: object):
    body = {
        "purchase_date": "2027-05-13",
        "stated_total": "48.00",
        "currency": "EUR",
        "category": "dining",
        "group_id": group_id,
        **values,
    }
    return household.client.post("/receipts", json=body)


def test_a_receipt_can_start_in_a_group(isolated_household: IsolatedHousehold) -> None:
    group = _create(isolated_household)

    response = _post(isolated_household, group["id"])

    assert response.status_code == 201, response.text
    receipt = response.json()
    assert receipt["group_id"] == group["id"]
    assert receipt["status"] == "draft"
    bills = isolated_household.client.get(f"/groups/{group['id']}/bills").json()
    assert [(bill["id"], bill["status"]) for bill in bills] == [
        (receipt["id"], "draft")
    ]


def test_a_linked_person_records_a_group_receipt_in_their_own_household(
    isolated_household: IsolatedHousehold,
) -> None:
    other = _other(isolated_household)
    _link(isolated_household, other)
    group = _create(isolated_household)
    assert _add(isolated_household, group["id"], other.member) == 204

    _as_other(isolated_household, other, "member")
    response = _post(isolated_household, group["id"])

    assert response.status_code == 201, response.text
    assert response.json()["group_id"] == group["id"]
    receipt = isolated_household.session.get(Receipt, UUID(response.json()["id"]))
    assert receipt is not None and receipt.household_id == other.household_id


def test_a_receipt_cannot_start_in_a_group_it_cannot_use(
    isolated_household: IsolatedHousehold,
) -> None:
    other = _other(isolated_household)
    _as_other(isolated_household, other)
    theirs = _create(isolated_household, name="Their trip")  # not linked to us
    isolated_household.act_as()
    closed = _create(isolated_household, name="Done")
    isolated_household.client.post(f"/groups/{closed['id']}/close")

    unknown = _post(isolated_household, str(uuid4()))
    not_ours = _post(isolated_household, theirs["id"])
    shut = _post(isolated_household, closed["id"])

    assert (unknown.status_code, not_ours.status_code) == (404, 404)
    assert shut.status_code == 409
