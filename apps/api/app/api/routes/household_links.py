"""Link households to split expenses across them (specs/cross-household X1-X5)."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.api.dependencies import (
    CurrentPrincipal,
    get_current_principal,
    is_household_admin,
    require_household_admin,
)
from app.db.session import get_db_session
from app.schemas.household_link import (
    HouseholdLinkRequest,
    HouseholdLinkResponse,
    SharedReceiptResponse,
)
from app.services.household_link import (
    HouseholdLinkConflictError,
    HouseholdLinkForbiddenError,
    HouseholdLinkNotFoundError,
    LinkView,
    accept_link,
    cancel_link,
    decline_link,
    list_links,
    request_link,
    unlink,
)
from app.services.shared_receipt import shared_receipts

router = APIRouter(prefix="/household-links", tags=["household links"])
shared_router = APIRouter(tags=["household links"])

_NOT_FOUND = HTTPException(
    status_code=status.HTTP_404_NOT_FOUND, detail="Link not found"
)


def _response(view: LinkView) -> HouseholdLinkResponse:
    link = view.link
    return HouseholdLinkResponse(
        id=link.id,
        direction=view.direction,
        status=link.status,
        other_household_id=view.other_household_id,
        other_household_name=view.other_household_name,
        invited_email=link.invited_email if view.direction == "outgoing" else None,
        requested_by_name=view.requested_by_name,
        created_at=link.created_at,
    )


@router.post("", status_code=status.HTTP_202_ACCEPTED)
def post_household_link(
    payload: HouseholdLinkRequest,
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> Response:
    """Always 202: the answer never reveals whether the email has an account."""
    request_link(
        session,
        household_id=principal.household_id,
        actor_user_id=principal.user_id,
        email=payload.email,
    )
    return Response(status_code=status.HTTP_202_ACCEPTED)


@router.get("", response_model=list[HouseholdLinkResponse])
def get_household_links(
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> list[HouseholdLinkResponse]:
    return [
        _response(view)
        for view in list_links(session, household_id=principal.household_id)
    ]


@router.post("/{link_id}/accept", status_code=status.HTTP_204_NO_CONTENT)
def post_accept_link(
    link_id: UUID,
    principal: CurrentPrincipal = Depends(require_household_admin),
    session: Session = Depends(get_db_session),
) -> Response:
    try:
        accept_link(
            session,
            link_id=link_id,
            household_id=principal.household_id,
            actor_user_id=principal.user_id,
        )
    except HouseholdLinkNotFoundError as exc:
        raise _NOT_FOUND from exc
    except HouseholdLinkConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="These households are already linked",
        ) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{link_id}/decline", status_code=status.HTTP_204_NO_CONTENT)
def post_decline_link(
    link_id: UUID,
    principal: CurrentPrincipal = Depends(require_household_admin),
    session: Session = Depends(get_db_session),
) -> Response:
    try:
        decline_link(
            session,
            link_id=link_id,
            household_id=principal.household_id,
            actor_user_id=principal.user_id,
        )
    except HouseholdLinkNotFoundError as exc:
        raise _NOT_FOUND from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{link_id}/cancel", status_code=status.HTTP_204_NO_CONTENT)
def post_cancel_link(
    link_id: UUID,
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> Response:
    try:
        cancel_link(
            session,
            link_id=link_id,
            household_id=principal.household_id,
            actor_user_id=principal.user_id,
            is_admin=is_household_admin(principal),
        )
    except HouseholdLinkNotFoundError as exc:
        raise _NOT_FOUND from exc
    except HouseholdLinkForbiddenError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the person who asked, or an owner, can cancel",
        ) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{link_id}/unlink", status_code=status.HTTP_204_NO_CONTENT)
def post_unlink(
    link_id: UUID,
    principal: CurrentPrincipal = Depends(require_household_admin),
    session: Session = Depends(get_db_session),
) -> Response:
    try:
        unlink(
            session,
            link_id=link_id,
            household_id=principal.household_id,
            actor_user_id=principal.user_id,
        )
    except HouseholdLinkNotFoundError as exc:
        raise _NOT_FOUND from exc
    except HouseholdLinkConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="These households share an open group; close it first",
        ) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@shared_router.get("/shared-receipts", response_model=list[SharedReceiptResponse])
def get_shared_receipts(
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> list[SharedReceiptResponse]:
    """Linked households' receipts we share: read-only summaries (X12)."""
    return [
        SharedReceiptResponse.model_validate(receipt)
        for receipt in shared_receipts(session, household_id=principal.household_id)
    ]
