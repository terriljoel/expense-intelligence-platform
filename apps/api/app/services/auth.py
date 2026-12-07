from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import math
import secrets
from uuid import UUID

from pwdlib import PasswordHash
from sqlalchemy import case, delete, func, select
from sqlalchemy.orm import Session

from app.models import (
    AuthSession,
    Household,
    HouseholdMember,
    LoginFailure,
    User,
    UserCredential,
)
from app.models.household import ACCESS_ROLES


SESSION_COOKIE_NAME = "expense_session"
password_hash = PasswordHash.recommended()
_DUMMY_PASSWORD_HASH = password_hash.hash("not-a-real-user-password")
_FAILURE_RETENTION = timedelta(days=1)


class InvalidCredentialsError(Exception):
    """Raised when an email/password combination is invalid."""


class HouseholdAccessError(Exception):
    """Raised when a user does not belong to the requested household."""


class LoginLockedError(Exception):
    """Raised when an email has too many recent failed logins."""

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__(retry_after_seconds)
        self.retry_after_seconds = retry_after_seconds


@dataclass(frozen=True)
class AuthenticatedPrincipal:
    session_id: UUID
    user_id: UUID
    household_id: UUID
    role: str
    is_global_admin: bool
    email: str
    display_name: str
    expires_at: datetime


def hash_token(token: str) -> str:
    """SHA-256 hex digest stored instead of a session or invitation token."""
    return sha256(token.encode("utf-8")).hexdigest()


def ensure_login_allowed(
    session: Session,
    *,
    email: str,
    now: datetime,
    max_failures: int,
    window: timedelta,
) -> None:
    """Raise LoginLockedError while ``max_failures`` failures fall in ``window``.

    The lock ends when the oldest of the most recent ``max_failures`` failures
    leaves the window. Unknown emails are treated exactly like known ones.
    """
    recent = session.scalars(
        select(LoginFailure.failed_at)
        .where(LoginFailure.email == email, LoginFailure.failed_at > now - window)
        .order_by(LoginFailure.failed_at.desc())
        .limit(max_failures)
    ).all()
    if len(recent) < max_failures:
        return
    unlock_at = recent[-1] + window
    raise LoginLockedError(max(1, math.ceil((unlock_at - now).total_seconds())))


def record_login_failure(session: Session, *, email: str, now: datetime) -> None:
    # Keep the table small. One day is also the longest allowed lockout window
    # (Settings.login_lockout_minutes <= 1440), so no failure that still counts
    # is removed.
    session.execute(
        delete(LoginFailure).where(LoginFailure.failed_at < now - _FAILURE_RETENTION)
    )
    session.add(LoginFailure(email=email, failed_at=now))
    session.flush()


def clear_login_failures(session: Session, *, email: str) -> None:
    session.execute(delete(LoginFailure).where(LoginFailure.email == email))


def authenticate_password(
    session: Session,
    *,
    email: str,
    password: str,
) -> tuple[User, HouseholdMember]:
    row = session.execute(
        select(User, UserCredential)
        .join(UserCredential, UserCredential.user_id == User.id)
        .where(func.lower(User.email) == email.casefold())
    ).one_or_none()
    if row is None:
        password_hash.verify(password, _DUMMY_PASSWORD_HASH)
        raise InvalidCredentialsError
    user, credential = row
    if not password_hash.verify(password, credential.password_hash):
        raise InvalidCredentialsError
    membership = session.scalar(
        select(HouseholdMember)
        .where(
            HouseholdMember.user_id == user.id,
            HouseholdMember.is_active.is_(True),
            HouseholdMember.role.in_(ACCESS_ROLES),
        )
        .order_by(
            case(
                (HouseholdMember.role == "owner", 0),
                else_=1,
            ),
            HouseholdMember.joined_at,
        )
        .limit(1)
    )
    if membership is None:
        raise InvalidCredentialsError
    return user, membership


def create_auth_session(
    session: Session,
    *,
    user: User,
    membership: HouseholdMember,
    session_hours: int,
) -> tuple[str, AuthSession]:
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(UTC) + timedelta(hours=session_hours)
    auth_session = AuthSession(
        user_id=user.id,
        household_id=membership.household_id,
        token_hash=hash_token(token),
        expires_at=expires_at,
    )
    session.add(auth_session)
    session.flush()
    return token, auth_session


def resolve_auth_session(
    session: Session,
    *,
    token: str,
) -> AuthenticatedPrincipal | None:
    row = session.execute(
        select(AuthSession, User, HouseholdMember)
        .join(User, User.id == AuthSession.user_id)
        .join(
            HouseholdMember,
            (HouseholdMember.household_id == AuthSession.household_id)
            & (HouseholdMember.user_id == AuthSession.user_id),
        )
        .where(
            AuthSession.token_hash == hash_token(token),
            AuthSession.expires_at > datetime.now(UTC),
            HouseholdMember.is_active.is_(True),
            HouseholdMember.role.in_(ACCESS_ROLES),
        )
    ).one_or_none()
    if row is None:
        return None
    auth_session, user, membership = row
    if user.email is None:
        return None
    return AuthenticatedPrincipal(
        session_id=auth_session.id,
        user_id=user.id,
        household_id=membership.household_id,
        role=membership.role,
        is_global_admin=user.is_global_admin,
        email=user.email,
        display_name=user.display_name,
        expires_at=auth_session.expires_at,
    )


def revoke_auth_session(session: Session, *, token: str) -> None:
    session.execute(
        delete(AuthSession).where(AuthSession.token_hash == hash_token(token))
    )


def list_user_households(
    session: Session, *, user_id: UUID
) -> list[tuple[Household, HouseholdMember]]:
    return list(
        session.execute(
            select(Household, HouseholdMember)
            .join(
                HouseholdMember,
                HouseholdMember.household_id == Household.id,
            )
            .where(
                HouseholdMember.user_id == user_id,
                HouseholdMember.is_active.is_(True),
                HouseholdMember.role.in_(ACCESS_ROLES),
            )
            .order_by(Household.name, Household.id)
        ).all()
    )


def create_household(
    session: Session,
    *,
    user_id: UUID,
    name: str,
    default_currency: str,
) -> tuple[Household, HouseholdMember]:
    household = Household(name=name, default_currency=default_currency)
    session.add(household)
    session.flush()
    membership = HouseholdMember(
        household_id=household.id,
        user_id=user_id,
        role="owner",
    )
    session.add(membership)
    session.flush()
    return household, membership


def switch_auth_session_household(
    session: Session,
    *,
    token: str,
    user_id: UUID,
    household_id: UUID,
) -> HouseholdMember:
    membership = session.get(
        HouseholdMember,
        {"household_id": household_id, "user_id": user_id},
    )
    if membership is None:
        raise HouseholdAccessError
    if not membership.is_active or membership.role not in ACCESS_ROLES:
        raise HouseholdAccessError
    auth_session = session.scalar(
        select(AuthSession)
        .where(
            AuthSession.token_hash == hash_token(token),
            AuthSession.user_id == user_id,
            AuthSession.expires_at > datetime.now(UTC),
        )
        .with_for_update()
    )
    if auth_session is None:
        raise HouseholdAccessError
    auth_session.household_id = household_id
    session.flush()
    return membership
