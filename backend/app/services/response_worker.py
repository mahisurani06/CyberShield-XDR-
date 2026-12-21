import asyncio
import logging
import signal
import socket
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import (
    MDE_PROVIDER_ENABLED,
    RESPONSE_ENABLED_PROVIDERS,
    RESPONSE_EXECUTION_DRY_RUN_DEFAULT,
    RESPONSE_MAX_ATTEMPTS,
    RESPONSE_PROVIDER_TIMEOUT_SECONDS,
    RESPONSE_RECOVERY_ENABLED,
    RESPONSE_WORKER_ENABLED,
    RESPONSE_WORKER_BATCH_SIZE,
    RESPONSE_WORKER_HEARTBEAT_INTERVAL_SECONDS,
    RESPONSE_WORKER_LEASE_SECONDS,
    RESPONSE_WORKER_POLL_INTERVAL_SECONDS,
)
from app.database.database import SessionLocal
from app.models.asset import Asset
from app.models.incident import Incident
from app.models.response_action import ResponseAction
from app.models.response_action_execution import ResponseActionExecution
from app.schemas.response_execution import (
    ProviderErrorCode,
    ProviderResult,
    ResponseExecutionRequest,
)
from app.services.mock_response_provider import (
    create_default_response_provider_registry,
)
from app.services.provider_identity import (
    ProviderIdentityValidationError,
    validate_provider_identity,
)
from app.services.provider_results import create_unknown_provider_result
from app.services.response_providers import ProviderExecutionTimeout
from app.services.response_action_state import (
    EXECUTABLE_STATUS,
    EXECUTION_CLAIMED_STATUS,
    EXECUTION_FAILED_STATUS,
    EXECUTION_SUCCEEDED_STATUS,
    EXECUTION_UNCERTAIN_STATUS,
    FAILED_STATUS,
    RUNNING_STATUS,
    SUCCEEDED_STATUS,
)
from app.services.response_execution import (
    _action_event,
    _safe_error,
    _serialize_result,
)
from app.services.websocket_manager import manager
from app.utils.audit import create_audit_log

logger = logging.getLogger(__name__)
SYSTEM_ACTOR = "response-worker"


@dataclass(frozen=True)
class _HeartbeatAttempt:
    id: int
    execution_attempt_id: str


@dataclass(frozen=True)
class _RecoveryCandidate:
    id: int
    response_action_id: int
    execution_attempt_id: str
    worker_id: str


