from __future__ import annotations

import calendar
import csv
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any
from io import StringIO
from uuid import UUID

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    Household,
    HouseholdMember,
    IncomeEntry,
    Merchant,
    Product,
    Receipt,
    ReceiptItem,
    ReceiptItemShare,
    User,
)
from app.services.product_scope import is_product_line
from app.schemas.dashboard import (
    DashboardCategory,
    DashboardBreakdown,
    DashboardMemberSpend,
    DashboardMerchant,
    DashboardProduct,
    DashboardResponse,
    DashboardSpendPoint,
    DashboardTrendPoint,
)
from app.services.money import round_money
from app.services.household import HouseholdMemberNotFoundError
from app.services.household_link import LINKED_ROLE, ever_linked_household_ids
from app.services.settlement import household_balances, receipt_consumption


ZERO = Decimal("0.00")


def _next_month(year: int, month: int) -> date:
    return date(year + (month == 12), 1 if month == 12 else month + 1, 1)


def _money(value: object) -> Decimal:
    return round_money(Decimal(value or 0))


def _merchant_rows(
    session: Session,
    *,
    household_id: UUID,
    currency: str,
    start: date,
    end: date,
) -> list[DashboardMerchant]:
    rows = session.execute(
        select(
            Merchant.id,
            Merchant.name,
            Merchant.address,
            func.sum(Receipt.stated_total),
            func.count(Receipt.id),
        )
        .select_from(Receipt)
        .join(Merchant, Merchant.id == Receipt.merchant_id, isouter=True)
        .where(
            Receipt.household_id == household_id,
            Receipt.status == "approved",
            Receipt.currency == currency,
            Receipt.purchase_date >= start,
            Receipt.purchase_date < end,
        )
        .group_by(Merchant.id, Merchant.name, Merchant.address)
        .order_by(func.sum(Receipt.stated_total).desc())
        .limit(5)
    ).all()
    return [
        DashboardMerchant(
            merchant_id=str(row[0]) if row[0] else None,
            name=row[1] or "Unspecified merchant",
            address=row[2],
            amount=_money(row[3]),
            receipt_count=row[4],
        )
        for row in rows
    ]


def _counted_shares(
    session: Session,
    *,
    household_id: UUID,
    currency: str,
    start: date,
    end: date,
) -> list[tuple[Receipt, dict[UUID, Decimal]]]:
    """Per approved receipt, the shares that are this household's spending.

    Our receipts count every share except those of linked people (they
    belong to their own household). Receipts of linked households count
    the shares of our people who are linked there (cross-household X13).
    Someone who is a real member of both households is only counted in
    their own right, never through a link. The shares come from
    `receipt_consumption`, as in the balances (spec D1).
    """
    roles: dict[UUID, str] = {
        user_id: role
        for user_id, role in session.execute(
            select(HouseholdMember.user_id, HouseholdMember.role).where(
                HouseholdMember.household_id == household_id
            )
        )
    }
    ours = {user_id for user_id, role in roles.items() if role != LINKED_ROLE}

    def approved(household: UUID) -> Select[tuple[Receipt]]:
        return (
            select(Receipt)
            .where(
                Receipt.household_id == household,
                Receipt.status == "approved",
                Receipt.currency == currency,
                Receipt.purchase_date >= start,
                Receipt.purchase_date < end,
            )
            .options(
                selectinload(Receipt.payments),
                selectinload(Receipt.items).selectinload(ReceiptItem.shares),
            )
        )

    rows: list[tuple[Receipt, dict[UUID, Decimal]]] = []
    for receipt in session.scalars(approved(household_id)):
        shares = {
            user_id: amount
            for user_id, amount in receipt_consumption(receipt).items()
            if roles.get(user_id) != LINKED_ROLE
        }
        rows.append((receipt, shares))
    for other in ever_linked_household_ids(session, household_id):
        linked_there = set(
            session.scalars(
                select(HouseholdMember.user_id).where(
                    HouseholdMember.household_id == other,
                    HouseholdMember.role == LINKED_ROLE,
                    HouseholdMember.user_id.in_(ours),
                )
            )
        )
        if not linked_there:
            continue
        shared = (
            select(ReceiptItem.receipt_id)
            .join(ReceiptItemShare, ReceiptItemShare.receipt_item_id == ReceiptItem.id)
            .where(ReceiptItemShare.user_id.in_(linked_there))
        )
        for receipt in session.scalars(approved(other).where(Receipt.id.in_(shared))):
            shares = {
                user_id: amount
                for user_id, amount in receipt_consumption(receipt).items()
                if user_id in linked_there
            }
            if shares:
                rows.append((receipt, shares))
    return rows


