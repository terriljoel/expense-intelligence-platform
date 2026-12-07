"""Expense groups: trips, events, shared costs (specs/groups/spec.md)."""

from collections.abc import Callable
from typing import TypeVar
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.api.dependencies import (
    CurrentPrincipal,
    get_current_principal,
    is_household_admin,
)
from app.db.session import get_db_session
from app.schemas.expense_group import (
    ExpenseGroupCreate,
    ExpenseGroupResponse,
    ExpenseGroupUpdate,
    GroupBalanceResponse,
    GroupBillResponse,
    GroupPersonAdd,
    GroupPersonResponse,
    GroupSettlementCreate,
    QuickBillCreate,
    ReceiptGroupUpdate,
    ShareHouseholdUpdate,
)
from app.schemas.payment import PaymentMethodResponse
from app.schemas.settlement import SettlementResponse
from app.services.expense_group import (
    ExpenseGroupConflictError,
    ExpenseGroupForbiddenError,
    ExpenseGroupNotFoundError,
    ExpenseGroupValidationError,
    GroupActor,
    GroupPersonView,
    GroupView,
    add_person,
    can_manage,
    create_group,
    delete_group,
    get_group,
    group_candidates,
    group_view,
    list_groups,
    remove_person,
    set_status,
    update_group,
)
from app.services.group_balance import group_balance, record_group_settlement
from app.services.group_bill import add_quick_bill, list_bills, set_receipt_group
from app.services.settlement import (
    SettlementForbiddenError,
    SettlementValidationError,
)
from app.services.payment_method import list_payment_methods
from app.services.share_household import (
    ShareHouseholdError,
    ShareHouseholdNotFoundError,
    own_households,
    set_group_share_household,
    set_receipt_share_household,
)
from app.services.split import ShareInput

router = APIRouter(prefix="/groups", tags=["groups"])
receipt_group_router = APIRouter(tags=["groups"])

T = TypeVar("T")


def actor_of(principal: CurrentPrincipal) -> GroupActor:
    return GroupActor(
        user_id=principal.user_id,
        household_id=principal.household_id,
        is_admin=is_household_admin(principal),
    )


def run_group_action(action: Callable[[], T]) -> T:
    """Map the group service's errors to HTTP answers."""
    try:
        return action()
    except ExpenseGroupNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Group not found") from exc
    except ExpenseGroupForbiddenError as exc:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Only the group's manager or a household owner can do this",
        ) from exc
    except ExpenseGroupConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except ExpenseGroupValidationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc


def _person(person: GroupPersonView) -> GroupPersonResponse:
    return GroupPersonResponse(
        user_id=person.user_id,
        display_name=person.display_name,
        household_name=person.household_name,
        role=person.role,
        is_active=person.is_active,
        is_manager=person.is_manager,
    )


def _response(view: GroupView) -> ExpenseGroupResponse:
    group = view.group
    return ExpenseGroupResponse(
        id=group.id,
        household_id=group.household_id,
        household_name=view.household_name,
        name=group.name,
        kind=group.kind,
        currency=group.currency,
        starts_on=group.starts_on,
        ends_on=group.ends_on,
        status=group.status,
        manager_user_id=group.manager_user_id,
        can_manage=view.can_manage,
        people=[_person(person) for person in view.people],
        my_share_household_id=view.my_share_household_id,
        created_at=group.created_at,
    )