class ResponseWorker:
    def __init__(
        self,
        session_factory: sessionmaker = SessionLocal,
        registry=None,
        worker_id: str | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.registry = registry or create_default_response_provider_registry()
        self.worker_id = worker_id or (
            f"{socket.gethostname()}-{uuid4().hex}"
        )
        self._stop_requested = False

    def stop(self) -> None:
        self._stop_requested = True

    def claim_next(self, db: Session) -> ResponseActionExecution | None:
        action = db.query(ResponseAction).join(
            Incident,
            Incident.id == ResponseAction.incident_id,
        ).filter(
            ResponseAction.status == EXECUTABLE_STATUS,
            Incident.status != "Resolved",
        ).order_by(ResponseAction.id).first()
        if action is None:
            return None

        now = datetime.utcnow()
        provider_name = self._provider_name_for_action(action)
        try:
            provider_type = self.registry.validate_action(
                provider_name,
                action.action_type,
            ).provider_type
        except ValueError:
            provider_type = None
        # This conditional parent update locks the action before the new
        # execution attempt is inserted below.
        claimed = db.execute(
            update(ResponseAction)
            .where(
                ResponseAction.id == action.id,
                ResponseAction.status == EXECUTABLE_STATUS,
            )
            .values(status=RUNNING_STATUS, started_at=now)
        )
        if claimed.rowcount != 1:
            db.rollback()
            return None

        attempt_number = (
            db.query(ResponseActionExecution)
            .filter(ResponseActionExecution.response_action_id == action.id)
            .count()
            + 1
        )
        attempt = ResponseActionExecution(
            response_action_id=action.id,
            attempt_number=attempt_number,
            execution_attempt_id=(
                f"response-action-{action.id}-attempt-{uuid4().hex}"
            ),
            worker_id=self.worker_id,
            status=EXECUTION_CLAIMED_STATUS,
            provider_name=provider_name,
            provider_type=provider_type,
            claimed_at=now,
            lease_expires_at=now + timedelta(
                seconds=RESPONSE_WORKER_LEASE_SECONDS
            ),
            last_heartbeat_at=now,
        )
        db.add(attempt)
        action.status = RUNNING_STATUS
        action.started_at = now
        create_audit_log(
            db=db,
            user_email=SYSTEM_ACTOR,
            action="Response action execution claimed",
            module="response_actions",
            details=(
                f"action_id={action.id}; attempt_id="
                f"{attempt.execution_attempt_id}; worker_id={self.worker_id}"
            ),
            commit=False,
        )
        db.commit()
        db.refresh(attempt)
        self._broadcast(action)
        return attempt

    def heartbeat(
        self,
        db: Session,
        attempt: ResponseActionExecution | _HeartbeatAttempt,
    ) -> bool:
        now = datetime.utcnow()
        result = db.execute(
            update(ResponseActionExecution)
            .where(
                ResponseActionExecution.id == attempt.id,
                ResponseActionExecution.execution_attempt_id
                == attempt.execution_attempt_id,
                ResponseActionExecution.worker_id == self.worker_id,
                ResponseActionExecution.status == RUNNING_STATUS,
                ResponseActionExecution.lease_expires_at >= now,
            )
            .values(
                last_heartbeat_at=now,
                lease_expires_at=now + timedelta(
                    seconds=RESPONSE_WORKER_LEASE_SECONDS
                ),
            )
        )
        if result.rowcount != 1:
            db.rollback()
            return False
        db.commit()
        return True

    def _renew_before_execution(
        self,
        attempt: _HeartbeatAttempt,
    ) -> bool:
        heartbeat_db = None
        renewed = False
        try:
            heartbeat_db = self.session_factory()
            renewed = self.heartbeat(heartbeat_db, attempt)
        except Exception:
            logger.exception(
                "Response worker pre-invocation heartbeat failed for attempt %s",
                attempt.execution_attempt_id,
            )
            renewed = False
        finally:
            if heartbeat_db is not None:
                try:
                    heartbeat_db.close()
                except Exception:
                    logger.exception(
                        "Could not close pre-invocation heartbeat session "
                        "for attempt %s",
                        attempt.execution_attempt_id,
                    )
                    renewed = False
        return renewed

    def _start_attempt(
        self,
        db: Session,
        attempt: ResponseActionExecution,
        provider_type: str | None = None,
    ) -> bool:
        now = datetime.utcnow()
        lease_expires_at = now + timedelta(
            seconds=RESPONSE_WORKER_LEASE_SECONDS
        )
        statement = update(ResponseActionExecution).where(
            ResponseActionExecution.id == attempt.id,
            ResponseActionExecution.execution_attempt_id
            == attempt.execution_attempt_id,
            ResponseActionExecution.worker_id == self.worker_id,
            ResponseActionExecution.status == EXECUTION_CLAIMED_STATUS,
            ResponseActionExecution.lease_expires_at >= now,
        ).values(
            status=RUNNING_STATUS,
            started_at=now,
            last_heartbeat_at=now,
            lease_expires_at=lease_expires_at,
        )
        if provider_type is not None:
            statement = statement.values(provider_type=provider_type)
        try:
            result = db.execute(statement)
            if result.rowcount != 1:
                db.rollback()
                return False
            db.commit()
        except SQLAlchemyError:
            db.rollback()
            logger.exception(
                "Could not start response execution attempt %s",
                attempt.execution_attempt_id,
            )
            return False

        attempt.status = RUNNING_STATUS
        attempt.started_at = now
        attempt.last_heartbeat_at = now
        attempt.lease_expires_at = lease_expires_at
        if provider_type is not None:
            attempt.provider_type = provider_type
        return True

    def _heartbeat_while_executing(
        self,
        attempt: _HeartbeatAttempt,
        stop_event: threading.Event,
    ) -> None:
        while not stop_event.wait(
            RESPONSE_WORKER_HEARTBEAT_INTERVAL_SECONDS
        ):
            heartbeat_db = None
            try:
                heartbeat_db = self.session_factory()
                if not self.heartbeat(heartbeat_db, attempt):
                    stop_event.set()
                    return
            except Exception:
                logger.exception(
                    "Response worker heartbeat failed for attempt %s",
                    attempt.execution_attempt_id,
                )
                stop_event.set()
                return
            finally:
                if heartbeat_db is not None:
                    try:
                        heartbeat_db.close()
                    except Exception:
                        logger.exception(
                            "Failed to close response worker heartbeat "
                            "session for attempt %s",
                            attempt.execution_attempt_id,
                        )
                        stop_event.set()

    def _owns_lease(
        self,
        db: Session,
        attempt: ResponseActionExecution,
    ) -> bool:
        now = datetime.utcnow()
        result = db.execute(
            update(ResponseActionExecution)
            .where(
                ResponseActionExecution.id == attempt.id,
                ResponseActionExecution.execution_attempt_id
                == attempt.execution_attempt_id,
                ResponseActionExecution.worker_id == self.worker_id,
                ResponseActionExecution.status == RUNNING_STATUS,
                ResponseActionExecution.lease_expires_at >= now,
            )
            .values(last_heartbeat_at=now)
        )
        if result.rowcount != 1:
            db.rollback()
            return False
        return True

    def _lock_recovery_candidate(
        self,
        db: Session,
        candidate: _RecoveryCandidate,
    ) -> tuple[ResponseAction | None, ResponseActionExecution | None]:
        action = (
            db.query(ResponseAction)
            .filter(ResponseAction.id == candidate.response_action_id)
            .with_for_update()
            .populate_existing()
            .first()
        )
        if action is None:
            return None, None

        attempt = (
            db.query(ResponseActionExecution)
            .filter(
                ResponseActionExecution.id == candidate.id,
                ResponseActionExecution.response_action_id
                == candidate.response_action_id,
                ResponseActionExecution.execution_attempt_id
                == candidate.execution_attempt_id,
                ResponseActionExecution.worker_id == candidate.worker_id,
            )
            .with_for_update()
            .populate_existing()
            .first()
        )
        return action, attempt

    def _recover_expired_candidate(
        self,
        db: Session,
        candidate: _RecoveryCandidate,
    ) -> bool:
        with db.begin_nested() as candidate_transaction:
            action, attempt = self._lock_recovery_candidate(db, candidate)
            if (
                action is None
                or attempt is None
                or action.status != RUNNING_STATUS
                or attempt.status
                not in {EXECUTION_CLAIMED_STATUS, RUNNING_STATUS}
                or attempt.lease_expires_at >= datetime.utcnow()
                or attempt.completed_at is not None
                or attempt.outcome_known
                or attempt.retryable
            ):
                candidate_transaction.rollback()
                return False

            now = datetime.utcnow()
            requeue = (
                attempt.status == EXECUTION_CLAIMED_STATUS
                and attempt.provider_name is not None
                and attempt.attempt_number < RESPONSE_MAX_ATTEMPTS
            )
            next_status = (
                EXECUTION_FAILED_STATUS
                if requeue
                else EXECUTION_UNCERTAIN_STATUS
            )
            transition = (
                update(ResponseActionExecution)
                .where(
                    ResponseActionExecution.id == candidate.id,
                    ResponseActionExecution.response_action_id
                    == candidate.response_action_id,
                    ResponseActionExecution.execution_attempt_id
                    == candidate.execution_attempt_id,
                    ResponseActionExecution.worker_id == candidate.worker_id,
                    ResponseActionExecution.status == attempt.status,
                    ResponseActionExecution.lease_expires_at < now,
                    ResponseActionExecution.outcome_known.is_(False),
                    ResponseActionExecution.retryable.is_(False),
                    ResponseActionExecution.completed_at.is_(None),
                    ResponseActionExecution.provider_name
                    == attempt.provider_name,
                    ResponseActionExecution.attempt_number
                    == attempt.attempt_number,
                )
                .values(
                    status=next_status,
                    outcome_known=requeue,
                    retryable=requeue,
                )
                .execution_options(synchronize_session=False)
            )
            if db.execute(transition).rowcount != 1:
                candidate_transaction.rollback()
                return False

            attempt.status = next_status
            attempt.outcome_known = requeue
            attempt.retryable = requeue
            if requeue:
                action.status = EXECUTABLE_STATUS
                action.error_message = "Pre-invocation worker lease expired"
                action.completed_at = None
                create_audit_log(
                    db=db,
                    user_email=SYSTEM_ACTOR,
                    action="Response action execution recovery attempted",
                    module="response_actions",
                    details=(
                        f"action_id={action.id}; attempt_id="
                        f"{attempt.execution_attempt_id}; recovery=requeued"
                    ),
                    commit=False,
                )
            else:
                create_audit_log(
                    db=db,
                    user_email=SYSTEM_ACTOR,
                    action="Response action execution recovery deferred",
                    module="response_actions",
                    details=(
                        f"action_id={action.id}; attempt_id="
                        f"{attempt.execution_attempt_id}; recovery=uncertain"
                    ),
                    commit=False,
                )

        # Recovery commits each accepted transition. This method therefore
        # requires the clean, worker-owned session used by run_once().
        db.commit()
        return requeue

    def _broadcast(self, action: ResponseAction) -> None:
        try:
            asyncio.run(manager.broadcast(_action_event(action)))
        except RuntimeError:
            logger.debug("WebSocket broadcast skipped by worker event loop")

    def _failure_result(
        self,
        started_at: datetime,
        error_code: ProviderErrorCode,
        error: str,
        outcome_known: bool,
    ) -> ProviderResult:
        return ProviderResult(
            success=False,
            provider_name="mock",
            provider_type="mock",
            provider_status="FAILED",
            message="Response provider execution failed",
            error_code=error_code,
            error=error,
            started_at=started_at,
            completed_at=datetime.utcnow() if outcome_known else None,
            dry_run=RESPONSE_EXECUTION_DRY_RUN_DEFAULT,
            retryable=False,
            outcome_known=outcome_known,
        )

    def _identity_failure_result(
        self,
        started_at: datetime,
        error: str,
    ) -> ProviderResult:
        return ProviderResult(
            success=False,
            provider_name="mde",
            provider_type="identity-validation",
            provider_status="IDENTITY_REJECTED",
            message="Trusted provider identity validation failed",
            error_code=ProviderErrorCode.INVALID_TARGET,
            error=error,
            started_at=started_at,
            completed_at=datetime.utcnow(),
            dry_run=RESPONSE_EXECUTION_DRY_RUN_DEFAULT,
            retryable=False,
            outcome_known=True,
        )

    def _provider_name_for_action(self, action: ResponseAction) -> str:
        if (
            action.action_type == "REQUEST_ISOLATION"
            and MDE_PROVIDER_ENABLED
            and "mde" in RESPONSE_ENABLED_PROVIDERS
        ):
            return "mde"
        return "mock"

    def execute_attempt(
        self,
        db: Session,
        attempt: ResponseActionExecution,
    ) -> ResponseAction:
        action = db.query(ResponseAction).filter(
            ResponseAction.id == attempt.response_action_id
        ).first()
        if action is None:
            raise ValueError("Response action not found for execution attempt")

        started_at = datetime.utcnow()
        provider_invoked = False
        attempt_started = False
        try:
            incident = db.query(Incident).filter(
                Incident.id == action.incident_id
            ).first()
            provider_result = None
            if incident is None or incident.status == "Resolved":
                provider_result = self._failure_result(
                    started_at,
                    ProviderErrorCode.INVALID_TARGET,
                    "Incident is not available for response execution",
                    True,
                )
            elif action.action_type == "REQUEST_ISOLATION":
                try:
                    validate_provider_identity(
                        db,
                        action,
                        incident_asset_id=incident.asset_id,
                    )
                except ProviderIdentityValidationError as error:
                    provider_result = self._identity_failure_result(
                        started_at,
                        str(error),
                    )

            provider_name = attempt.provider_name
            if provider_name is None:
                provider_result = self._failure_result(
                    started_at,
                    ProviderErrorCode.UNKNOWN_OUTCOME,
                    "Provider identity was not durably established",
                    False,
                )
            if (
                provider_result is None
                and provider_name not in RESPONSE_ENABLED_PROVIDERS
            ):
                provider_result = self._failure_result(
                    started_at,
                    ProviderErrorCode.PROVIDER_UNAVAILABLE,
                    f"{provider_name} response provider is not enabled",
                    True,
                )
            elif provider_result is None:
                provider = self.registry.validate_action(
                    provider_name,
                    action.action_type,
                )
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
                    execution_attempt_id=attempt.execution_attempt_id,
                    request_correlation_id=f"response-action-{action.id}",
                    timeout_seconds=RESPONSE_PROVIDER_TIMEOUT_SECONDS,
                )
                invoked_provider_name = provider.provider_name
                invoked_provider_type = provider.provider_type
                heartbeat_attempt = _HeartbeatAttempt(
                    id=attempt.id,
                    execution_attempt_id=attempt.execution_attempt_id,
                )
                if not self._start_attempt(
                    db,
                    attempt,
                    provider_type=invoked_provider_type,
                ):
                    return action
                attempt_started = True
                heartbeat_stop = threading.Event()
                heartbeat_thread = threading.Thread(
                    target=self._heartbeat_while_executing,
                    args=(heartbeat_attempt, heartbeat_stop),
                    daemon=True,
                )
                if not self._renew_before_execution(heartbeat_attempt):
                    return action
                provider_started_at = datetime.utcnow()
                heartbeat_thread.start()
                provider_invoked = True
                try:
                    provider_result = provider.execute(request)
                except ProviderExecutionTimeout:
                    provider_result = create_unknown_provider_result(
                        request,
                        invoked_provider_name,
                        invoked_provider_type,
                        provider_started_at,
                        ProviderErrorCode.TIMEOUT,
                        "Provider execution timed out; the action outcome is unknown",
                    )
                except Exception:
                    provider_result = create_unknown_provider_result(
                        request,
                        invoked_provider_name,
                        invoked_provider_type,
                        provider_started_at,
                        ProviderErrorCode.UNKNOWN_OUTCOME,
                        "Provider execution failed; the action outcome is unknown",
                    )
                finally:
                    heartbeat_stop.set()
                    heartbeat_thread.join()
        except ProviderIdentityValidationError as error:
            if provider_invoked:
                provider_result = create_unknown_provider_result(
                    request,
                    invoked_provider_name,
                    invoked_provider_type,
                    provider_started_at,
                    ProviderErrorCode.UNKNOWN_OUTCOME,
                    (
                        "Provider execution outcome is unknown: "
                        f"{str(error)[:1000]}"
                    ),
                )
            else:
                provider_result = self._identity_failure_result(
                    started_at,
                    str(error),
                )
        except ValueError as error:
            if provider_invoked:
                provider_result = create_unknown_provider_result(
                    request,
                    invoked_provider_name,
                    invoked_provider_type,
                    provider_started_at,
                    ProviderErrorCode.UNKNOWN_OUTCOME,
                    (
                        "Provider execution outcome is unknown: "
                        f"{str(error)[:1000]}"
                    ),
                )
            else:
                provider_result = self._failure_result(
                    started_at,
                    ProviderErrorCode.PROVIDER_UNAVAILABLE,
                    str(error)[:1000],
                    True,
                )
        except Exception as error:
            if provider_invoked:
                provider_result = create_unknown_provider_result(
                    request,
                    invoked_provider_name,
                    invoked_provider_type,
                    provider_started_at,
                    ProviderErrorCode.UNKNOWN_OUTCOME,
                    (
                        "Provider execution outcome is unknown: "
                        f"{str(error)[:1000]}"
                    ),
                )
            else:
                provider_result = self._failure_result(
                    started_at,
                    ProviderErrorCode.UNKNOWN_OUTCOME,
                    str(error)[:1000],
                    False,
                )

        if not attempt_started:
            if not self._start_attempt(db, attempt):
                return action

        persisted_action = (
            db.query(ResponseAction)
            .filter(ResponseAction.id == attempt.response_action_id)
            .with_for_update()
            .populate_existing()
            .first()
        )
        if persisted_action is None:
            return action
        action = persisted_action
        if not self._owns_lease(db, attempt):
            return action

        attempt.provider_name = provider_result.provider_name
        attempt.provider_type = provider_result.provider_type
        attempt.provider_correlation_id = provider_result.provider_correlation_id
        attempt.outcome_known = provider_result.outcome_known
        attempt.retryable = provider_result.retryable
        attempt.result = _serialize_result(provider_result)
        attempt.error_code = (
            provider_result.error_code.value
            if provider_result.error_code
            else None
        )
        attempt.error_message = (
            None if provider_result.success else _safe_error(provider_result)
        )
        attempt.completed_at = provider_result.completed_at

        if not provider_result.outcome_known:
            attempt.status = EXECUTION_UNCERTAIN_STATUS
            create_audit_log(
                db=db,
                user_email=SYSTEM_ACTOR,
                action="Response action execution outcome uncertain",
                module="response_actions",
                details=(
                    f"action_id={action.id}; attempt_id="
                    f"{attempt.execution_attempt_id}; status={attempt.status}; "
                    f"provider_invoked={str(provider_invoked).lower()}; "
                    f"error_category={attempt.error_code or 'NONE'}"
                ),
                commit=False,
            )
            db.commit()
            return action

        action.status = (
            SUCCEEDED_STATUS if provider_result.success else FAILED_STATUS
        )
        action.completed_at = provider_result.completed_at or datetime.utcnow()
        action.result = attempt.result
        action.error_message = attempt.error_message
        attempt.status = (
            EXECUTION_SUCCEEDED_STATUS
            if provider_result.success
            else EXECUTION_FAILED_STATUS
        )
        create_audit_log(
            db=db,
            user_email=SYSTEM_ACTOR,
            action=(
                "Response action execution succeeded"
                if provider_result.success
                else "Response action execution failed"
            ),
            module="response_actions",
            details=(
                f"action_id={action.id}; attempt_id="
                f"{attempt.execution_attempt_id}; status={action.status}; "
                f"provider_invoked={str(provider_invoked).lower()}; "
                f"error_category={attempt.error_code or 'NONE'}"
            ),
            commit=False,
        )
        db.commit()
        self._broadcast(action)
        return action

    def recover_expired_attempts(self, db: Session) -> int:
        """Recover attempts using savepoints for candidates that lose races.

        Call with a clean worker-owned session: successful transitions commit
        the session, while skipped candidates roll back only their savepoint.
        """
        if not RESPONSE_RECOVERY_ENABLED:
            return 0
        if db.new or db.dirty or db.deleted:
            raise RuntimeError(
                "Response attempt recovery requires a clean worker session"
            )
        candidates = [
            _RecoveryCandidate(
                id=attempt.id,
                response_action_id=attempt.response_action_id,
                execution_attempt_id=attempt.execution_attempt_id,
                worker_id=attempt.worker_id,
            )
            for attempt in db.query(ResponseActionExecution).filter(
                ResponseActionExecution.status.in_(
                    {EXECUTION_CLAIMED_STATUS, RUNNING_STATUS}
                ),
                ResponseActionExecution.lease_expires_at < datetime.utcnow(),
            ).all()
        ]
        recovered = 0
        for candidate in candidates:
            if self._recover_expired_candidate(db, candidate):
                recovered += 1
        return recovered

    def run_once(self) -> int:
        processed = 0
        db = self.session_factory()
        try:
            self.recover_expired_attempts(db)
            for _ in range(RESPONSE_WORKER_BATCH_SIZE):
                attempt = self.claim_next(db)
                if attempt is None:
                    break
                self.execute_attempt(db, attempt)
                processed += 1
        finally:
            db.close()
        return processed

    def run_forever(self) -> None:
        while not self._stop_requested:
            self.run_once()
            if not self._stop_requested:
                import time

                time.sleep(RESPONSE_WORKER_POLL_INTERVAL_SECONDS)


def main() -> None:
    if not RESPONSE_WORKER_ENABLED:
        raise SystemExit(
            "RESPONSE_WORKER_ENABLED must be true to start the response worker"
        )
    worker = ResponseWorker()

    def request_stop(_signum, _frame) -> None:
        worker.stop()

    signal.signal(signal.SIGINT, request_stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, request_stop)
    worker.run_forever()


if __name__ == "__main__":
    main()
