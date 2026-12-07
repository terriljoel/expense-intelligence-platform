"""Expense groups: trips, events and shared costs (specs/groups/spec.md)."""

from __future__ import annotations

from datetime import date, datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

GROUP_KINDS = ("trip", "event", "flat", "other")


class ExpenseGroup(Base):
    """A named set of people sharing bills; it belongs to its home household."""

    __tablename__ = "expense_groups"
    __table_args__ = (
        ForeignKeyConstraint(
            ["household_id", "manager_user_id"],
            ["household_members.household_id", "household_members.user_id"],
            name="expense_groups_manager_member_fk",
        ),
        ForeignKeyConstraint(
            ["household_id", "created_by_user_id"],
            ["household_members.household_id", "household_members.user_id"],
            name="expense_groups_creator_member_fk",
        ),
        UniqueConstraint(
            "id", "household_id", name="expense_groups_id_household_unique"
        ),
        CheckConstraint("btrim(name) <> ''", name="expense_groups_name_not_blank"),
        CheckConstraint(
            "kind IN ('trip', 'event', 'flat', 'other')",
            name="expense_groups_kind_valid",
        ),
        CheckConstraint(
            "currency ~ '^[A-Z]{3}$'", name="expense_groups_currency_valid"
        ),
        CheckConstraint(
            "status IN ('open', 'closed')", name="expense_groups_status_valid"
        ),
        CheckConstraint(
            "starts_on IS NULL OR ends_on IS NULL OR ends_on >= starts_on",
            name="expense_groups_dates_ordered",
        ),
        Index("expense_groups_household_idx", "household_id"),
    )

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    household_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("households.id", name="expense_groups_household_fk"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'trip'")
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    starts_on: Mapped[date | None] = mapped_column(Date)
    ends_on: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'open'")
    )
    manager_user_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    created_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class ExpenseGroupPerson(Base):
    """A person in a group: a membership (real or linked) of the home household."""

    __tablename__ = "expense_group_people"
    __table_args__ = (
        ForeignKeyConstraint(
            ["group_id", "household_id"],
            ["expense_groups.id", "expense_groups.household_id"],
            name="expense_group_people_group_fk",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["household_id", "user_id"],
            ["household_members.household_id", "household_members.user_id"],
            name="expense_group_people_member_fk",
        ),
        Index("expense_group_people_user_idx", "user_id"),
    )

    group_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    household_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    user_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    # GR15: where this person's shares of the group's bills count by default.
    share_household_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("households.id", name="expense_group_people_share_fk"),
    )
    added_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ReceiptShareHousehold(Base):
    """GR15: the household whose dashboard counts this person's share."""

    __tablename__ = "receipt_share_households"
    __table_args__ = (
        ForeignKeyConstraint(
            ["household_id", "user_id"],
            ["household_members.household_id", "household_members.user_id"],
            name="receipt_share_households_member_fk",
        ),
    )

    receipt_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "receipts.id",
            name="receipt_share_households_receipt_fk",
            ondelete="CASCADE",
        ),
        primary_key=True,
    )
    user_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    household_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