def _member_spending(
    session: Session,
    *,
    household_id: UUID,
    currency: str,
    start: date,
    end: date,
) -> list[DashboardMemberSpend]:
    """Each person's share of the period's approved receipts (spec D1).

    Uses the same shares as the balances, so the amounts sum to the
    period's spending. Highest first; guests are marked.
    """
    spent: dict[UUID, Decimal] = {}
    for _, shares in _counted_shares(
        session, household_id=household_id, currency=currency, start=start, end=end
    ):
        for user_id, amount in shares.items():
            spent[user_id] = spent.get(user_id, ZERO) + amount
    if not spent:
        return []
    people = {
        membership.user_id: (user.display_name, membership.role, membership.is_active)
        for membership, user in session.execute(
            select(HouseholdMember, User)
            .join(User, User.id == HouseholdMember.user_id)
            .where(
                HouseholdMember.household_id == household_id,
                HouseholdMember.user_id.in_(spent),
            )
        )
    }
    rows = []
    for user_id, amount in spent.items():
        name, role, active = people.get(user_id, (None, None, False))
        rows.append(
            DashboardMemberSpend(
                user_id=str(user_id),
                display_name=name,
                is_guest=role == "guest",
                is_active=active,
                amount=_money(amount),
            )
        )
    rows.sort(key=lambda row: (-row.amount, row.display_name or "", row.user_id))
    return rows


def build_dashboard(
    session: Session,
    *,
    household_id: UUID,
    year: int,
    month: int,
    person_id: UUID | None = None,
) -> DashboardResponse:
    """The household dashboard, or one person's share of it (spec D7).

    A household that has (or had) a link counts shares instead of receipt
    totals, so shared receipts count on each side at its people's share
    (cross-household X13). Without links the SQL view is used unchanged.
    """
    view = _household_dashboard(
        session, household_id=household_id, year=year, month=month
    )
    if ever_linked_household_ids(session, household_id):
        updates = _share_updates(
            session, view, household_id, lambda shares: sum(shares.values(), ZERO)
        )
        updates["month_balance"] = view.month_income - updates["month_expense"]
        view = view.model_copy(update=updates)
    if person_id is None:
        return view
    return _person_dashboard(session, view, household_id, person_id)


def _percentage(part: Decimal, whole: Decimal) -> Decimal:
    return (part / whole * 100).quantize(Decimal("0.1")) if whole else ZERO


