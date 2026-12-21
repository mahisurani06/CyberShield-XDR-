import unittest
import importlib
import os
import threading
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from sqlalchemy.orm import configure_mappers

from app.core import config
from app.models.response_action import ResponseAction
from app.models.response_action_execution import ResponseActionExecution
from app.services.provider_identity import ProviderIdentityValidationError
from app.schemas.response_execution import ProviderResult
from app.services.response_providers import ProviderExecutionTimeout
from app.services.response_worker import ResponseWorker


class Query:
    def __init__(self, value, model=None, lock_order=None):
        self.value = value
        self.model = model
        self.lock_order = lock_order

    def join(self, *args):
        return self

    def filter(self, *args):
        return self

    def order_by(self, *args):
        return self

    def first(self):
        if isinstance(self.value, list):
            return self.value[0] if self.value else None
        return self.value

    def count(self):
        return len(self.value) if isinstance(self.value, list) else 0

    def all(self):
        return self.value

    def with_for_update(self):
        if self.lock_order is not None:
            self.lock_order.append(self.model)
        return self

    def populate_existing(self):
        return self


class Result:
    def __init__(self, rowcount=1):
        self.rowcount = rowcount


class Savepoint:
    def __init__(self, session):
        self.session = session
        self.active = True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        if self.active:
            if exc_type is None:
                self.commit()
            else:
                self.rollback()
        return False

    def commit(self):
        self.active = False
        self.session.savepoint_commits += 1

    def rollback(self):
        self.active = False
        self.session.savepoint_rollbacks += 1


class Session:
    def __init__(self, action, incident, rowcounts=None):
        self.action = action
        self.incident = incident
        self.attempts = []
        self.audit_logs = []
        self.new = set()
        self.dirty = set()
        self.deleted = set()
        self.pending_work = []
        self.commits = 0
        self.rollbacks = 0
        self.savepoint_commits = 0
        self.savepoint_rollbacks = 0
        self.rowcounts = list(rowcounts or [1, 1])
        self.close_count = 0
        self.executed_statements = []
        self.lock_order = []

    def query(self, model):
        if model is ResponseAction:
            return Query(self.action, model, self.lock_order)
        if model is ResponseActionExecution:
            return Query(self.attempts, model, self.lock_order)
        return Query(self.incident, model, self.lock_order)

    def execute(self, statement):
        self.executed_statements.append(statement)
        rowcount = self.rowcounts.pop(0) if self.rowcounts else 1
        if rowcount == 1 and self.action.status == "APPROVED":
            self.action.status = "RUNNING"
        return Result(rowcount)

    def add(self, item):
        if isinstance(item, ResponseActionExecution):
            self.attempts.append(item)
        else:
            self.audit_logs.append(item)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1
        self.pending_work.clear()

    def begin_nested(self):
        return Savepoint(self)

    def refresh(self, item):
        if isinstance(item, ResponseActionExecution):
            item.id = 1

    def close(self):
        self.close_count += 1


class Provider:
    provider_name = "mock"
    provider_type = "mock"

    def __init__(self):
        self.calls = 0
        self.last_attempt_id = None

    def supports(self, action_type):
        return True

    def execute(self, request):
        self.calls += 1
        self.last_attempt_id = request.execution_attempt_id
        now = datetime.utcnow()
        return ProviderResult(
            success=True,
            provider_name="mock",
            provider_type="mock",
            provider_correlation_id=request.execution_attempt_id,
            provider_status="SIMULATED",
            message="simulated",
            started_at=now,
            completed_at=now,
            dry_run=True,
            outcome_known=True,
        )


class Registry:
    def __init__(self, provider):
        self.provider = provider

    def validate_action(self, provider_name, action_type):
        return self.provider


def approved_action():
    return ResponseAction(
        id=1,
        incident_id=2,
        action_type="ESCALATE",
        status="APPROVED",
        requested_by="analyst@example.com",
        approved_by="admin@example.com",
        approved_at=datetime.utcnow(),
        target_asset_id=3,
        target_value="endpoint-3",
        idempotency_key="worker-test",
    )


