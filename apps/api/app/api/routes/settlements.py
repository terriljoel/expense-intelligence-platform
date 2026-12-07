"""Household balances and recorded settle-ups (spec R12-R16)."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.dependencies import (
    CurrentPrincipal,
    get_current_principal,
    is_household_admin,
)
from app.db.session import get_db_session
from app.schemas.settlement import (
    CurrencyBalanceResponse,
    LinkedBalanceResponse,
    SettlementCreate,
    SettlementResponse,
)
from app.services.settlement import (
    SettlementForbiddenError,
    SettlementNotFoundError,
    SettlementValidationError,
    delete_settlement,
    household_balances,
    linked_balances,
    record_settlement,
    list_settlements,
)

router = APIRouter(tags=["settlements"])


@router.get("/balances", response_model=list[CurrencyBalanceResponse])
def get_balances(
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> list[CurrencyBalanceResponse]:
    return [
        CurrencyBalanceResponse.model_validate(balance)
        for balance in household_balances(session, household_id=principal.household_id)
    ]


@router.get("/balances/linked", response_model=list[LinkedBalanceResponse])
def get_linked_balances(
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> list[LinkedBalanceResponse]:
    return [
        LinkedBalanceResponse.model_validate(balance)
        for balance in linked_balances(session, household_id=principal.household_id)
    ]


@router.get("/settlements", response_model=list[SettlementResponse])
def get_settlements(
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> list[SettlementResponse]:
    return [
        SettlementResponse.model_validate(settlement)
        for settlement in list_settlements(session, household_id=principal.household_id)
    ]


@router.post(
    "/settlements",
    response_model=SettlementResponse,
    status_code=status.HTTP_201_CREATED,
)
def post_settlement(
    payload: SettlementCreate,
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> SettlementResponse:
    try:
        settlement = record_settlement(
            session,
            household_id=principal.household_id,
            ledger_household_id=payload.ledger_household_id,
            actor_user_id=principal.user_id,
            actor_is_admin=is_household_admin(principal),
            from_user_id=payload.from_user_id,
            to_user_id=payload.to_user_id,
            amount=payload.amount,
            currency=payload.currency,
            settled_on=payload.settled_on,
            note=payload.note,
        )
    except SettlementForbiddenError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the payer, the receiver or an owner can record this",
        ) from exc
    except SettlementValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    return SettlementResponse.model_validate(settlement)


@router.delete("/settlements/{settlement_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_settlement(
    settlement_id: UUID,
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> None:
    try:
        delete_settlement(
            session,
            household_id=principal.household_id,
            settlement_id=settlement_id,
            actor_user_id=principal.user_id,
            actor_is_admin=is_household_admin(principal),
        )
    except SettlementNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Settle-up not found"
        ) from exc
    except SettlementForbiddenError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only its creator or an owner can delete this",
        ) from exc