@router.post("", response_model=ExpenseGroupResponse, status_code=201)
def post_group(
    payload: ExpenseGroupCreate,
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> ExpenseGroupResponse:
    actor = actor_of(principal)
    group = run_group_action(
        lambda: create_group(
            session,
            actor=actor,
            actor_role=principal.role,
            name=payload.name,
            kind=payload.kind,
            currency=payload.currency,
            starts_on=payload.starts_on,
            ends_on=payload.ends_on,
        )
    )
    return _response(group_view(session, group, actor))


@router.get("", response_model=list[ExpenseGroupResponse])
def get_groups(
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> list[ExpenseGroupResponse]:
    actor = actor_of(principal)
    return [
        _response(group_view(session, group, actor))
        for group in list_groups(session, actor=actor)
    ]


@router.get("/{group_id}", response_model=ExpenseGroupResponse)
def get_one_group(
    group_id: UUID,
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> ExpenseGroupResponse:
    actor = actor_of(principal)
    group = run_group_action(lambda: get_group(session, group_id=group_id, actor=actor))
    return _response(group_view(session, group, actor))


@router.patch("/{group_id}", response_model=ExpenseGroupResponse)
def patch_group(
    group_id: UUID,
    payload: ExpenseGroupUpdate,
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> ExpenseGroupResponse:
    actor = actor_of(principal)
    changes = payload.model_dump(exclude_unset=True)
    if changes.get("name", "") is None or changes.get("kind", "") is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Name and kind cannot be empty"
        )
    group = run_group_action(
        lambda: update_group(session, group_id=group_id, actor=actor, changes=changes)
    )
    return _response(group_view(session, group, actor))


@router.get("/{group_id}/candidates", response_model=list[GroupPersonResponse])
def get_candidates(
    group_id: UUID,
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> list[GroupPersonResponse]:
    """People who can be added: this household's and linked households' (GR2)."""
    actor = actor_of(principal)
    people = run_group_action(
        lambda: group_candidates(session, group_id=group_id, actor=actor)
    )
    return [_person(person) for person in people]


@router.post("/{group_id}/people", status_code=status.HTTP_204_NO_CONTENT)
def post_person(
    group_id: UUID,
    payload: GroupPersonAdd,
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> Response:
    actor = actor_of(principal)
    run_group_action(
        lambda: add_person(
            session, group_id=group_id, actor=actor, user_id=payload.user_id
        )
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/{group_id}/people/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_person(
    group_id: UUID,
    user_id: UUID,
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> Response:
    actor = actor_of(principal)
    run_group_action(
        lambda: remove_person(session, group_id=group_id, actor=actor, user_id=user_id)
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{group_id}/close", response_model=ExpenseGroupResponse)
def post_close(
    group_id: UUID,
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> ExpenseGroupResponse:
    actor = actor_of(principal)
    group = run_group_action(
        lambda: set_status(session, group_id=group_id, actor=actor, status="closed")
    )
    return _response(group_view(session, group, actor))


@router.post("/{group_id}/reopen", response_model=ExpenseGroupResponse)
def post_reopen(
    group_id: UUID,
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> ExpenseGroupResponse:
    actor = actor_of(principal)
    group = run_group_action(
        lambda: set_status(session, group_id=group_id, actor=actor, status="open")
    )
    return _response(group_view(session, group, actor))


@router.delete("/{group_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_one_group(
    group_id: UUID,
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> Response:
    actor = actor_of(principal)
    run_group_action(lambda: delete_group(session, group_id=group_id, actor=actor))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{group_id}/bills", response_model=list[GroupBillResponse])
def get_bills(
    group_id: UUID,
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> list[GroupBillResponse]:
    """GR5: every household's bills in the group, as summaries."""
    actor = actor_of(principal)
    bills = run_group_action(
        lambda: list_bills(session, group_id=group_id, actor=actor)
    )
    return [GroupBillResponse.model_validate(bill) for bill in bills]


@router.post("/{group_id}/bills", response_model=GroupBillResponse, status_code=201)
def post_bill(
    group_id: UUID,
    payload: QuickBillCreate,
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> GroupBillResponse:
    """GR4: a bill typed into the group; it counts at once."""
    actor = actor_of(principal)
    receipt = run_group_action(
        lambda: add_quick_bill(
            session,
            group_id=group_id,
            actor=actor,
            description=payload.description,
            amount=payload.amount,
            purchase_date=payload.purchase_date,
            category=payload.category,
            payer_user_id=payload.payer_user_id,
            payment_method_id=payload.payment_method_id,
            split_type=payload.split_type,
            shares=[ShareInput(s.user_id, s.value) for s in payload.shares],
            record_in_household_id=payload.record_in_household_id,
        )
    )
    (bill,) = [
        bill
        for bill in list_bills(session, group_id=group_id, actor=actor)
        if bill.id == receipt.id
    ]
    return GroupBillResponse.model_validate(bill)


@router.get("/{group_id}/balance", response_model=GroupBalanceResponse)
def get_balance(
    group_id: UUID,
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> GroupBalanceResponse:
    """GR6, GR7: one balance per person and the fewest payments to settle."""
    actor = actor_of(principal)
    group = run_group_action(lambda: get_group(session, group_id=group_id, actor=actor))
    return GroupBalanceResponse.model_validate(group_balance(session, group))


@router.post(
    "/{group_id}/settlements", response_model=SettlementResponse, status_code=201
)
def post_group_settlement(
    group_id: UUID,
    payload: GroupSettlementCreate,
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> SettlementResponse:
    """GR8: record a payment between two people of the group."""
    actor = actor_of(principal)
    group = run_group_action(lambda: get_group(session, group_id=group_id, actor=actor))
    try:
        settlement = record_group_settlement(
            session,
            group=group,
            actor_user_id=principal.user_id,
            actor_can_manage=can_manage(group, actor),
            from_user_id=payload.from_user_id,
            to_user_id=payload.to_user_id,
            amount=payload.amount,
            settled_on=payload.settled_on,
            note=payload.note,
        )
    except SettlementValidationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    except SettlementForbiddenError as exc:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Only the two people, the manager or a household owner can record this",
        ) from exc
    return SettlementResponse.model_validate(settlement)


@receipt_group_router.put(
    "/receipts/{receipt_id}/group", response_model=ReceiptGroupUpdate
)
def put_receipt_group(
    receipt_id: UUID,
    payload: ReceiptGroupUpdate,
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> ReceiptGroupUpdate:
    """GR4: put one of our receipts into a group (or take it out with null)."""
    actor = actor_of(principal)
    receipt = run_group_action(
        lambda: set_receipt_group(
            session, receipt_id=receipt_id, group_id=payload.group_id, actor=actor
        )
    )
    return ReceiptGroupUpdate(group_id=receipt.group_id)


def _run_share_choice(action: Callable[[], None]) -> Response:
    try:
        action()
    except ShareHouseholdNotFoundError as exc:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "No share of yours here"
        ) from exc
    except ShareHouseholdError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@receipt_group_router.put(
    "/receipts/{receipt_id}/my-share", status_code=status.HTTP_204_NO_CONTENT
)
def put_my_receipt_share(
    receipt_id: UUID,
    payload: ShareHouseholdUpdate,
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> Response:
    """GR15: which of my households counts my share of this receipt."""
    return _run_share_choice(
        lambda: set_receipt_share_household(
            session,
            receipt_id=receipt_id,
            user_id=principal.user_id,
            household_id=payload.household_id,
        )
    )


@router.put("/{group_id}/my-share", status_code=status.HTTP_204_NO_CONTENT)
def put_my_group_share(
    group_id: UUID,
    payload: ShareHouseholdUpdate,
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> Response:
    """GR15: my default for this group's bills."""
    actor = actor_of(principal)
    run_group_action(lambda: get_group(session, group_id=group_id, actor=actor))
    return _run_share_choice(
        lambda: set_group_share_household(
            session,
            group_id=group_id,
            user_id=principal.user_id,
            household_id=payload.household_id,
        )
    )


@router.get(
    "/{group_id}/my-payment-methods", response_model=list[PaymentMethodResponse]
)
def get_my_payment_methods(
    group_id: UUID,
    household_id: UUID,
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> list[PaymentMethodResponse]:
    """GR14: my own payment methods in a household I may record a bill in."""
    actor = actor_of(principal)
    run_group_action(lambda: get_group(session, group_id=group_id, actor=actor))
    if household_id != principal.household_id and household_id not in own_households(
        session, principal.user_id
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Household not found")
    methods = list_payment_methods(
        session, household_id=household_id, user_id=principal.user_id
    )
    return [PaymentMethodResponse.model_validate(method) for method in methods]
