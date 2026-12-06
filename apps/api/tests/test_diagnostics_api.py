"""Characterization tests for /diagnostics/errors (audit task 3d).

Pins who can read and clear the in-memory error log over HTTP, including
the current exposure of tracebacks to household owners (audit S6), and the
unhandled-exception handler that feeds the log.
"""

from collections.abc import Generator
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.diagnostics import clear_errors, record_error
from tests.households import IsolatedHousehold


@pytest.fixture(autouse=True)
def empty_error_log() -> Generator[None, None, None]:
    clear_errors()
    yield
    clear_errors()


@pytest.fixture
def crashing_path() -> Generator[str, None, None]:
    path = f"/__diagnostics_test_crash_{uuid4().hex}"

    def crash() -> None:
        raise RuntimeError("diagnostics test failure")

    app.add_api_route(path, crash, methods=["GET"], include_in_schema=False)
    route = app.router.routes[-1]
    try:
        yield path
    finally:
        app.router.routes.remove(route)


def _messages(client: TestClient) -> list[str]:
    response = client.get("/diagnostics/errors")
    assert response.status_code == 200, response.text
    return [entry["message"] for entry in response.json()["entries"]]


def test_members_cannot_read_or_clear_errors(
    isolated_household: IsolatedHousehold,
) -> None:
    isolated_household.act_as("member")

    assert isolated_household.client.get("/diagnostics/errors").status_code == 403
    assert isolated_household.client.delete("/diagnostics/errors").status_code == 403


def test_owner_sees_only_own_household_errors_with_traceback(
    isolated_household: IsolatedHousehold,
) -> None:
    try:
        raise ValueError("own household detail")
    except ValueError as exc:
        record_error(
            message="own",
            exception=exc,
            household_id=isolated_household.household_id,
        )
    record_error(message="other", household_id=uuid4())
    record_error(message="unscoped")

    response = isolated_household.client.get("/diagnostics/errors")

    assert response.status_code == 200
    body = response.json()
    assert body["storage"] == "memory"
    assert body["maximum"] == 100
    assert [entry["message"] for entry in body["entries"]] == ["own"]
    # Current behaviour (audit S6): owners receive the full traceback.
    assert "ValueError: own household detail" in body["entries"][0]["traceback"]


def test_owner_clears_only_own_household(
    isolated_household: IsolatedHousehold,
) -> None:
    record_error(message="own", household_id=isolated_household.household_id)
    record_error(message="other", household_id=uuid4())
    record_error(message="unscoped")

    assert isolated_household.client.delete("/diagnostics/errors").status_code == 204

    assert _messages(isolated_household.client) == []
    isolated_household.act_as("member", is_global_admin=True)
    assert set(_messages(isolated_household.client)) == {"other", "unscoped"}


def test_global_admin_sees_and_clears_all_households(
    isolated_household: IsolatedHousehold,
) -> None:
    record_error(message="own", household_id=isolated_household.household_id)
    record_error(message="other", household_id=uuid4())
    record_error(message="unscoped")
    isolated_household.act_as("member", is_global_admin=True)

    assert _messages(isolated_household.client) == ["unscoped", "other", "own"]
    assert isolated_household.client.delete("/diagnostics/errors").status_code == 204
    assert _messages(isolated_household.client) == []


def test_limit_is_applied_and_validated(
    isolated_household: IsolatedHousehold,
) -> None:
    for number in range(3):
        record_error(
            message=f"failure {number}", household_id=isolated_household.household_id
        )
    client = isolated_household.client

    limited = client.get("/diagnostics/errors", params={"limit": 2})

    assert [e["message"] for e in limited.json()["entries"]] == [
        "failure 2",
        "failure 1",
    ]
    assert client.get("/diagnostics/errors", params={"limit": 0}).status_code == 422
    assert client.get("/diagnostics/errors", params={"limit": 101}).status_code == 422


def test_unhandled_exception_returns_error_id_and_is_logged(
    isolated_household: IsolatedHousehold, crashing_path: str
) -> None:
    with TestClient(app, raise_server_exceptions=False) as client:
        crashed = client.get(crashing_path)

    assert crashed.status_code == 500
    body = crashed.json()
    assert body["detail"] == "An unexpected server error occurred"
    assert len(body["error_id"]) == 12
    isolated_household.act_as("member", is_global_admin=True)
    entry = isolated_household.client.get("/diagnostics/errors").json()["entries"][0]
    assert entry["id"] == body["error_id"]
    assert entry["method"] == "GET"
    assert entry["path"] == crashing_path
    assert entry["status_code"] == 500
    assert entry["message"] == "diagnostics test failure"
    assert "RuntimeError: diagnostics test failure" in entry["traceback"]
