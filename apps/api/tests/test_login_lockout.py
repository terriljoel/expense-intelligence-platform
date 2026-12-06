"""Login lockout window (task 9): service level, with an explicit clock."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.db.session import SessionLocal
from app.main import app
from app.models import LoginFailure
from app.services.auth import (
    LoginLockedError,
    clear_login_failures,
    ensure_login_allowed,
    record_login_failure,
)
from tests.households import IsolatedHousehold

EMAIL = "lockout-window@example.test"
T0 = datetime(2026, 3, 15, 12, 0, tzinfo=UTC)
LIMIT = {"max_failures": 10, "window": timedelta(minutes=15)}


def test_lock_starts_at_the_tenth_failure_and_ends_after_the_window(
    isolated_household: IsolatedHousehold,
) -> None:
    session = isolated_household.session
    for minute in range(9):
        record_login_failure(session, email=EMAIL, now=T0 + timedelta(minutes=minute))
    ensure_login_allowed(session, email=EMAIL, now=T0 + timedelta(minutes=9), **LIMIT)

    record_login_failure(session, email=EMAIL, now=T0 + timedelta(minutes=9))
    with pytest.raises(LoginLockedError) as locked:
        ensure_login_allowed(
            session, email=EMAIL, now=T0 + timedelta(minutes=10), **LIMIT
        )
    # The oldest of the ten failures (T0) leaves the window at T0 + 15 min.
    assert locked.value.retry_after_seconds == 5 * 60

    ensure_login_allowed(session, email=EMAIL, now=T0 + timedelta(minutes=15), **LIMIT)


def test_failures_outside_the_window_do_not_count(
    isolated_household: IsolatedHousehold,
) -> None:
    session = isolated_household.session
    for minute in range(10):
        record_login_failure(
            session, email=EMAIL, now=T0 - timedelta(hours=1, minutes=minute)
        )

    ensure_login_allowed(session, email=EMAIL, now=T0, **LIMIT)


def test_clear_only_affects_the_given_email(
    isolated_household: IsolatedHousehold,
) -> None:
    session = isolated_household.session
    for _ in range(10):
        record_login_failure(session, email=EMAIL, now=T0)
        record_login_failure(session, email="other@example.test", now=T0)

    clear_login_failures(session, email=EMAIL)

    ensure_login_allowed(session, email=EMAIL, now=T0, **LIMIT)
    with pytest.raises(LoginLockedError):
        ensure_login_allowed(session, email="other@example.test", now=T0, **LIMIT)


def test_failures_are_committed_through_the_real_request_session() -> None:
    # A failed login ends the request with 401. If the route raised instead of
    # returning, the real SessionLocal.begin() would roll back and discard the
    # recorded failure. The other HTTP tests use a rolled-back test session,
    # which cannot detect that.
    email = f"real-session-{uuid4().hex}@example.test"
    try:
        with TestClient(app) as client:
            statuses = [
                client.post(
                    "/auth/login", json={"email": email, "password": "wrong"}
                ).status_code
                for _ in range(11)
            ]
        assert statuses == [401] * 10 + [429]
    finally:
        with SessionLocal.begin() as session:
            session.execute(delete(LoginFailure).where(LoginFailure.email == email))
