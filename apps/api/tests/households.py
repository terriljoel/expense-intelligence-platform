"""Shared fixture: a brand-new household isolated from the seeded test data."""

from collections.abc import Callable, Generator
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.dependencies import CurrentPrincipal, get_current_principal
from app.core.config import get_settings
from app.db.seed import SeedResult, seed_development_data
from app.db.session import engine, get_db_session
from app.main import app
from app.models import Household, HouseholdMember, User


@dataclass(frozen=True)
class IsolatedHousehold:
    client: TestClient
    session: Session
    household_id: UUID
    user_id: UUID
    seed: SeedResult
    image_dir: Path
    act_as: Callable[..., None]
    add_member: Callable[..., UUID]


@pytest.fixture
def isolated_household(tmp_path: Path) -> Generator[IsolatedHousehold, None, None]:
    """A brand-new household with one owner, inside a rolled-back transaction.

    Use for tests that must not see or change the shared seeded household.
    ``act_as(role, is_global_admin=..., user_id=..., household_id=...)``
    switches the request principal (household_id: act in another household); ``add_member(role)`` adds another user and returns its id.
    """
    with engine.connect() as connection:
        transaction = connection.begin()
        session = Session(bind=connection)
        seed = seed_development_data(session)
        household = Household(name=f"Isolated Test {uuid4().hex[:8]}")
        user = User(
            auth_subject=f"isolated-household-test:{uuid4()}",
            email=f"{uuid4()}@example.test",
            display_name="Isolated Test Owner",
        )
        session.add_all([household, user])
        session.flush()
        session.add(
            HouseholdMember(household_id=household.id, user_id=user.id, role="owner")
        )
        session.flush()

        image_dir = tmp_path / "receipt-images"
        settings = get_settings().model_copy(update={"receipt_image_dir": image_dir})

        def act_as(
            role: str = "owner",
            *,
            is_global_admin: bool = False,
            user_id: UUID | None = None,
            household_id: UUID | None = None,
        ) -> None:
            principal = CurrentPrincipal(
                user_id=user_id or user.id,
                household_id=household_id or household.id,
                role=role,
                is_global_admin=is_global_admin,
            )
            app.dependency_overrides[get_current_principal] = lambda: principal

        def add_member(role: str = "member") -> UUID:
            member = User(
                auth_subject=f"isolated-household-test:{uuid4()}",
                email=f"{uuid4()}@example.test",
                display_name="Isolated Test Member",
            )
            session.add(member)
            session.flush()
            session.add(
                HouseholdMember(household_id=household.id, user_id=member.id, role=role)
            )
            session.flush()
            return member.id

        def override_session() -> Generator[Session, None, None]:
            yield session

        app.dependency_overrides[get_db_session] = override_session
        app.dependency_overrides[get_settings] = lambda: settings
        act_as()
        try:
            with TestClient(app) as client:
                yield IsolatedHousehold(
                    client,
                    session,
                    household.id,
                    user.id,
                    seed,
                    image_dir,
                    act_as,
                    add_member,
                )
        finally:
            app.dependency_overrides.clear()
            session.close()
            transaction.rollback()
