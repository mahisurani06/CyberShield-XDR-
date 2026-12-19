import json
from datetime import datetime
from uuid import uuid4

from fastapi import Depends, HTTPException, status
from sqlalchemy import update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.auth.oauth2 import get_current_user
from app.core.config import (
    MDE_PROVIDER_ENABLED,
    RESPONSE_ENABLED_PROVIDERS,
    RESPONSE_EXECUTION_DRY_RUN_DEFAULT,
    RESPONSE_PROVIDER_TIMEOUT_SECONDS,
)
from app.database.database import get_db
from app.models.incident import Incident
from app.models.response_action import ResponseAction
from app.models.user import User
from app.schemas.response_execution import (
    ProviderErrorCode,
    ProviderResult,
    ResponseExecutionRequest,
)
from app.services.response_action_state import (
    EXECUTABLE_STATUS,
    FAILED_STATUS,
    RUNNING_STATUS,
    SUCCEEDED_STATUS,
    ensure_executable,
)
from app.services.response_providers import (
    ProviderExecutionTimeout,
    ResponseProviderRegistry,
)
from app.services.provider_results import create_unknown_provider_result
from app.services.websocket_manager import manager
from app.utils.audit import create_audit_log


def response_executor_required(
    current_user: User = Depends(get_current_user),
) -> User:
    if current_user.role not in {"analyst", "admin"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Response execution access required",
        )
    return current_user


async def queue_response_action(
    action_id: int,
    db: Session,
    current_user: User,
) -> ResponseAction:
    action = db.query(ResponseAction).filter(
        ResponseAction.id == action_id
    ).first()
    if action is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Response action not found",
        )

    incident = db.query(Incident).filter(
        Incident.id == action.incident_id
    ).first()
    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found",
        )
    if incident.status == "Resolved":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Response actions are not allowed for resolved incidents",
        )
    ensure_executable(action.status)

    create_audit_log(
        db=db,
        user_email=current_user.email,
        action="Response action execution queued",
        module="response_actions",
        details=(
            f"action_id={action.id}; incident_id={action.incident_id}; "
            f"action_type={action.action_type}"
        ),
        commit=False,
    )
    try:
        db.commit()
        db.refresh(action)
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Response action execution could not be queued",
        )

    await manager.broadcast(_action_event(action))
    return action


def _action_event(action: ResponseAction) -> dict:
    return {
        "type": "response_action",
        "id": action.id,
        "incident_id": action.incident_id,
        "action_type": action.action_type,
        "status": action.status,
    }


def _safe_error(result: ProviderResult) -> str:
    if result.error:
        return result.error[:1000]
    if result.error_code:
        return result.error_code.value
    if result.message:
        return result.message[:1000]
    return "Response provider execution failed"


def _serialize_result(result: ProviderResult) -> str:
    return json.dumps(result.model_dump(mode="json"), sort_keys=True)


def _failure_result(
    action: ResponseAction,
    started_at: datetime,
    error_code: ProviderErrorCode,
    error: str,
) -> ProviderResult:
    completed_at = datetime.utcnow()
    return ProviderResult(
        success=False,
        provider_name="mock",
        provider_type="mock",
        provider_status="FAILED",
        message="Mock response execution failed",
        error_code=error_code,
        error=error,
        started_at=started_at,
        completed_at=completed_at,
        dry_run=RESPONSE_EXECUTION_DRY_RUN_DEFAULT,
        retryable=False,
        outcome_known=True,
    )


def _provider_name_for_action(action: ResponseAction) -> str:
    if (
        action.action_type == "REQUEST_ISOLATION"
        and MDE_PROVIDER_ENABLED
        and "mde" in RESPONSE_ENABLED_PROVIDERS
    ):
        return "mde"
    return "mock"


def _claim_action(
    db: Session,
    action_id: int,
    started_at: datetime,
) -> bool:
    claim = (
        update(ResponseAction)
        .where(
            ResponseAction.id == action_id,
            ResponseAction.status == EXECUTABLE_STATUS,
        )
        .values(status=RUNNING_STATUS, started_at=started_at)
    )
    result = db.execute(claim)
    return result.rowcount == 1


