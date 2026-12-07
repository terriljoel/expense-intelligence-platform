from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.api.dependencies import CurrentPrincipal, get_current_principal
from app.db.session import get_db_session
from app.schemas.dashboard import DashboardResponse
from app.services.dashboard import build_dashboard, dashboard_csv
from app.services.household import HouseholdMemberNotFoundError


router = APIRouter(prefix="/dashboard", tags=["dashboard"])


def _period(year: int | None, month: int | None) -> tuple[int, int]:
    """Default to the current year/month, evaluated per request."""
    today = date.today()
    return year or today.year, month or today.month


def _dashboard(
    session: Session,
    principal: CurrentPrincipal,
    year: int,
    month: int,
    person_id: UUID | None,
) -> DashboardResponse:
    try:
        return build_dashboard(
            session,
            household_id=principal.household_id,
            year=year,
            month=month,
            person_id=person_id,
        )
    except HouseholdMemberNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Person not found"
        ) from exc


@router.get("", response_model=DashboardResponse)
def get_dashboard(
    year: int | None = Query(default=None, ge=2000, le=2100),
    month: int | None = Query(default=None, ge=1, le=12),
    person_id: UUID | None = Query(default=None),
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> DashboardResponse:
    year, month = _period(year, month)
    return _dashboard(session, principal, year, month, person_id)


@router.get("/export.csv", response_class=Response)
def export_dashboard_csv(
    year: int | None = Query(default=None, ge=2000, le=2100),
    month: int | None = Query(default=None, ge=1, le=12),
    person_id: UUID | None = Query(default=None),
    principal: CurrentPrincipal = Depends(get_current_principal),
    session: Session = Depends(get_db_session),
) -> Response:
    year, month = _period(year, month)
    report = _dashboard(session, principal, year, month, person_id)
    filename = f"expense-dashboard-{year}-{month:02d}.csv"
    return Response(
        content=dashboard_csv(report).encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
