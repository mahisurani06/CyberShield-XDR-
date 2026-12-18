from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.auth.oauth2 import get_current_user
from app.database.database import get_db
from app.models.asset import Asset
from app.models.incident import Incident
from app.models.response_action import ResponseAction
from app.models.user import User
from app.schemas.response_action import (
    ResponseActionCreate,
    ResponseActionReject,
    ResponseActionResponse,
)
from app.security.roles import analyst_required
from app.services.websocket_manager import manager
from app.services.provider_identity import (
    ProviderIdentityValidationError,
    bind_approved_identity,
)
from app.utils.audit import create_audit_log
from app.services.response_execution import (
    queue_response_action,
    response_executor_required,
)


router = APIRouter(tags=["Response Actions"])


def _action_event(action: ResponseAction) -> dict:
    return {
        "type": "response_action",
        "id": action.id,
        "incident_id": action.incident_id,
        "action_type": action.action_type,
        "status": action.status,
    }


def _ensure_active_incident(incident: Incident) -> None:
    if incident.status == "Resolved":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Response actions are not allowed for resolved incidents"
        )


def _authorize_idempotency_replay(
    existing: ResponseAction,
    incident_id: int,
    action_data: ResponseActionCreate,
    current_user: User,
) -> ResponseAction:
    if existing.requested_by != current_user.email:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to reuse this idempotency key",
        )

    if existing.incident_id != incident_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Idempotency key already belongs to another incident",
        )

    if (
        existing.action_type != action_data.action_type
        or existing.target_asset_id != action_data.target_asset_id
        or existing.target_value != action_data.target_value
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Idempotency key does not match the original request",
        )

    return existing


@router.post(
    "/incidents/{incident_id}/response-actions",
    response_model=ResponseActionResponse
)
async def create_response_action(
    incident_id: int,
    action_data: ResponseActionCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(analyst_required)
):
    incident = db.query(Incident).filter(
        Incident.id == incident_id
    ).first()
    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found"
        )
    _ensure_active_incident(incident)

    existing = db.query(ResponseAction).filter(
        ResponseAction.idempotency_key == action_data.idempotency_key
    ).first()
    if existing is not None:
        return _authorize_idempotency_replay(
            existing,
            incident_id,
            action_data,
            current_user,
        )

    if action_data.target_asset_id is not None:
        target_asset = db.query(Asset).filter(
            Asset.id == action_data.target_asset_id
        ).first()
        if target_asset is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Target asset not found"
            )

    action = ResponseAction(
        incident_id=incident_id,
        action_type=action_data.action_type,
        status="REQUESTED",
        requested_by=current_user.email,
        target_asset_id=action_data.target_asset_id,
        target_value=action_data.target_value,
        idempotency_key=action_data.idempotency_key,
    )
    db.add(action)

    try:
        db.flush()
        create_audit_log(
            db=db,
            user_email=current_user.email,
            action="Response action requested",
            module="response_actions",
            details=(
                f"action_id={action.id}; incident_id={incident_id}; "
                f"action_type={action.action_type}; "
                f"target_asset_id={action.target_asset_id}; "
                f"target_value={action.target_value}"
            ),
            commit=False
        )
        db.commit()
        db.refresh(action)
    except IntegrityError:
        db.rollback()
        existing = db.query(ResponseAction).filter(
            ResponseAction.idempotency_key == action_data.idempotency_key
        ).first()
        if existing is not None:
            return _authorize_idempotency_replay(
                existing,
                incident_id,
                action_data,
                current_user,
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Idempotency key already exists"
        )
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Response action could not be saved"
        )

    await manager.broadcast(_action_event(action))
    return action


@router.get(
    "/incidents/{incident_id}/response-actions",
    response_model=list[ResponseActionResponse]
)
def list_response_actions(
    incident_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    incident = db.query(Incident).filter(
        Incident.id == incident_id
    ).first()
    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found"
        )

    return db.query(ResponseAction).filter(
        ResponseAction.incident_id == incident_id
    ).order_by(ResponseAction.id).all()


@router.get(
    "/response-actions/{action_id}",
    response_model=ResponseActionResponse
)
def get_response_action(
    action_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    action = db.query(ResponseAction).filter(
        ResponseAction.id == action_id
    ).first()
    if action is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Response action not found"
        )
    return action


@router.post(
    "/response-actions/{action_id}/approve",
    response_model=ResponseActionResponse
)
async def approve_response_action(
    action_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(analyst_required)
):
    action = db.query(ResponseAction).filter(
        ResponseAction.id == action_id
    ).first()
    if action is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Response action not found"
        )
    if action.status != "REQUESTED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only requested actions can be approved"
        )
    _ensure_independent_reviewer(action, current_user)

    incident = db.query(Incident).filter(
        Incident.id == action.incident_id
    ).first()
    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found"
        )
    _ensure_active_incident(incident)

    try:
        bind_approved_identity(
            db,
            action,
            incident_asset_id=incident.asset_id,
        )
    except ProviderIdentityValidationError as error:
        create_audit_log(
            db=db,
            user_email=current_user.email,
            action="Response action approval rejected",
            module="response_actions",
            details=(
                f"action_id={action.id}; incident_id={action.incident_id}; "
                f"action_type={action.action_type}; "
                f"failure_category=IDENTITY_VALIDATION; "
                f"provider_invoked=false; reason={str(error)[:500]}"
            ),
            commit=False,
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from error

    action.status = "APPROVED"
    action.approved_by = current_user.email
    action.approved_at = datetime.utcnow()
    create_audit_log(
        db=db,
        user_email=current_user.email,
        action="Response action approved",
        module="response_actions",
        details=(
            f"action_id={action.id}; incident_id={action.incident_id}; "
            f"action_type={action.action_type}"
        ),
        commit=False
    )
    try:
        db.commit()
        db.refresh(action)
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Response action approval could not be saved"
        )

    await manager.broadcast(_action_event(action))
    return action


@router.post(
    "/response-actions/{action_id}/execute",
    response_model=ResponseActionResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def execute_response_action_route(
    action_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(response_executor_required),
):
    return await queue_response_action(action_id, db, current_user)


def _ensure_independent_reviewer(
    action: ResponseAction,
    current_user: User,
) -> None:
    if action.requested_by == current_user.email:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Requesters cannot review their own response actions",
        )


@router.post(
    "/response-actions/{action_id}/reject",
    response_model=ResponseActionResponse
)
async def reject_response_action(
    action_id: int,
    rejection: ResponseActionReject,
    db: Session = Depends(get_db),
    current_user: User = Depends(analyst_required)
):
    action = db.query(ResponseAction).filter(
        ResponseAction.id == action_id
    ).first()
    if action is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Response action not found"
        )
    if action.status != "REQUESTED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only requested actions can be rejected"
        )
    _ensure_independent_reviewer(action, current_user)

    action.status = "REJECTED"
    action.error_message = rejection.reason
    create_audit_log(
        db=db,
        user_email=current_user.email,
        action="Response action rejected",
        module="response_actions",
        details=(
            f"action_id={action.id}; incident_id={action.incident_id}; "
            f"action_type={action.action_type}; reason={rejection.reason}"
        ),
        commit=False
    )
    try:
        db.commit()
        db.refresh(action)
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Response action rejection could not be saved"
        )

    await manager.broadcast(_action_event(action))
    return action