async def execute_response_action(
    action_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(response_executor_required),
    registry: ResponseProviderRegistry | None = None,
) -> ResponseAction:
    action = db.query(ResponseAction).filter(
        ResponseAction.id == action_id
    ).first()
    if action is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Response action not found",
        )

    incident = db.query(Incident).filter(
        Incident.id == action.incident_id
    ).first()
    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found",
        )
    if incident.status == "Resolved":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Response actions are not allowed for resolved incidents",
        )
    ensure_executable(action.status)

    started_at = datetime.utcnow()
    if not _claim_action(db, action_id, started_at):
        db.rollback()
        current = db.query(ResponseAction).filter(
            ResponseAction.id == action_id
        ).first()
        detail = (
            "Response action is already running or has completed"
            if current is not None
            else "Response action not found"
        )
        raise HTTPException(
            status_code=(
                status.HTTP_409_CONFLICT
                if current is not None
                else status.HTTP_404_NOT_FOUND
            ),
            detail=detail,
        )

    action.status = RUNNING_STATUS
    action.started_at = started_at
    create_audit_log(
        db=db,
        user_email=current_user.email,
        action="Response action execution started",
        module="response_actions",
        details=(
            f"action_id={action.id}; incident_id={action.incident_id}; "
            f"action_type={action.action_type}; provider=mock"
        ),
        commit=False,
    )
    try:
        db.commit()
        db.refresh(action)
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Response action execution could not be started",
        )

    await manager.broadcast(_action_event(action))

    provider_name = _provider_name_for_action(action)
    if provider_name not in RESPONSE_ENABLED_PROVIDERS:
        provider_result = _failure_result(
            action,
            started_at,
            ProviderErrorCode.PROVIDER_UNAVAILABLE,
            f"{provider_name} response provider is not enabled",
        )
    else:
        if registry is None:
            from app.services.mock_response_provider import (
                create_default_response_provider_registry,
            )

            registry = create_default_response_provider_registry()

        try:
            provider = registry.validate_action(provider_name, action.action_type)
            request = ResponseExecutionRequest(
                response_action_id=action.id,
                incident_id=action.incident_id,
                action_type=action.action_type,
                target_asset_id=action.target_asset_id,
                target_value=action.target_value,
                provider_name=action.provider_name,
                provider_tenant_or_environment=(
                    action.provider_tenant_or_environment
                ),
                external_machine_id=action.external_machine_id,
                identity_mapping_id=action.identity_mapping_id,
                identity_version=action.identity_version,
                requested_by=action.requested_by,
                approved_by=action.approved_by,
                approved_at=action.approved_at,
                dry_run=RESPONSE_EXECUTION_DRY_RUN_DEFAULT,
                execution_attempt_id=f"response-action-{action.id}-{uuid4().hex}",
                request_correlation_id=f"response-action-{action.id}",
                timeout_seconds=RESPONSE_PROVIDER_TIMEOUT_SECONDS,
            )
        except Exception:
            provider_result = _failure_result(
                action,
                started_at,
                ProviderErrorCode.PROVIDER_UNAVAILABLE,
                "Response provider execution failed",
            )
        else:
            provider_started_at = datetime.utcnow()
            try:
                provider_result = provider.execute(request)
            except ProviderExecutionTimeout:
                provider_result = create_unknown_provider_result(
                    request,
                    provider.provider_name,
                    provider.provider_type,
                    provider_started_at,
                    ProviderErrorCode.TIMEOUT,
                    "Provider execution timed out; the action outcome is unknown",
                )
            except Exception:
                provider_result = create_unknown_provider_result(
                    request,
                    provider.provider_name,
                    provider.provider_type,
                    provider_started_at,
                    ProviderErrorCode.UNKNOWN_OUTCOME,
                    "Provider execution failed; the action outcome is unknown",
                )

    if provider_result.outcome_known:
        action.status = (
            SUCCEEDED_STATUS if provider_result.success else FAILED_STATUS
        )
        action.completed_at = (
            provider_result.completed_at or datetime.utcnow()
        )
        audit_action = (
            "Response action execution succeeded"
            if provider_result.success
            else "Response action execution failed"
        )
    else:
        action.status = RUNNING_STATUS
        action.completed_at = None
        audit_action = "Response action execution outcome uncertain"
    action.result = _serialize_result(provider_result)
    action.error_message = (
        None if provider_result.success else _safe_error(provider_result)
    )
    create_audit_log(
        db=db,
        user_email=current_user.email,
        action=audit_action,
        module="response_actions",
        details=(
            f"action_id={action.id}; incident_id={action.incident_id}; "
            f"action_type={action.action_type}; "
            f"provider={provider_result.provider_name}; "
            f"status={action.status}"
        ),
        commit=False,
    )
    try:
        db.commit()
        db.refresh(action)
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Response action execution result could not be saved",
        )

    await manager.broadcast(_action_event(action))
    return action