def _share_updates(
    session: Session,
    view: DashboardResponse,
    household_id: UUID,
    pick: Callable[[dict[UUID, Decimal]], Decimal],
) -> dict[str, Any]:
    """Every receipt-based figure of `view`, recomputed from `pick(shares)`
    per receipt: one person's share, or the household's (D7, X13)."""
    year, month = view.year, view.month
    month_start = date(year, month, 1)
    month_end = _next_month(year, month)
    previous_start = date(year - (month == 1), 12 if month == 1 else month - 1, 1)
    year_start, year_end = date(year, 1, 1), date(year + 1, 1, 1)

    rows: list[tuple[Receipt, Decimal]] = []
    for receipt, shares in _counted_shares(
        session,
        household_id=household_id,
        currency=view.currency,
        start=min(previous_start, year_start),
        end=year_end,
    ):
        amount = pick(shares)
        if amount:
            rows.append((receipt, amount))

    def total(selected: list[tuple[Receipt, Decimal]]) -> Decimal:
        return _money(sum((amount for _, amount in selected), ZERO))

    def within(start: date, end: date) -> list[tuple[Receipt, Decimal]]:
        return [row for row in rows if start <= row[0].purchase_date < end]

    month_rows = within(month_start, month_end)
    year_rows = within(year_start, year_end)
    month_total = total(month_rows)
    previous_total = total(within(previous_start, month_start))

    by_category: dict[str, Decimal] = {}
    for receipt, amount in month_rows:
        by_category[receipt.category] = by_category.get(receipt.category, ZERO) + amount
    categories = [
        DashboardCategory(
            category=category,
            amount=_money(amount),
            percentage=_percentage(_money(amount), month_total),
        )
        for category, amount in sorted(
            by_category.items(), key=lambda entry: (-entry[1], entry[0])
        )
    ]
    expense_by_month: dict[int, Decimal] = {}
    for receipt, amount in year_rows:
        key = receipt.purchase_date.month
        expense_by_month[key] = expense_by_month.get(key, ZERO) + amount
    trend = [
        point.model_copy(
            update={"expense": _money(expense_by_month.get(point.month, ZERO))}
        )
        for point in view.monthly_trend
    ]
    daily: dict[int, Decimal] = {}
    for receipt, amount in month_rows:
        day = receipt.purchase_date.day
        daily[day] = daily.get(day, ZERO) + amount
    daily_spending = [
        DashboardSpendPoint(
            label=point.label, amount=_money(daily.get(int(point.label), ZERO))
        )
        for point in view.daily_spending
    ]
    weekly_spending = [
        DashboardSpendPoint(
            label=f"Week {week}",
            amount=sum(
                (point.amount for point in daily_spending[(week - 1) * 7 : week * 7]),
                ZERO,
            ),
        )
        for week in range(1, len(view.weekly_spending) + 1)
    ]
    return {
        "month_expense": month_total,
        "previous_month_expense": previous_total,
        "month_change_percentage": (
            None
            if previous_total == 0
            else _percentage(month_total - previous_total, previous_total)
        ),
        "year_expense": total(year_rows),
        "receipt_count": len(month_rows),
        "average_receipt": (
            _money(month_total / len(month_rows)) if month_rows else ZERO
        ),
        "largest_receipt": _money(max((a for _, a in month_rows), default=ZERO)),
        "categories": categories,
        "monthly_trend": trend,
        "top_merchants_month": _share_merchants(session, household_id, month_rows),
        "top_merchants_year": _share_merchants(session, household_id, year_rows),
        "daily_spending": daily_spending,
        "weekly_spending": weekly_spending,
    }


def _person_dashboard(
    session: Session,
    household_view: DashboardResponse,
    household_id: UUID,
    person_id: UUID,
) -> DashboardResponse:
    """The household view with every receipt-based figure replaced by the
    person's share of each receipt, plus household context (D7-D9).

    Linked people belong to another household; their view is there (X13).
    """
    person = session.execute(
        select(HouseholdMember, User)
        .join(User, User.id == HouseholdMember.user_id)
        .where(
            HouseholdMember.household_id == household_id,
            HouseholdMember.user_id == person_id,
            HouseholdMember.role != LINKED_ROLE,
        )
    ).one_or_none()
    if person is None:
        raise HouseholdMemberNotFoundError
    membership, user = person
    year, month, currency = (
        household_view.year,
        household_view.month,
        household_view.currency,
    )
    updates = _share_updates(
        session,
        household_view,
        household_id,
        lambda shares: shares.get(person_id, ZERO),
    )
    income_by_month: dict[int, Decimal] = {
        int(month_number): amount
        for month_number, amount in session.execute(
            select(
                func.extract("month", IncomeEntry.received_date),
                func.sum(IncomeEntry.amount),
            )
            .where(
                IncomeEntry.household_id == household_id,
                IncomeEntry.received_by_user_id == person_id,
                IncomeEntry.currency == currency,
                IncomeEntry.received_date >= date(year, 1, 1),
                IncomeEntry.received_date < date(year + 1, 1, 1),
            )
            .group_by(func.extract("month", IncomeEntry.received_date))
        )
    }
    trend = [
        point.model_copy(
            update={
                "income": _money(income_by_month.get(point.month, ZERO)),
                "household_expense": household_point.expense,
            }
        )
        for point, household_point in zip(
            updates["monthly_trend"], household_view.monthly_trend, strict=True
        )
    ]
    income_total = trend[month - 1].income

    net = next(
        (
            member.net
            for balance in household_balances(session, household_id=household_id)
            if balance.currency == currency
            for member in balance.members
            if member.user_id == person_id
        ),
        ZERO,
    )
    return household_view.model_copy(
        update={
            **updates,
            "monthly_trend": trend,
            "month_income": income_total,
            "month_balance": income_total - updates["month_expense"],
            "person_id": str(person_id),
            "person_name": user.display_name,
            "person_is_guest": membership.role == "guest",
            "household_month_expense": household_view.month_expense,
            "person_net_balance": _money(net),
        }
    )


