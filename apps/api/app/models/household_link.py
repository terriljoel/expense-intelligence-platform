"""A link between two households, so their people can split expenses."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Text, func, text
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class HouseholdLink(Base):
    __tablename__ = "household_links"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'accepted', 'declined', 'cancelled', 'unlinked')",
            name="household_links_status_valid",
        ),
        CheckConstraint(
            "invited_email = lower(btrim(invited_email)) AND invited_email <> ''",
            name="household_links_email_normalized",
        ),
        CheckConstraint(
            "target_household_id IS NULL "
            "OR target_household_id <> requester_household_id",
            name="household_links_not_self",
        ),
        CheckConstraint(
            "(status IN ('accepted', 'unlinked')) = (target_household_id IS NOT NULL)",
            name="household_links_target_when_linked",
        ),
        Index(
            "household_links_one_pending",
            "requester_household_id",
            "invited_email",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
        Index(
            "household_links_one_active_pair",
            func.least(text("requester_household_id"), text("target_household_id")),
            func.greatest(text("requester_household_id"), text("target_household_id")),
            unique=True,
            postgresql_where=text("status = 'accepted'"),
        ),
        Index("household_links_target_idx", "target_household_id"),
    )

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    requester_household_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("households.id", name="household_links_requester_fk"),
        nullable=False,
    )
    requested_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", name="household_links_requested_by_fk"),
        nullable=False,
    )
    invited_email: Mapped[str] = mapped_column(Text, nullable=False)
    target_household_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("households.id", name="household_links_target_fk"),
    )
    status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'pending'")
    )
    responded_by_user_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", name="household_links_responded_by_fk"),
    )
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    unlinked_by_user_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", name="household_links_unlinked_by_fk"),
    )
    unlinked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
