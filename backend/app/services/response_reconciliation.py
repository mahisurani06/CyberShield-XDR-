import json
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models.response_action import ResponseAction
from app.models.response_action_execution import ResponseActionExecution
from app.models.response_action_reconciliation import (
    ResponseActionReconciliation,
)
from app.models.user import User
from app.schemas.response_reconciliation import (
    ResponseActionReconciliationCreate,
)
from app.utils.audit import create_audit_log


class ReconciliationConflictError(ValueError):
    """Raised when the persisted action state is not safe to reconcile."""


def _lock_action(db: Session, action_id: int) -> ResponseAction | None:
    statement = (
        select(ResponseAction)
        .where(ResponseAction.id == action_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return db.execute(statement).scalar_one_or_none()


def _lock_execution_attempts(
    db: Session,
    action_id: int,
) -> list[ResponseActionExecution]:
    statement = (
        select(ResponseActionExecution)
        .where(ResponseActionExecution.response_action_id == action_id)
        .order_by(ResponseActionExecution.id.asc())
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return list(db.execute(statement).scalars())


def _direct_action_outcome_is_uncertain(action: ResponseAction) -> bool:
    if action.completed_at is not None or not isinstance(action.result, str):
        return False
    try:
        result = json.loads(action.result)
    except (json.JSONDecodeError, TypeError):
        return False
    return (
        isinstance(result, dict)
        and result.get("outcome_known") is False
        and result.get("retryable") is False
        and result.get("completed_at") is None
    )


def _lock_and_validate_reconciliation_history(
    db: Session,
    action_id: int,
) -> tuple[
    list[ResponseActionReconciliation],
    ResponseActionReconciliation | None,
]:
    statement = (
        select(ResponseActionReconciliation)
        .where(ResponseActionReconciliation.response_action_id == action_id)
        .order_by(ResponseActionReconciliation.id.asc())
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    records = list(db.execute(statement).scalars())
    if not records:
        return records, None

    records_by_id = {record.id: record for record in records}
    predecessor_ids = {
        record.supersedes_reconciliation_id
        for record in records
        if record.supersedes_reconciliation_id is not None
    }
    external_predecessor_ids = predecessor_ids - records_by_id.keys()
    external_predecessors = {}
    if external_predecessor_ids:
        external_statement = select(
            ResponseActionReconciliation.id,
            ResponseActionReconciliation.response_action_id,
        ).where(
            ResponseActionReconciliation.id.in_(external_predecessor_ids)
        )
        external_predecessors = {
            row.id: row.response_action_id
            for row in db.execute(external_statement)
        }

    roots = []
    children_by_predecessor: dict[int, list[ResponseActionReconciliation]] = {}
    for record in records:
        predecessor_id = record.supersedes_reconciliation_id
        if predecessor_id is None:
            roots.append(record)
            continue
        if predecessor_id == record.id:
            raise ReconciliationConflictError(
                f"Reconciliation history contains self-reference at record {record.id}"
            )
        predecessor = records_by_id.get(predecessor_id)
        if predecessor is None:
            predecessor_action_id = external_predecessors.get(predecessor_id)
            if predecessor_action_id is None:
                raise ReconciliationConflictError(
                    f"Reconciliation record {record.id} has missing predecessor "
                    f"{predecessor_id}"
                )
            raise ReconciliationConflictError(
                f"Reconciliation record {record.id} references predecessor "
                f"{predecessor_id} from another action"
            )
        if predecessor.response_action_id != action_id:
            raise ReconciliationConflictError(
                f"Reconciliation record {record.id} references a predecessor "
                "from another action"
            )
        children_by_predecessor.setdefault(predecessor_id, []).append(record)

    for record in records:
        predecessor_id = record.supersedes_reconciliation_id
        if predecessor_id is not None and predecessor_id > record.id:
            raise ReconciliationConflictError(
                f"Reconciliation record {record.id} points forward to {predecessor_id}"
            )

    if len(roots) != 1:
        raise ReconciliationConflictError(
            f"Reconciliation history for action {action_id} must have exactly "
            f"one root; found {len(roots)}"
        )
    branching_predecessors = [
        predecessor_id
        for predecessor_id, children in children_by_predecessor.items()
        if len(children) > 1
    ]
    if branching_predecessors:
        raise ReconciliationConflictError(
            "Reconciliation history contains multiple successors for "
            f"record {branching_predecessors[0]}"
        )

    visited: set[int] = set()
    current = roots[0]
    while True:
        if current.id in visited:
            raise ReconciliationConflictError(
                f"Reconciliation history for action {action_id} contains a cycle"
            )
        visited.add(current.id)
        children = children_by_predecessor.get(current.id, [])
        if not children:
            tip = current
            break
        current = children[0]

    if len(visited) != len(records):
        disconnected_id = next(
            record.id for record in records if record.id not in visited
        )
        raise ReconciliationConflictError(
            f"Reconciliation history for action {action_id} is disconnected "
            f"at record {disconnected_id}"
        )

    return records, tip


def _same_submission(
    record: ResponseActionReconciliation,
    action_id: int,
    attempt: ResponseActionExecution | None,
    administrator_id: int,
    reconciliation: ResponseActionReconciliationCreate,
) -> bool:
    return (
        record.response_action_id == action_id
        and record.administrator_id == administrator_id
        and record.response_action_execution_id
        == (attempt.id if attempt is not None else None)
        and record.execution_attempt_id
        == (
            attempt.execution_attempt_id
            if attempt is not None
            else None
        )
        and record.decision == reconciliation.decision.value
        and record.reason == reconciliation.reason
        and record.evidence_type == reconciliation.evidence_type
        and record.evidence_reference == reconciliation.evidence_reference
        and record.evidence_details == reconciliation.evidence_details
        and record.supersedes_reconciliation_id
        == reconciliation.expected_previous_reconciliation_id
    )


def create_reconciliation_record(
    db: Session,
    response_action: ResponseAction,
    administrator: User,
    reconciliation: ResponseActionReconciliationCreate,
    execution_attempt: ResponseActionExecution | None = None,
    execution_attempt_id: str | None = None,
) -> ResponseActionReconciliation:
    """Create history and audit rows in the caller's transaction.

    Callers must roll back the transaction if this function raises.
    """
    if administrator.id is None:
        raise ReconciliationConflictError(
            "Administrator must already be persisted"
        )
    persisted_administrator = db.execute(
        select(User)
        .where(User.id == administrator.id)
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if (
        persisted_administrator is None
        or persisted_administrator.role != "admin"
    ):
        raise ReconciliationConflictError(
            "Only administrators may record reconciliations"
        )

    action_id = response_action.id
    if action_id is None:
        raise ReconciliationConflictError(
            "Response action must already be persisted"
        )

    if execution_attempt is not None and execution_attempt.id is None:
        raise ReconciliationConflictError(
            "Execution attempt must already be persisted"
        )
    if (
        execution_attempt is not None
        and execution_attempt_id is not None
        and execution_attempt.execution_attempt_id != execution_attempt_id
    ):
        raise ReconciliationConflictError(
            "Execution attempt identifier does not match"
        )

    action = _lock_action(db, action_id)
    if action is None:
        raise ReconciliationConflictError("Response action not found")

    # Attempt creation updates the parent action before inserting, so this
    # lock serializes the attempt read against new worker claims.
    attempts = _lock_execution_attempts(db, action_id)
    if execution_attempt is not None:
        persisted_attempt = next(
            (
                attempt
                for attempt in attempts
                if attempt.id == execution_attempt.id
            ),
            None,
        )
    elif execution_attempt_id is not None:
        persisted_attempt = next(
            (
                attempt
                for attempt in attempts
                if attempt.execution_attempt_id == execution_attempt_id
            ),
            None,
        )
    else:
        persisted_attempt = None

    if (
        (execution_attempt is not None or execution_attempt_id is not None)
        and persisted_attempt is None
    ):
        raise ReconciliationConflictError(
            "Execution attempt does not belong to the response action"
        )
    if (
        execution_attempt is not None
        and execution_attempt_id is not None
        and persisted_attempt.execution_attempt_id != execution_attempt_id
    ):
        raise ReconciliationConflictError(
            "Execution attempt identifier does not match"
        )

    history, history_tip = _lock_and_validate_reconciliation_history(
        db,
        action.id,
    )
    history_submission_keys = [
        record.submission_key for record in history
    ]
    if len(history_submission_keys) != len(set(history_submission_keys)):
        raise ReconciliationConflictError(
            f"Reconciliation history for action {action.id} contains duplicate "
            "submission keys"
        )

    existing_statement = select(ResponseActionReconciliation).where(
        ResponseActionReconciliation.submission_key
        == str(reconciliation.submission_key)
    )
    existing_records = list(db.execute(existing_statement).scalars())
    if len(existing_records) > 1:
        raise ReconciliationConflictError(
            "Submission key appears more than once in reconciliation history"
        )
    existing_record = existing_records[0] if existing_records else None
    if existing_record is not None:
        if not _same_submission(
            existing_record,
            action.id,
            persisted_attempt,
            persisted_administrator.id,
            reconciliation,
        ):
            raise ReconciliationConflictError(
                "Submission key was already used for a different request"
            )
        return existing_record

    if action.status != "RUNNING" or action.completed_at is not None:
        raise ReconciliationConflictError(
            "Only unresolved running response actions may be reconciled"
        )

    if history_tip is None:
        if reconciliation.expected_previous_reconciliation_id is not None:
            raise ReconciliationConflictError(
                "Expected prior reconciliation does not exist"
            )
    elif history_tip.decision != "UNRESOLVED":
        raise ReconciliationConflictError(
            "A confirmed reconciliation cannot be superseded"
        )
    elif (
        reconciliation.expected_previous_reconciliation_id
        != history_tip.id
    ):
        raise ReconciliationConflictError(
            "Reconciliation history changed; review the latest record"
        )

    other_attempts = [
        attempt
        for attempt in attempts
        if persisted_attempt is None or attempt.id != persisted_attempt.id
    ]
    if any(
        attempt.status in {"CLAIMED", "RUNNING", "UNCERTAIN"}
        for attempt in other_attempts
    ):
        raise ReconciliationConflictError(
            "Another unresolved execution attempt exists"
        )

    now = datetime.utcnow()
    prior_execution_status = None
    if persisted_attempt is not None:
        if persisted_attempt.status == "CLAIMED":
            raise ReconciliationConflictError(
                "Claimed attempts cannot be reconciled as provider outcomes"
            )
        if persisted_attempt.completed_at is not None:
            raise ReconciliationConflictError(
                "Completed execution attempts cannot be reconciled"
            )
        if persisted_attempt.outcome_known or persisted_attempt.retryable:
            raise ReconciliationConflictError(
                "Execution attempt is not marked as a non-retryable unknown outcome"
            )
        if persisted_attempt.status == "RUNNING":
            if persisted_attempt.lease_expires_at >= now:
                raise ReconciliationConflictError(
                    "Execution attempt still has an active worker lease"
                )
            prior_execution_status = persisted_attempt.status
            expired_lease_update = (
                update(ResponseActionExecution)
                .where(
                    ResponseActionExecution.id == persisted_attempt.id,
                    ResponseActionExecution.response_action_id == action.id,
                    ResponseActionExecution.execution_attempt_id
                    == persisted_attempt.execution_attempt_id,
                    ResponseActionExecution.worker_id
                    == persisted_attempt.worker_id,
                    ResponseActionExecution.status == "RUNNING",
                    ResponseActionExecution.lease_expires_at < now,
                    ResponseActionExecution.outcome_known.is_(False),
                    ResponseActionExecution.retryable.is_(False),
                    ResponseActionExecution.completed_at.is_(None),
                )
                .values(status="UNCERTAIN")
                .execution_options(synchronize_session="fetch")
            )
            result = db.execute(expired_lease_update)
            if result.rowcount != 1:
                raise ReconciliationConflictError(
                    "Execution attempt changed before it could be reconciled"
                )
        elif persisted_attempt.status == "UNCERTAIN":
            prior_execution_status = persisted_attempt.status
        else:
            raise ReconciliationConflictError(
                "Execution attempt is not uncertain"
            )
    else:
        if other_attempts or not _direct_action_outcome_is_uncertain(action):
            raise ReconciliationConflictError(
                "Response action does not have a persisted unknown outcome"
            )

    attempt_id = (
        persisted_attempt.execution_attempt_id
        if persisted_attempt is not None
        else None
    )
    submission_key = str(reconciliation.submission_key)
    record = ResponseActionReconciliation(
        response_action_id=action.id,
        supersedes_reconciliation_id=(
            history_tip.id
            if history_tip is not None
            else None
        ),
        response_action_execution_id=(
            persisted_attempt.id if persisted_attempt is not None else None
        ),
        execution_attempt_id=attempt_id,
        attempt_number=(
            persisted_attempt.attempt_number
            if persisted_attempt is not None
            else None
        ),
        administrator_id=persisted_administrator.id,
        administrator_email=persisted_administrator.email,
        administrator_full_name=persisted_administrator.full_name,
        administrator_role=persisted_administrator.role,
        decision=reconciliation.decision.value,
        submission_key=submission_key,
        reason=reconciliation.reason,
        evidence_type=reconciliation.evidence_type,
        evidence_reference=reconciliation.evidence_reference,
        evidence_details=reconciliation.evidence_details,
        reconciled_at=now,
        prior_action_status=action.status,
        prior_execution_status=prior_execution_status,
        prior_outcome_known=(
            persisted_attempt.outcome_known
            if persisted_attempt is not None
            else None
        ),
        prior_retryable=(
            persisted_attempt.retryable
            if persisted_attempt is not None
            else None
        ),
    )
    db.add(record)
    create_audit_log(
        db=db,
        user_email=persisted_administrator.email,
        action="Response action reconciliation recorded",
        module="response_actions",
        details=(
            f"action_id={action.id}; "
            f"execution_attempt_id={attempt_id or 'NONE'}; "
            f"decision={reconciliation.decision.value}; "
            f"prior_action_status={action.status}; "
            f"prior_execution_status="
            f"{prior_execution_status or 'NONE'}"
        ),
        commit=False,
    )
    db.flush()
    if (
        history_tip is not None
        and record.id is not None
        and record.id <= history_tip.id
    ):
        raise ReconciliationConflictError(
            "New reconciliation record does not follow the current history tip"
        )
    return record