def _share_merchants(
    session: Session, household_id: UUID, rows: list[tuple[Receipt, Decimal]]
) -> list[DashboardMerchant]:
    """Top five merchants by share, like `_merchant_rows`.

    A linked household's merchant shows only its name (X12): no id to
    open and no address.
    """
    amounts: dict[UUID | None, Decimal] = {}
    counts: dict[UUID | None, int] = {}
    for receipt, amount in rows:
        amounts[receipt.merchant_id] = amounts.get(receipt.merchant_id, ZERO) + amount
        counts[receipt.merchant_id] = counts.get(receipt.merchant_id, 0) + 1
    top = sorted(amounts.items(), key=lambda entry: -entry[1])[:5]
    ids = [merchant_id for merchant_id, _ in top if merchant_id is not None]
    merchants = (
        {
            merchant.id: merchant
            for merchant in session.scalars(
                select(Merchant).where(Merchant.id.in_(ids))
            )
        }
        if ids
        else {}
    )
    result = []
    for merchant_id, amount in top:
        merchant = merchants.get(merchant_id) if merchant_id else None
        own = merchant is not None and merchant.household_id == household_id
        result.append(
            DashboardMerchant(
                merchant_id=str(merchant_id) if merchant and own else None,
                name=merchant.name if merchant else "Unspecified merchant",
                address=merchant.address if merchant and own else None,
                amount=_money(amount),
                receipt_count=counts[merchant_id],
            )
        )
    return result


