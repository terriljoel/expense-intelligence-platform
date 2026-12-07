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
    GroupPersonAdd,
    GroupPersonResponse,
)
from app.services.expense_group import (
    ExpenseGroupConflictError,
    ExpenseGroupForbiddenError,
    ExpenseGroupNotFoundError,
    ExpenseGroupValidationError,
    GroupActor,
    GroupPersonView,
    GroupView,
    add_person,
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

router = APIRouter(prefix="/groups", tags=["groups"])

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
