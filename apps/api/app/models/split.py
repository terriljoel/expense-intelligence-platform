"""Bill splitting: per-line shares and recorded settle-ups."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.receipt import Receipt, ReceiptItem


class ReceiptItemShare(Base):
    """The part of one line's ``line_total`` assigned to one beneficiary."""

    __tablename__ = "receipt_item_shares"
    __table_args__ = (
        UniqueConstraint(
            "receipt_item_id", "user_id", name="receipt_item_shares_user_unique"
        ),
        ForeignKeyConstraint(
            ["receipt_item_id", "household_id"],
            ["receipt_items.id", "receipt_items.household_id"],
            name="receipt_item_shares_item_scope_fk",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["household_id", "user_id"],
            ["household_members.household_id", "household_members.user_id"],
            name="receipt_item_shares_member_fk",
        ),
        Index("receipt_item_shares_household_user_idx", "household_id", "user_id"),
    )

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    household_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    receipt_item_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    user_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    # What the member entered: a percentage or a fixed amount; NULL for equal.
    input_value: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    item: Mapped[ReceiptItem] = relationship(back_populates="shares")


class ReceiptBillSplit(Base):
    """One beneficiary of a whole-bill split and what was entered for them."""

    __tablename__ = "receipt_bill_splits"
    __table_args__ = (
        UniqueConstraint(
            "receipt_id", "user_id", name="receipt_bill_splits_user_unique"
        ),
        ForeignKeyConstraint(
            ["receipt_id", "household_id"],
            ["receipts.id", "receipts.household_id"],
            name="receipt_bill_splits_receipt_scope_fk",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["household_id", "user_id"],
            ["household_members.household_id", "household_members.user_id"],
            name="receipt_bill_splits_member_fk",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    household_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    receipt_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    user_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    # A percentage or a fixed amount against the bill total; NULL for equal.
    input_value: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    receipt: Mapped[Receipt] = relationship(back_populates="bill_split")


class Settlement(Base):
    """A recorded payback: ``from_user`` paid ``to_user`` an amount."""

    __tablename__ = "settlements"
    __table_args__ = (
        ForeignKeyConstraint(
            ["household_id", "from_user_id"],
            ["household_members.household_id", "household_members.user_id"],
            name="settlements_from_member_fk",
        ),
        ForeignKeyConstraint(
            ["household_id", "to_user_id"],
            ["household_members.household_id", "household_members.user_id"],
            name="settlements_to_member_fk",
        ),
        ForeignKeyConstraint(
            ["household_id", "created_by_user_id"],
            ["household_members.household_id", "household_members.user_id"],
            name="settlements_creator_member_fk",
        ),
        CheckConstraint(
            "from_user_id <> to_user_id", name="settlements_parties_differ"
        ),
        CheckConstraint("amount > 0", name="settlements_amount_positive"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="settlements_currency_valid"),
        Index(
            "settlements_household_settled_on_idx",
            "household_id",
            text("settled_on DESC"),
        ),
    )

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    household_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("households.id", name="settlements_household_fk"),
        nullable=False,
    )
    from_user_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    to_user_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    settled_on: Mapped[date] = mapped_column(Date, nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    # A settle-up within an expense group (specs/groups GR8).
    group_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("expense_groups.id", name="settlements_group_fk"),
    )
    created_by_user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