def _household_dashboard(
    session: Session, *, household_id: UUID, year: int, month: int
) -> DashboardResponse:
    household = session.get(Household, household_id)
    currency = household.default_currency if household else "EUR"
    month_start = date(year, month, 1)
    month_end = _next_month(year, month)
    previous_end = month_start
    previous_start = date(year - (month == 1), 12 if month == 1 else month - 1, 1)
    year_start = date(year, 1, 1)
    year_end = date(year + 1, 1, 1)

    month_total, receipt_count, average, largest = session.execute(
        select(
            func.coalesce(func.sum(Receipt.stated_total), 0),
            func.count(Receipt.id),
            func.coalesce(func.avg(Receipt.stated_total), 0),
            func.coalesce(func.max(Receipt.stated_total), 0),
        ).where(
            Receipt.household_id == household_id,
            Receipt.status == "approved",
            Receipt.currency == currency,
            Receipt.purchase_date >= month_start,
            Receipt.purchase_date < month_end,
        )
    ).one()
    previous_total = session.scalar(
        select(func.coalesce(func.sum(Receipt.stated_total), 0)).where(
            Receipt.household_id == household_id,
            Receipt.status == "approved",
            Receipt.currency == currency,
            Receipt.purchase_date >= previous_start,
            Receipt.purchase_date < previous_end,
        )
    )
    year_total = session.scalar(
        select(func.coalesce(func.sum(Receipt.stated_total), 0)).where(
            Receipt.household_id == household_id,
            Receipt.status == "approved",
            Receipt.currency == currency,
            Receipt.purchase_date >= year_start,
            Receipt.purchase_date < year_end,
        )
    )
    income_total = session.scalar(
        select(func.coalesce(func.sum(IncomeEntry.amount), 0)).where(
            IncomeEntry.household_id == household_id,
            IncomeEntry.currency == currency,
            IncomeEntry.received_date >= month_start,
            IncomeEntry.received_date < month_end,
        )
    )
    draft_count = (
        session.scalar(
            select(func.count(Receipt.id)).where(
                Receipt.household_id == household_id,
                Receipt.status == "draft",
            )
        )
        or 0
    )
    excluded_currency_count = (
        session.scalar(
            select(func.count(Receipt.id)).where(
                Receipt.household_id == household_id,
                Receipt.status == "approved",
                Receipt.currency != currency,
                Receipt.purchase_date >= month_start,
                Receipt.purchase_date < month_end,
            )
        )
        or 0
    )

    month_total = _money(month_total)
    previous_total = _money(previous_total)
    income_total = _money(income_total)
    category_rows = session.execute(
        select(Receipt.category, func.sum(Receipt.stated_total))
        .where(
            Receipt.household_id == household_id,
            Receipt.status == "approved",
            Receipt.currency == currency,
            Receipt.purchase_date >= month_start,
            Receipt.purchase_date < month_end,
        )
        .group_by(Receipt.category)
        .order_by(func.sum(Receipt.stated_total).desc())
    ).all()
    categories = [
        DashboardCategory(
            category=category,
            amount=_money(amount),
            percentage=(
                (_money(amount) / month_total * 100).quantize(Decimal("0.1"))
                if month_total
                else ZERO
            ),
        )
        for category, amount in category_rows
    ]

    expense_by_month = dict(
        session.execute(
            select(
                func.extract("month", Receipt.purchase_date),
                func.sum(Receipt.stated_total),
            )
            .where(
                Receipt.household_id == household_id,
                Receipt.status == "approved",
                Receipt.currency == currency,
                Receipt.purchase_date >= year_start,
                Receipt.purchase_date < year_end,
            )
            .group_by(func.extract("month", Receipt.purchase_date))
        ).all()
    )
    income_by_month = dict(
        session.execute(
            select(
                func.extract("month", IncomeEntry.received_date),
                func.sum(IncomeEntry.amount),
            )
            .where(
                IncomeEntry.household_id == household_id,
                IncomeEntry.currency == currency,
                IncomeEntry.received_date >= year_start,
                IncomeEntry.received_date < year_end,
            )
            .group_by(func.extract("month", IncomeEntry.received_date))
        ).all()
    )
    trend = [
        DashboardTrendPoint(
            month=index,
            label=calendar.month_abbr[index],
            expense=_money(expense_by_month.get(Decimal(index), 0)),
            income=_money(income_by_month.get(Decimal(index), 0)),
        )
        for index in range(1, 13)
    ]

    product_rows = session.execute(
        select(
            func.lower(func.btrim(ReceiptItem.description)).label("product"),
            func.sum(func.coalesce(ReceiptItem.quantity, 1)),
            func.count(func.distinct(ReceiptItem.receipt_id)),
            func.sum(ReceiptItem.line_total),
        )
        .join(Receipt, Receipt.id == ReceiptItem.receipt_id)
        .where(
            ReceiptItem.household_id == household_id,
            Receipt.status == "approved",
            Receipt.currency == currency,
            Receipt.purchase_date >= month_start,
            Receipt.purchase_date < month_end,
            is_product_line(),
        )
        .group_by("product")
        .order_by(
            func.count(func.distinct(ReceiptItem.receipt_id)).desc(),
            func.sum(ReceiptItem.line_total).desc(),
        )
        .limit(8)
    ).all()
    products = [
        DashboardProduct(
            description=row[0],
            quantity=Decimal(row[1] or 0),
            purchase_count=row[2],
            amount=_money(row[3]),
        )
        for row in product_rows
    ]
    family_rows = session.execute(
        select(
            func.coalesce(Product.family_name, "Other groceries"),
            func.sum(ReceiptItem.line_total),
        )
        .select_from(ReceiptItem)
        .join(Receipt, Receipt.id == ReceiptItem.receipt_id)
        .join(Product, Product.id == ReceiptItem.product_id, isouter=True)
        .where(
            ReceiptItem.household_id == household_id,
            Receipt.status == "approved",
            Receipt.category == "groceries",
            Receipt.currency == currency,
            Receipt.purchase_date >= month_start,
            Receipt.purchase_date < month_end,
            ReceiptItem.line_type == "product",
        )
        .group_by(Product.family_name)
        .order_by(func.sum(ReceiptItem.line_total).desc())
    ).all()
    grocery_total = sum((_money(row[1]) for row in family_rows), ZERO)
    families = [
        DashboardBreakdown(
            label=row[0],
            amount=_money(row[1]),
            percentage=(
                (_money(row[1]) / grocery_total * 100).quantize(Decimal("0.1"))
                if grocery_total
                else ZERO
            ),
        )
        for row in family_rows
    ]
    daily = dict(
        session.execute(
            select(Receipt.purchase_date, func.sum(Receipt.stated_total))
            .where(
                Receipt.household_id == household_id,
                Receipt.status == "approved",
                Receipt.currency == currency,
                Receipt.purchase_date >= month_start,
                Receipt.purchase_date < month_end,
            )
            .group_by(Receipt.purchase_date)
        ).all()
    )
    days = calendar.monthrange(year, month)[1]
    daily_spending = [
        DashboardSpendPoint(
            label=str(day), amount=_money(daily.get(date(year, month, day), 0))
        )
        for day in range(1, days + 1)
    ]
    weekly_spending = [
        DashboardSpendPoint(
            label=f"Week {week}",
            amount=sum(
                (point.amount for point in daily_spending[(week - 1) * 7 : week * 7]),
                ZERO,
            ),
        )
        for week in range(1, (days + 6) // 7 + 1)
    ]
    change = (
        None
        if previous_total == 0
        else ((month_total - previous_total) / previous_total * 100).quantize(
            Decimal("0.1")
        )
    )

    return DashboardResponse(
        year=year,
        month=month,
        currency=currency,
        month_expense=month_total,
        previous_month_expense=previous_total,
        month_change_percentage=change,
        month_income=income_total,
        month_balance=income_total - month_total,
        year_expense=_money(year_total),
        receipt_count=receipt_count,
        average_receipt=_money(average),
        largest_receipt=_money(largest),
        draft_count=draft_count,
        excluded_currency_count=excluded_currency_count,
        categories=categories,
        monthly_trend=trend,
        top_merchants_month=_merchant_rows(
            session,
            household_id=household_id,
            currency=currency,
            start=month_start,
            end=month_end,
        ),
        top_merchants_year=_merchant_rows(
            session,
            household_id=household_id,
            currency=currency,
            start=year_start,
            end=year_end,
        ),
        top_products=products,
        grocery_families=families,
        daily_spending=daily_spending,
        weekly_spending=weekly_spending,
        member_spending=_member_spending(
            session,
            household_id=household_id,
            currency=currency,
            start=month_start,
            end=month_end,
        ),
    )


def dashboard_csv(data: DashboardResponse) -> str:
    """Create an Excel-friendly, formula-safe CSV dashboard report."""

    def safe(value: object) -> object:
        if isinstance(value, str) and value.startswith(("=", "+", "-", "@")):
            return f"'{value}"
        return value

    output = StringIO(newline="")
    writer = csv.writer(output)

    def row(*values: object) -> None:
        writer.writerow([safe(value) for value in values])

    row("Expense Intelligence dashboard export")
    row("Period", f"{calendar.month_name[data.month]} {data.year}")
    row("Currency", data.currency)
    if data.person_id is not None:
        row("View", f"Share of {data.person_name or 'member'}")
        row("Household month expense", data.household_month_expense)
        row("Balance with household", data.person_net_balance)
    row()
    row("SUMMARY")
    row("Metric", "Value")
    row("Month expense", data.month_expense)
    row("Previous month expense", data.previous_month_expense)
    row("Month change percentage", data.month_change_percentage or "")
    row("Month income", data.month_income)
    row("Month balance", data.month_balance)
    row("Year expense", data.year_expense)
    row("Approved receipt count", data.receipt_count)
    row("Average receipt", data.average_receipt)
    row("Largest receipt", data.largest_receipt)
    row("Draft receipt count", data.draft_count)
    row("Other-currency receipts excluded", data.excluded_currency_count)
    row()
    row("CATEGORY BREAKDOWN")
    row("Category", "Amount", "Percentage")
    for item in data.categories:
        row(item.category, item.amount, item.percentage)
    row()
    row("TOP MERCHANTS - MONTH")
    row("Merchant", "Address", "Amount", "Receipt count")
    for item in data.top_merchants_month:
        row(item.name, item.address or "", item.amount, item.receipt_count)
    row()
    row("TOP MERCHANTS - YEAR")
    row("Merchant", "Address", "Amount", "Receipt count")
    for item in data.top_merchants_year:
        row(item.name, item.address or "", item.amount, item.receipt_count)
    row()
    row("MOST PURCHASED PRODUCTS - MONTH")
    row("Product", "Quantity", "Purchase count", "Amount")
    for item in data.top_products:
        row(item.description, item.quantity, item.purchase_count, item.amount)
    row()
    row("GROCERY FAMILY BREAKDOWN - MONTH")
    row("Family", "Amount", "Percentage")
    for item in data.grocery_families:
        row(item.label, item.amount, item.percentage)
    row()
    row("DAILY SPENDING - MONTH")
    row("Day", "Amount")
    for item in data.daily_spending:
        row(item.label, item.amount)
    row()
    row("WEEKLY SPENDING - MONTH")
    row("Week", "Amount")
    for item in data.weekly_spending:
        row(item.label, item.amount)
    row()
    row("MONTHLY TREND")
    row("Month", "Income", "Expense")
    for item in data.monthly_trend:
        row(item.label, item.income, item.expense)
    return "\ufeff" + output.getvalue()
