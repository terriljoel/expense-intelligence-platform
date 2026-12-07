from sqlalchemy.orm import configure_mappers

from app.db.base import Base
from app.models import (
    AuditEvent,
    AuthSession,
    Household,
    HouseholdInvitation,
    HouseholdLink,
    HouseholdMember,
    IncomeEntry,
    KnowledgeDocument,
    KnowledgeFact,
    LoginFailure,
    Merchant,
    PaymentMethod,
    Product,
    ProductAlias,
    ProductEnrichmentRun,
    ProductEvidence,
    Receipt,
    ReceiptBillSplit,
    ReceiptCapture,
    ReceiptItem,
    ReceiptItemShare,
    ReceiptPayment,
    RecurringExpense,
    Settlement,
    User,
    UserCredential,
)


def test_all_expected_tables_are_registered() -> None:
    expected_tables = {
        "users",
        "households",
        "household_members",
        "household_invitations",
        "merchants",
        "payment_methods",
        "receipts",
        "receipt_items",
        "receipt_payments",
        "receipt_item_shares",
        "receipt_bill_splits",
        "settlements",
        "household_links",
        "receipt_captures",
        "recurring_expenses",
        "products",
        "product_aliases",
        "product_enrichment_runs",
        "product_evidence",
        "audit_events",
        "income_entries",
        "knowledge_documents",
        "knowledge_facts",
        "auth_sessions",
        "user_credentials",
        "login_failures",
    }

    assert set(Base.metadata.tables) == expected_tables


def test_all_mappers_can_be_configured() -> None:
    configure_mappers()


def test_models_use_expected_table_names() -> None:
    models = (
        AuditEvent,
        AuthSession,
        User,
        Household,
        HouseholdInvitation,
        HouseholdLink,
        HouseholdMember,
        IncomeEntry,
        KnowledgeDocument,
        KnowledgeFact,
        LoginFailure,
        Merchant,
        PaymentMethod,
        Product,
        ProductAlias,
        ProductEnrichmentRun,
        ProductEvidence,
        Receipt,
        ReceiptBillSplit,
        ReceiptCapture,
        ReceiptItem,
        ReceiptItemShare,
        ReceiptPayment,
        RecurringExpense,
        Settlement,
        UserCredential,
    )

    assert {model.__tablename__ for model in models} == set(Base.metadata.tables)