class ResponseWorkerTests(unittest.TestCase):
    def setUp(self):
        self.broadcast = patch(
            "app.services.response_worker.manager.broadcast",
            new_callable=AsyncMock,
        ).start()
        self.addCleanup(patch.stopall)

    def test_claim_persists_attempt_and_running_state(self):
        action = approved_action()
        db = Session(action, SimpleNamespace(id=2, status="Open", asset_id=3))
        worker = ResponseWorker(
            session_factory=lambda: db,
            registry=Registry(Provider()),
            worker_id="worker-a",
        )

        attempt = worker.claim_next(db)

        self.assertIsNotNone(attempt)
        self.assertEqual("RUNNING", action.status)
        self.assertEqual("CLAIMED", attempt.status)
        self.assertEqual("worker-a", attempt.worker_id)
        self.assertEqual("mock", attempt.provider_name)
        self.assertEqual("mock", attempt.provider_type)
        self.assertTrue(attempt.execution_attempt_id)
        self.assertEqual(1, db.commits)
        self.broadcast.assert_awaited_once()

    def test_losing_claim_does_not_create_attempt(self):
        action = approved_action()
        db = Session(action, SimpleNamespace(id=2, status="Open"), [0])
        worker = ResponseWorker(
            session_factory=lambda: db,
            registry=Registry(Provider()),
            worker_id="worker-b",
        )

        attempt = worker.claim_next(db)

        self.assertIsNone(attempt)
        self.assertEqual("APPROVED", action.status)
        self.assertEqual([], db.attempts)
        self.broadcast.assert_not_awaited()

    def test_worker_executes_claimed_attempt_and_uses_durable_id(self):
        action = approved_action()
        db = Session(action, SimpleNamespace(id=2, status="Open", asset_id=3))
        provider = Provider()
        worker = ResponseWorker(
            session_factory=lambda: db,
            registry=Registry(provider),
            worker_id="worker-c",
        )
        attempt = worker.claim_next(db)

        worker.execute_attempt(db, attempt)

        self.assertEqual("SUCCEEDED", action.status)
        self.assertEqual(1, provider.calls)
        self.assertEqual(
            attempt.execution_attempt_id,
            provider.last_attempt_id,
        )

    def test_isolation_identity_failure_never_invokes_provider(self):
        action = approved_action()
        action.action_type = "REQUEST_ISOLATION"
        db = Session(action, SimpleNamespace(id=2, status="Open", asset_id=3))
        provider = Provider()
        worker = ResponseWorker(
            session_factory=lambda: db,
            registry=Registry(provider),
            worker_id="worker-identity-failure",
        )
        attempt = worker.claim_next(db)

        with patch(
            "app.services.response_worker.validate_provider_identity",
            side_effect=ProviderIdentityValidationError(
                "Provider identity is stale"
            ),
        ):
            worker.execute_attempt(db, attempt)

        self.assertEqual("FAILED", action.status)
        self.assertEqual(0, provider.calls)
        self.assertEqual("INVALID_TARGET", attempt.error_code)
        self.assertIn("provider_invoked=false", db.audit_logs[-1].details)

    def test_isolation_valid_identity_preserves_mock_execution(self):
        action = approved_action()
        action.action_type = "REQUEST_ISOLATION"
        action.provider_name = "mde"
        action.provider_tenant_or_environment = "tenant-a"
        action.external_machine_id = "machine-1"
        action.identity_mapping_id = 10
        action.identity_version = 1
        db = Session(action, SimpleNamespace(id=2, status="Open", asset_id=3))
        provider = Provider()
        worker = ResponseWorker(
            session_factory=lambda: db,
            registry=Registry(provider),
            worker_id="worker-identity-valid",
        )
        attempt = worker.claim_next(db)

        with patch(
            "app.services.response_worker.validate_provider_identity",
            return_value=object(),
        ):
            worker.execute_attempt(db, attempt)

        self.assertEqual("SUCCEEDED", action.status)
        self.assertEqual(1, provider.calls)

    def test_stale_worker_cannot_finalize_after_lease_is_lost(self):
        action = approved_action()
        db = Session(action, SimpleNamespace(id=2, status="Open"), [1, 1, 1, 0])
        provider = Provider()
        worker = ResponseWorker(
            session_factory=lambda: db,
            registry=Registry(provider),
            worker_id="worker-d",
        )
        attempt = worker.claim_next(db)

        worker.execute_attempt(db, attempt)

        self.assertEqual("RUNNING", action.status)
        self.assertEqual(1, provider.calls)

    def test_provider_timeout_persists_uncertain_attempt_and_audit(self):
        action = approved_action()
        db = Session(action, SimpleNamespace(id=2, status="Open", asset_id=3))

        class TimingOutProvider(Provider):
            def execute(self, request):
                self.calls += 1
                raise ProviderExecutionTimeout()

        provider = TimingOutProvider()
        worker = ResponseWorker(
            session_factory=lambda: db,
            registry=Registry(provider),
            worker_id="worker-provider-timeout",
        )
        attempt = worker.claim_next(db)

        worker.execute_attempt(db, attempt)

        self.assertEqual(1, provider.calls)
        self.assertEqual("RUNNING", action.status)
        self.assertEqual("UNCERTAIN", attempt.status)
        self.assertEqual("TIMEOUT", attempt.error_code)
        self.assertFalse(attempt.outcome_known)
        self.assertFalse(attempt.retryable)
        self.assertIsNone(attempt.completed_at)
        self.assertEqual(
            "Response action execution outcome uncertain",
            db.audit_logs[-1].action,
        )

    def test_value_error_during_heartbeat_cleanup_is_unknown_after_invocation(self):
        action = approved_action()
        db = Session(action, SimpleNamespace(id=2, status="Open", asset_id=3))
        provider = Provider()
        worker = ResponseWorker(
            session_factory=lambda: db,
            registry=Registry(provider),
            worker_id="worker-cleanup-value-error",
        )
        attempt = worker.claim_next(db)
        original_join = threading.Thread.join

        def join_then_raise(thread, timeout=None):
            original_join(thread, timeout)
            raise ValueError("heartbeat cleanup failed")

        with patch.object(threading.Thread, "join", new=join_then_raise):
            worker.execute_attempt(db, attempt)

        self.assertEqual(1, provider.calls)
        self.assertEqual("RUNNING", action.status)
        self.assertEqual("UNCERTAIN", attempt.status)
        self.assertEqual("UNKNOWN_OUTCOME", attempt.error_code)
        self.assertFalse(attempt.outcome_known)
        self.assertFalse(attempt.retryable)
        self.assertIsNone(attempt.completed_at)
        self.assertEqual(
            "Response action execution outcome uncertain",
            db.audit_logs[-1].action,
        )

    def test_identity_validation_error_during_cleanup_is_unknown_after_invocation(self):
        action = approved_action()
        db = Session(action, SimpleNamespace(id=2, status="Open", asset_id=3))
        provider = Provider()
        worker = ResponseWorker(
            session_factory=lambda: db,
            registry=Registry(provider),
            worker_id="worker-identity-cleanup-error",
        )
        attempt = worker.claim_next(db)
        original_join = threading.Thread.join

        def join_then_raise(thread, timeout=None):
            original_join(thread, timeout)
            raise ProviderIdentityValidationError("cleanup failed")

        with patch.object(threading.Thread, "join", new=join_then_raise):
            worker.execute_attempt(db, attempt)

        self.assertEqual(1, provider.calls)
        self.assertEqual("RUNNING", action.status)
        self.assertEqual("UNCERTAIN", attempt.status)
        self.assertEqual("UNKNOWN_OUTCOME", attempt.error_code)
        self.assertFalse(attempt.outcome_known)
        self.assertFalse(attempt.retryable)
        self.assertIsNone(attempt.completed_at)

    def test_generic_cleanup_exception_preserves_provider_identity(self):
        action = approved_action()
        db = Session(action, SimpleNamespace(id=2, status="Open", asset_id=3))

        class NamedProvider(Provider):
            provider_name = "custom-provider"
            provider_type = "custom"

        provider = NamedProvider()
        worker = ResponseWorker(
            session_factory=lambda: db,
            registry=Registry(provider),
            worker_id="worker-generic-cleanup-error",
        )
        attempt = worker.claim_next(db)
        original_join = threading.Thread.join

        def join_then_raise(thread, timeout=None):
            original_join(thread, timeout)
            raise RuntimeError("cleanup failed")

        with patch.object(threading.Thread, "join", new=join_then_raise):
            worker.execute_attempt(db, attempt)

        self.assertEqual(1, provider.calls)
        self.assertEqual("RUNNING", action.status)
        self.assertEqual("UNCERTAIN", attempt.status)
        self.assertEqual("UNKNOWN_OUTCOME", attempt.error_code)
        self.assertEqual("custom-provider", attempt.provider_name)
        self.assertEqual("custom", attempt.provider_type)
        self.assertFalse(attempt.outcome_known)
        self.assertFalse(attempt.retryable)
        self.assertIsNone(attempt.completed_at)

    def test_expired_claimed_attempt_is_not_transitioned_or_invoked(self):
        action = approved_action()
        db = Session(action, SimpleNamespace(id=2, status="Open"), [1, 0])
        provider = Provider()
        worker = ResponseWorker(
            session_factory=lambda: db,
            registry=Registry(provider),
            worker_id="worker-expired-claim",
        )
        attempt = worker.claim_next(db)
        attempt.lease_expires_at = datetime(2020, 1, 1)
        audit_count = len(db.audit_logs)

        worker.execute_attempt(db, attempt)

        self.assertEqual(0, provider.calls)
        self.assertEqual("RUNNING", action.status)
        self.assertEqual("CLAIMED", attempt.status)
        self.assertEqual(audit_count, len(db.audit_logs))

        transition = db.executed_statements[1]
        where = str(transition.whereclause)
        for field in (
            "id",
            "execution_attempt_id",
            "worker_id",
            "status",
            "lease_expires_at",
        ):
            self.assertIn(f"response_action_executions.{field}", where)
        params = transition.compile().params
        self.assertIn(attempt.execution_attempt_id, params.values())
        self.assertIn(worker.worker_id, params.values())
        self.assertIn("CLAIMED", params.values())

    def test_claimed_to_running_transition_extends_lease(self):
        action = approved_action()
        db = Session(action, SimpleNamespace(id=2, status="Open", asset_id=3))
        worker = ResponseWorker(
            session_factory=lambda: db,
            registry=Registry(Provider()),
            worker_id="worker-extended-lease",
        )
        attempt = worker.claim_next(db)

        worker.execute_attempt(db, attempt)

        transition = db.executed_statements[1]
        self.assertIn("lease_expires_at=", str(transition))
        datetime_values = [
            value
            for value in transition.compile().params.values()
            if isinstance(value, datetime)
        ]
        self.assertEqual(
            timedelta(seconds=config.RESPONSE_WORKER_LEASE_SECONDS),
            max(datetime_values) - min(datetime_values),
        )

    def test_failed_pre_invocation_heartbeat_prevents_provider_execution(self):
        action = approved_action()
        incident = SimpleNamespace(id=2, status="Open", asset_id=3)
        db = Session(action, incident)
        heartbeat_db = Session(action, incident, [0])
        provider = Provider()
        worker = ResponseWorker(
            session_factory=lambda: heartbeat_db,
            registry=Registry(provider),
            worker_id="worker-failed-pre-invocation-heartbeat",
        )
        attempt = worker.claim_next(db)
        audit_count = len(db.audit_logs)

        with patch.object(threading.Thread, "start") as thread_start:
            worker.execute_attempt(db, attempt)

        self.assertEqual(0, provider.calls)
        self.assertEqual("RUNNING", action.status)
        self.assertEqual("RUNNING", attempt.status)
        self.assertIsNone(attempt.result)
        self.assertIsNone(attempt.error_code)
        self.assertIsNone(attempt.completed_at)
        self.assertEqual(audit_count, len(db.audit_logs))
        thread_start.assert_not_called()
        self.assertEqual(1, heartbeat_db.close_count)

    def test_timeout_lease_loss_prevents_uncertain_finalization_and_audit(self):
        action = approved_action()
        db = Session(action, SimpleNamespace(id=2, status="Open"), [1, 1, 1, 0])

        class TimingOutProvider(Provider):
            def execute(self, request):
                self.calls += 1
                raise ProviderExecutionTimeout()

        provider = TimingOutProvider()
        worker = ResponseWorker(
            session_factory=lambda: db,
            registry=Registry(provider),
            worker_id="worker-timeout-lost-lease",
        )
        attempt = worker.claim_next(db)
        audit_count = len(db.audit_logs)

        worker.execute_attempt(db, attempt)

        self.assertEqual(1, provider.calls)
        self.assertEqual("RUNNING", action.status)
        self.assertEqual("RUNNING", attempt.status)
        self.assertIsNone(attempt.result)
        self.assertIsNone(attempt.error_code)
        self.assertEqual(audit_count, len(db.audit_logs))

    def test_expired_running_timeout_is_not_requeued(self):
        action = approved_action()
        action.status = "RUNNING"
        attempt = ResponseActionExecution(
            id=7,
            response_action_id=action.id,
            attempt_number=1,
            execution_attempt_id="timed-out-attempt",
            worker_id="worker-timeout-recovery",
            status="RUNNING",
            lease_expires_at=datetime(2020, 1, 1),
            last_heartbeat_at=datetime(2020, 1, 1),
            provider_name="mock",
            provider_type="mock",
            error_code="TIMEOUT",
            outcome_known=False,
            retryable=False,
        )
        db = Session(action, SimpleNamespace(id=2, status="Open"), [1])
        db.attempts.append(attempt)
        worker = ResponseWorker(
            session_factory=lambda: db,
            registry=Registry(Provider()),
            worker_id="worker-timeout-recovery",
        )

        recovered = worker.recover_expired_attempts(db)

        self.assertEqual(0, recovered)
        self.assertEqual("RUNNING", action.status)
        self.assertEqual("UNCERTAIN", attempt.status)
        self.assertFalse(attempt.outcome_known)
        self.assertFalse(attempt.retryable)

    def test_recovery_rechecks_lease_renewed_after_candidate_read(self):
        action = approved_action()
        action.status = "RUNNING"
        attempt = ResponseActionExecution(
            id=8,
            response_action_id=action.id,
            attempt_number=1,
            execution_attempt_id="renewed-after-scan",
            worker_id="worker-heartbeat",
            status="RUNNING",
            lease_expires_at=datetime(2020, 1, 1),
            last_heartbeat_at=datetime(2020, 1, 1),
            provider_name="mock",
            outcome_known=False,
            retryable=False,
        )
        db = Session(action, SimpleNamespace(id=2, status="Open"))
        db.attempts.append(attempt)

        class HeartbeatBeforeRecoveryLock(ResponseWorker):
            def _lock_recovery_candidate(self, session, candidate):
                attempt.lease_expires_at = datetime.utcnow() + timedelta(
                    minutes=1
                )
                return super()._lock_recovery_candidate(session, candidate)

        worker = HeartbeatBeforeRecoveryLock(
            session_factory=lambda: db,
            registry=Registry(Provider()),
            worker_id="worker-recovery",
        )

        with patch(
            "app.services.response_worker.RESPONSE_RECOVERY_ENABLED",
            True,
        ):
            recovered = worker.recover_expired_attempts(db)

        self.assertEqual(0, recovered)
        self.assertEqual("RUNNING", action.status)
        self.assertEqual("RUNNING", attempt.status)
        self.assertEqual([], db.audit_logs)
        self.assertEqual(0, db.commits)
        self.assertEqual(1, db.savepoint_rollbacks)

    def test_recovery_losing_conditional_update_does_not_mutate_action_or_audit(self):
        action = approved_action()
        action.status = "RUNNING"
        attempt = ResponseActionExecution(
            id=9,
            response_action_id=action.id,
            attempt_number=1,
            execution_attempt_id="conditional-recovery-race",
            worker_id="worker-old",
            status="CLAIMED",
            lease_expires_at=datetime(2020, 1, 1),
            last_heartbeat_at=datetime(2020, 1, 1),
            provider_name="mock",
            outcome_known=False,
            retryable=False,
        )
        db = Session(action, SimpleNamespace(id=2, status="Open"), [0])
        db.attempts.append(attempt)
        db.pending_work.append("unrelated caller work")
        worker = ResponseWorker(
            session_factory=lambda: db,
            registry=Registry(Provider()),
            worker_id="worker-recovery",
        )

        with patch(
            "app.services.response_worker.RESPONSE_RECOVERY_ENABLED",
            True,
        ):
            recovered = worker.recover_expired_attempts(db)

        self.assertEqual(0, recovered)
        self.assertEqual("RUNNING", action.status)
        self.assertIsNone(action.error_message)
        self.assertEqual("CLAIMED", attempt.status)
        self.assertFalse(attempt.outcome_known)
        self.assertFalse(attempt.retryable)
        self.assertEqual([], db.audit_logs)
        self.assertEqual(0, db.commits)
        self.assertEqual(1, db.savepoint_rollbacks)
        self.assertEqual(["unrelated caller work"], db.pending_work)
        self.assertEqual(0, db.rollbacks)

    def test_recovery_rechecks_attempt_after_reconciliation_wins(self):
        action = approved_action()
        action.status = "RUNNING"
        attempt = ResponseActionExecution(
            id=10,
            response_action_id=action.id,
            attempt_number=1,
            execution_attempt_id="reconciliation-wins",
            worker_id="worker-old",
            status="RUNNING",
            lease_expires_at=datetime(2020, 1, 1),
            last_heartbeat_at=datetime(2020, 1, 1),
            provider_name="mock",
            outcome_known=False,
            retryable=False,
        )
        db = Session(action, SimpleNamespace(id=2, status="Open"))
        db.attempts.append(attempt)

        class ReconciliationBeforeRecoveryLock(ResponseWorker):
            def _lock_recovery_candidate(self, session, candidate):
                attempt.status = "UNCERTAIN"
                return super()._lock_recovery_candidate(session, candidate)

        worker = ReconciliationBeforeRecoveryLock(
            session_factory=lambda: db,
            registry=Registry(Provider()),
            worker_id="worker-recovery",
        )

        with patch(
            "app.services.response_worker.RESPONSE_RECOVERY_ENABLED",
            True,
        ):
            recovered = worker.recover_expired_attempts(db)

        self.assertEqual(0, recovered)
        self.assertEqual("RUNNING", action.status)
        self.assertEqual("UNCERTAIN", attempt.status)
        self.assertEqual([], db.audit_logs)
        self.assertEqual(0, db.commits)

    def test_recovery_locks_action_before_execution_attempt(self):
        action = approved_action()
        attempt = ResponseActionExecution(
            id=11,
            response_action_id=action.id,
            attempt_number=1,
            execution_attempt_id="lock-order",
            worker_id="worker-lock-order",
            status="RUNNING",
            lease_expires_at=datetime(2020, 1, 1),
            last_heartbeat_at=datetime(2020, 1, 1),
        )
        db = Session(action, SimpleNamespace(id=2, status="Open"))
        db.attempts.append(attempt)
        worker = ResponseWorker(
            session_factory=lambda: db,
            registry=Registry(Provider()),
            worker_id="worker-recovery",
        )
        candidate = SimpleNamespace(
            id=attempt.id,
            response_action_id=attempt.response_action_id,
            execution_attempt_id=attempt.execution_attempt_id,
            worker_id=attempt.worker_id,
        )

        worker._lock_recovery_candidate(db, candidate)

        self.assertEqual(
            [ResponseAction, ResponseActionExecution],
            db.lock_order,
        )

    def test_provider_execution_periodically_renews_lease(self):
        action = approved_action()
        incident = SimpleNamespace(id=2, status="Open", asset_id=3)
        db = Session(action, incident)
        heartbeat_sessions = []
        two_heartbeats = threading.Event()

        class HeartbeatSession(Session):
            def execute(self, statement):
                result = super().execute(statement)
                heartbeat_sessions.append(self)
                if len(heartbeat_sessions) >= 2:
                    two_heartbeats.set()
                return result

        class SlowProvider(Provider):
            def execute(self, request):
                if not two_heartbeats.wait(timeout=2):
                    raise AssertionError("Expected periodic lease heartbeats")
                return super().execute(request)

        worker = ResponseWorker(
            session_factory=lambda: HeartbeatSession(action, incident),
            registry=Registry(SlowProvider()),
            worker_id="worker-periodic-heartbeat",
        )
        attempt = worker.claim_next(db)

        with patch(
            "app.services.response_worker."
            "RESPONSE_WORKER_HEARTBEAT_INTERVAL_SECONDS",
            0.01,
        ):
            worker.execute_attempt(db, attempt)

        self.assertGreaterEqual(len(heartbeat_sessions), 2)
        self.assertTrue(all(session is not db for session in heartbeat_sessions))
        self.assertTrue(
            all(session.close_count == 1 for session in heartbeat_sessions)
        )
        self.assertEqual("SUCCEEDED", action.status)

    def test_heartbeat_uses_a_separate_session_factory_session(self):
        action = approved_action()
        incident = SimpleNamespace(id=2, status="Open", asset_id=3)
        execution_db = Session(action, incident)
        heartbeat_called = threading.Event()
        created_sessions = []
        heartbeat_sessions = []

        def session_factory():
            heartbeat_db = Session(action, incident, [1])
            created_sessions.append(heartbeat_db)
            return heartbeat_db

        class TrackingWorker(ResponseWorker):
            def heartbeat(self, db, attempt):
                heartbeat_sessions.append(db)
                result = super().heartbeat(db, attempt)
                heartbeat_called.set()
                return result

        class WaitingProvider(Provider):
            def execute(self, request):
                if not heartbeat_called.wait(timeout=2):
                    raise AssertionError("Expected a lease heartbeat")
                return super().execute(request)

        worker = TrackingWorker(
            session_factory=session_factory,
            registry=Registry(WaitingProvider()),
            worker_id="worker-separate-heartbeat-session",
        )
        attempt = worker.claim_next(execution_db)

        with patch(
            "app.services.response_worker."
            "RESPONSE_WORKER_HEARTBEAT_INTERVAL_SECONDS",
            0.01,
        ):
            worker.execute_attempt(execution_db, attempt)

        self.assertTrue(heartbeat_sessions)
        self.assertEqual(created_sessions, heartbeat_sessions)
        self.assertTrue(
            all(session is not execution_db for session in heartbeat_sessions)
        )
        self.assertTrue(
            all(session.close_count == 1 for session in heartbeat_sessions)
        )

    def test_heartbeat_stops_after_provider_execution_finishes(self):
        action = approved_action()
        incident = SimpleNamespace(id=2, status="Open", asset_id=3)
        db = Session(action, incident)
        heartbeat_sessions = []

        def session_factory():
            heartbeat_sessions.append(Session(action, incident))
            return heartbeat_sessions[-1]

        worker = ResponseWorker(
            session_factory=session_factory,
            registry=Registry(Provider()),
            worker_id="worker-stop-heartbeat",
        )
        attempt = worker.claim_next(db)

        with patch(
            "app.services.response_worker."
            "RESPONSE_WORKER_HEARTBEAT_INTERVAL_SECONDS",
            60,
        ):
            worker.execute_attempt(db, attempt)

        self.assertEqual(1, len(heartbeat_sessions))
        self.assertEqual(1, heartbeat_sessions[0].close_count)
        self.assertEqual("SUCCEEDED", action.status)

    def test_heartbeat_session_closes_when_provider_execution_raises(self):
        action = approved_action()
        incident = SimpleNamespace(id=2, status="Open", asset_id=3)
        db = Session(action, incident)
        heartbeat_called = threading.Event()
        heartbeat_sessions = []

        def session_factory():
            heartbeat_db = Session(action, incident, [1])
            heartbeat_sessions.append(heartbeat_db)
            return heartbeat_db

        class TrackingWorker(ResponseWorker):
            def heartbeat(self, heartbeat_db, attempt):
                result = super().heartbeat(heartbeat_db, attempt)
                heartbeat_called.set()
                return result

        class RaisingProvider(Provider):
            def execute(self, request):
                self.calls += 1
                if not heartbeat_called.wait(timeout=2):
                    raise AssertionError("Expected a lease heartbeat")
                raise RuntimeError("provider execution failed")

        worker = TrackingWorker(
            session_factory=session_factory,
            registry=Registry(RaisingProvider()),
            worker_id="worker-provider-exception",
        )
        attempt = worker.claim_next(db)

        with patch(
            "app.services.response_worker."
            "RESPONSE_WORKER_HEARTBEAT_INTERVAL_SECONDS",
            0.01,
        ):
            worker.execute_attempt(db, attempt)

        self.assertEqual(1, worker.registry.provider.calls)
        self.assertTrue(heartbeat_sessions)
        self.assertTrue(
            all(session.close_count == 1 for session in heartbeat_sessions)
        )
        self.assertEqual("UNCERTAIN", attempt.status)

    def test_heartbeat_failure_is_logged_without_interrupting_provider(self):
        action = approved_action()
        incident = SimpleNamespace(id=2, status="Open", asset_id=3)
        db = Session(action, incident)
        heartbeat_started = threading.Event()
        heartbeat_sessions = []

        def session_factory():
            heartbeat_db = Session(action, incident, [1])
            heartbeat_sessions.append(heartbeat_db)
            return heartbeat_db

        class FailingHeartbeatWorker(ResponseWorker):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.heartbeat_calls = 0

            def heartbeat(self, heartbeat_session, attempt):
                self.heartbeat_calls += 1
                if self.heartbeat_calls == 1:
                    return super().heartbeat(heartbeat_session, attempt)
                heartbeat_started.set()
                raise RuntimeError("heartbeat database failure")

        class WaitingProvider(Provider):
            def execute(self, request):
                if not heartbeat_started.wait(timeout=2):
                    raise AssertionError("Expected a lease heartbeat")
                return super().execute(request)

        worker = FailingHeartbeatWorker(
            session_factory=session_factory,
            registry=Registry(WaitingProvider()),
            worker_id="worker-heartbeat-failure",
        )
        attempt = worker.claim_next(db)

        with patch(
            "app.services.response_worker."
            "RESPONSE_WORKER_HEARTBEAT_INTERVAL_SECONDS",
            0.01,
        ):
            with self.assertLogs(
                "app.services.response_worker",
                level="ERROR",
            ) as logged:
                worker.execute_attempt(db, attempt)

        self.assertEqual(1, worker.registry.provider.calls)
        self.assertEqual("SUCCEEDED", action.status)
        self.assertEqual(2, len(heartbeat_sessions))
        self.assertTrue(
            all(session.close_count == 1 for session in heartbeat_sessions)
        )
        self.assertIn("Response worker heartbeat failed", logged.output[0])
        self.assertIn("heartbeat database failure", logged.output[0])

    def test_lost_heartbeat_lease_prevents_stale_worker_finalization(self):
        action = approved_action()
        incident = SimpleNamespace(id=2, status="Open", asset_id=3)
        heartbeat_attempted = threading.Event()
        heartbeat_calls = [0]
        heartbeat_sessions = []

        class LostLeaseSession(Session):
            def execute(self, statement):
                heartbeat_calls[0] += 1
                if heartbeat_calls[0] == 1:
                    return Result(rowcount=1)
                heartbeat_attempted.set()
                return Result(rowcount=0)

        def session_factory():
            heartbeat_db = LostLeaseSession(action, incident)
            heartbeat_sessions.append(heartbeat_db)
            return heartbeat_db

        db = Session(action, incident, [1, 1, 0])

        class WaitingProvider(Provider):
            def execute(self, request):
                if not heartbeat_attempted.wait(timeout=2):
                    raise AssertionError("Expected a lease heartbeat attempt")
                return super().execute(request)

        provider = WaitingProvider()
        worker = ResponseWorker(
            session_factory=session_factory,
            registry=Registry(provider),
            worker_id="worker-lost-heartbeat-lease",
        )
        attempt = worker.claim_next(db)
        audit_log_count = len(db.audit_logs)

        with patch(
            "app.services.response_worker."
            "RESPONSE_WORKER_HEARTBEAT_INTERVAL_SECONDS",
            0.01,
        ):
            worker.execute_attempt(db, attempt)

        self.assertEqual(1, provider.calls)
        self.assertEqual("RUNNING", action.status)
        self.assertEqual("RUNNING", attempt.status)
        self.assertEqual(audit_log_count, len(db.audit_logs))
        self.assertEqual(2, len(heartbeat_sessions))
        self.assertTrue(
            all(session.close_count == 1 for session in heartbeat_sessions)
        )

    def test_missing_provider_name_recovery_is_uncertain_and_not_requeued(self):
        action = approved_action()
        action.status = "RUNNING"
        attempt = ResponseActionExecution(
            id=4,
            response_action_id=action.id,
            attempt_number=1,
            execution_attempt_id="missing-provider",
            worker_id="worker-old",
            status="RUNNING",
            lease_expires_at=datetime(2020, 1, 1),
            last_heartbeat_at=datetime(2020, 1, 1),
            provider_name=None,
        )
        db = Session(action, SimpleNamespace(id=2, status="Open"), [1])
        db.attempts.append(attempt)
        worker = ResponseWorker(
            session_factory=lambda: db,
            registry=Registry(Provider()),
            worker_id="worker-new",
        )

        recovered = worker.recover_expired_attempts(db)

        self.assertEqual(0, recovered)
        self.assertEqual("RUNNING", action.status)
        self.assertEqual("UNCERTAIN", attempt.status)
        self.assertFalse(attempt.outcome_known)
        self.assertFalse(attempt.retryable)

    def test_expired_claimed_attempt_is_safely_requeued(self):
        action = approved_action()
        action.status = "RUNNING"
        attempt = ResponseActionExecution(
            id=5,
            response_action_id=action.id,
            attempt_number=1,
            execution_attempt_id="safe-recovery",
            worker_id="worker-old",
            status="CLAIMED",
            lease_expires_at=datetime(2020, 1, 1),
            last_heartbeat_at=datetime(2020, 1, 1),
            provider_name="mock",
            provider_type="mock",
        )
        db = Session(action, SimpleNamespace(id=2, status="Open"), [1])
        db.attempts.append(attempt)
        worker = ResponseWorker(
            session_factory=lambda: db,
            registry=Registry(Provider()),
            worker_id="worker-new",
        )

        recovered = worker.recover_expired_attempts(db)

        self.assertEqual(1, recovered)
        self.assertEqual("APPROVED", action.status)
        self.assertEqual("FAILED", attempt.status)
        self.assertTrue(attempt.outcome_known)
        self.assertTrue(attempt.retryable)

    def test_provider_boundary_refuses_missing_durable_metadata(self):
        action = approved_action()
        db = Session(action, SimpleNamespace(id=2, status="Open", asset_id=3))
        provider = Provider()
        worker = ResponseWorker(
            session_factory=lambda: db,
            registry=Registry(provider),
            worker_id="worker-missing-provider",
        )
        attempt = ResponseActionExecution(
            id=6,
            response_action_id=action.id,
            attempt_number=1,
            execution_attempt_id="missing-boundary-provider",
            worker_id="worker-missing-provider",
            status="CLAIMED",
            lease_expires_at=datetime.utcnow(),
            last_heartbeat_at=datetime.utcnow(),
            provider_name=None,
        )
        db.attempts.append(attempt)

        worker.execute_attempt(db, attempt)

        self.assertEqual(0, provider.calls)
        self.assertEqual("UNCERTAIN", attempt.status)
        self.assertFalse(attempt.outcome_known)
        self.assertFalse(attempt.retryable)

    def test_provider_name_and_type_are_durable_before_invocation(self):
        action = approved_action()
        db = Session(action, SimpleNamespace(id=2, status="Open", asset_id=3))
        observed = {}

        class InspectingProvider(Provider):
            def execute(self, request):
                observed["provider_name"] = db.attempts[0].provider_name
                observed["provider_type"] = db.attempts[0].provider_type
                observed["status"] = db.attempts[0].status
                return super().execute(request)

        provider = InspectingProvider()
        worker = ResponseWorker(
            session_factory=lambda: db,
            registry=Registry(provider),
            worker_id="worker-durable-provider",
        )
        attempt = worker.claim_next(db)

        worker.execute_attempt(db, attempt)

        self.assertEqual("mock", observed["provider_name"])
        self.assertEqual("mock", observed["provider_type"])
        self.assertEqual("RUNNING", observed["status"])

    def test_provider_selection_failure_is_known_and_provider_not_called(self):
        action = approved_action()
        db = Session(action, SimpleNamespace(id=2, status="Open", asset_id=3))
        provider = Provider()

        class FailingRegistry:
            def validate_action(self, provider_name, action_type):
                raise ValueError("provider is unavailable")

        worker = ResponseWorker(
            session_factory=lambda: db,
            registry=FailingRegistry(),
            worker_id="worker-provider-selection",
        )
        attempt = worker.claim_next(db)

        worker.execute_attempt(db, attempt)

        self.assertEqual(0, provider.calls)
        self.assertEqual("FAILED", action.status)
        self.assertEqual("FAILED", attempt.status)
        self.assertTrue(attempt.outcome_known)
        self.assertFalse(attempt.retryable)

    def test_worker_imports_models_required_for_orm_relationships(self):
        configure_mappers()

    def test_worker_configuration_defaults_to_disabled(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("RESPONSE_WORKER_ENABLED", None)
            reloaded = importlib.reload(config)
        self.assertFalse(reloaded.RESPONSE_WORKER_ENABLED)
if __name__ == "__main__":
    unittest.main()
