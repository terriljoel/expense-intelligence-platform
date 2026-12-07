"""Split a receipt line or the whole bill between members (spec R1-R11)."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.dependencies import CurrentPrincipal, get_current_principal
from app.db.session import get_db_session
from app.schemas.receipt import ReceiptItemResponse
from app.schemas.split import BillSplitResponse, SplitRequest
from app.services.receipt import (
    ReceiptItemNotFoundError,
    ReceiptNotEditableError,
    ReceiptNotFoundError,
)
from app.services.split import (
    ShareInput,
    SplitScopeConflictError,
    SplitValidationError,
    clear_bill_split,
    clear_item_split,
    set_bill_split,
    set_item_split,
)

router = APIRouter(prefix="/receipts", tags=["splits"])

_ERRORS: dict[type[Exception], tuple[int, Callable[[Exception], str]]] = {
    ReceiptNotFoundError: (status.HTTP_404_NOT_FOUND, lambda _: "Receipt not found"),
    ReceiptItemNotFoundError: (
        status.HTTP_404_NOT_FOUND,
        lambda _: "Receipt item not found",
    ),
    ReceiptNotEditableError: (
        status.HTTP_409_CONFLICT,
        lambda _: "Only draft receipts can be edited",
    ),
    SplitScopeConflictError: (
        status.HTTP_409_CONFLICT,
        lambda _: "Clear the whole-bill split first",
    ),
    SplitValidationError: (status.HTTP_422_UNPROCESSABLE_CONTENT, str),
}


@contextmanager
def _split_errors() -> Iterator[None]:
    try:
        yield
    except tuple(_ERRORS) as exc:
        code, detail = _ERRORS[type(exc)]
        raise HTTPException(status_code=code, detail=detail(exc)) from exc


def _inputs(payload: SplitRequest) -> list[ShareInput]:
    return [ShareInput(share.user_id, share.value) for share in payload.shares]


@router.put("/{receipt_id}/items/{item_id}/split", response_model=ReceiptItemResponse)
def put_item_split(
    receipt_id: UUID,
    item_id: UUID,
    payload: SplitRequest,
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> ReceiptItemResponse:
    with _split_errors():
        item = set_item_split(
            session,
            household_id=principal.household_id,
            receipt_id=receipt_id,
            item_id=item_id,
            actor_user_id=principal.user_id,
            split_type=payload.split_type,
            inputs=_inputs(payload),
        )
    return ReceiptItemResponse.model_validate(item)


@router.delete(
    "/{receipt_id}/items/{item_id}/split", status_code=status.HTTP_204_NO_CONTENT
)
def delete_item_split(
    receipt_id: UUID,
    item_id: UUID,
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> None:
    with _split_errors():
        clear_item_split(
            session,
            household_id=principal.household_id,
            receipt_id=receipt_id,
            item_id=item_id,
            actor_user_id=principal.user_id,
        )


@router.put("/{receipt_id}/split", response_model=BillSplitResponse)
def put_bill_split(
    receipt_id: UUID,
    payload: SplitRequest,
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> BillSplitResponse:
    with _split_errors():
        result = set_bill_split(
            session,
            household_id=principal.household_id,
            receipt_id=receipt_id,
            actor_user_id=principal.user_id,
            split_type=payload.split_type,
            inputs=_inputs(payload),
        )
    return BillSplitResponse.model_validate(result)


@router.delete("/{receipt_id}/split", status_code=status.HTTP_204_NO_CONTENT)
def delete_bill_split(
    receipt_id: UUID,
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> None:
    with _split_errors():
        clear_bill_split(
            session,
            household_id=principal.household_id,
            receipt_id=receipt_id,
            actor_user_id=principal.user_id,
        )
