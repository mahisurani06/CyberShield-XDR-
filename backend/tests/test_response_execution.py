import json
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from app.models.response_action import ResponseAction
from app.schemas.response_execution import ProviderResult
from app.services.response_execution import execute_response_action
from app.services.response_providers import (
    ProviderExecutionTimeout,
    ResponseProviderRegistry,
)


class Query:
    def __init__(self, value):
        self.value = value

    def filter(self, *args):
        return self

    def first(self):
        return self.value


class Result:
    rowcount = 1


class Session:
    def __init__(self, action, incident):
        self.action = action
        self.incident = incident
        self.audit = []
        self.commits = 0
        self.rollbacks = 0

    def query(self, model):
        if model.__name__ == "ResponseAction":
            return Query(self.action)
        if model.__name__ == "Incident":
            return Query(self.incident)
        return Query(None)

    def execute(self, statement):
        self.action.status = "RUNNING"
        return Result()

    def add(self, item):
        self.audit.append(item)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def refresh(self, item):
        return None


class Provider:
    provider_name = "mock"
    provider_type = "mock"

    def __init__(self, result):
        self.result = result
        self.calls = 0

    def supports(self, action_type):
        return action_type == "REQUEST_ISOLATION"

    def execute(self, request):
        self.calls += 1
        return self.result


def approved_action():
    return ResponseAction(
        id=1,
        incident_id=2,
        action_type="REQUEST_ISOLATION",
        status="APPROVED",
        requested_by="analyst@example.com",
        approved_by="admin@example.com",
        approved_at=datetime.utcnow(),
        target_asset_id=3,
        target_value="endpoint-3",
        idempotency_key="execution-test",
    )


class ResponseExecutionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.broadcast = patch(
            "app.services.response_execution.manager.broadcast",
            new_callable=AsyncMock,
        ).start()
        self.addCleanup(patch.stopall)

    def result(self, success=True):
        now = datetime.utcnow()
        return ProviderResult(
            success=success,
            provider_name="mock",
            provider_type="mock",
            provider_correlation_id="mock-correlation",
            provider_status="SIMULATED" if success else "FAILED",
            message="simulated",
            error=None if success else "simulated failure",
            started_at=now,
            completed_at=now,
            dry_run=True,
            retryable=False,
            outcome_known=True,
        )

    def registry(self, result):
        provider = Provider(result)
        registry = ResponseProviderRegistry()
        registry.register(provider)
        return registry, provider

    async def test_approved_action_executes_successfully(self):
        action = approved_action()
        registry, provider = self.registry(self.result())

        executed = await execute_response_action(
            action.id,
            Session(action, SimpleNamespace(id=2, status="Open")),
            SimpleNamespace(email="admin@example.com", role="admin"),
            registry,
        )

        self.assertEqual("SUCCEEDED", executed.status)
        self.assertIsNotNone(executed.started_at)
        self.assertIsNotNone(executed.completed_at)
        self.assertIsNone(executed.error_message)
        self.assertEqual("mock-correlation", json.loads(executed.result)["provider_correlation_id"])
        self.assertEqual(1, provider.calls)
        self.assertEqual(2, self.broadcast.await_count)

    async def test_provider_failure_persists_failed_state(self):
        action = approved_action()
        registry, provider = self.registry(self.result(success=False))

        executed = await execute_response_action(
            action.id,
            Session(action, SimpleNamespace(id=2, status="Open")),
            SimpleNamespace(email="admin@example.com", role="admin"),
            registry,
        )

        self.assertEqual("FAILED", executed.status)
        self.assertIsNotNone(executed.completed_at)
        self.assertEqual("simulated failure", executed.error_message)
        self.assertEqual(1, provider.calls)

    async def test_timeout_and_provider_exception_remain_uncertain_and_nonretryable(self):
        for error, error_code in (
            (ProviderExecutionTimeout(), "TIMEOUT"),
            (ValueError("provider failed after invocation"), "UNKNOWN_OUTCOME"),
        ):
            with self.subTest(error_code=error_code):
                action = approved_action()
                incident = SimpleNamespace(id=2, status="Open")
                db = Session(action, incident)

                class FailingProvider(Provider):
                    def execute(self, request):
                        self.calls += 1
                        raise error

                provider = FailingProvider(self.result())
                registry = ResponseProviderRegistry()
                registry.register(provider)

                executed = await execute_response_action(
                    action.id,
                    db,
                    SimpleNamespace(
                        email="admin@example.com",
                        role="admin",
                    ),
                    registry,
                )

                self.assertEqual("RUNNING", executed.status)
                self.assertIsNone(executed.completed_at)
                self.assertIsNotNone(executed.error_message)
                self.assertEqual(1, provider.calls)
                result = json.loads(executed.result)
                self.assertEqual(error_code, result["error_code"])
                self.assertFalse(result["outcome_known"])
                self.assertFalse(result["retryable"])
                self.assertIsNone(result["completed_at"])
                self.assertEqual("mock", result["provider_name"])
                self.assertEqual("mock", result["provider_type"])
                self.assertTrue(result["dry_run"])
                self.assertEqual(
                    "Response action execution outcome uncertain",
                    db.audit[-1].action,
                )

                with self.assertRaises(HTTPException) as second_attempt:
                    await execute_response_action(
                        action.id,
                        db,
                        SimpleNamespace(
                            email="admin@example.com",
                            role="admin",
                        ),
                        registry,
                    )

                self.assertEqual(409, second_attempt.exception.status_code)
                self.assertEqual(1, provider.calls)

    async def test_only_approved_actions_execute(self):
        for state in ("REQUESTED", "REJECTED", "RUNNING", "SUCCEEDED", "FAILED"):
            action = approved_action()
            action.status = state
            registry, provider = self.registry(self.result())

            with self.assertRaises(HTTPException) as error:
                await execute_response_action(
                    action.id,
                    Session(action, SimpleNamespace(id=2, status="Open")),
                    SimpleNamespace(email="admin@example.com", role="analyst"),
                    registry,
                )

            self.assertEqual(409, error.exception.status_code)
            self.assertEqual(0, provider.calls)

    async def test_resolved_incident_does_not_execute(self):
        action = approved_action()
        registry, provider = self.registry(self.result())

        with self.assertRaises(HTTPException) as error:
            await execute_response_action(
                action.id,
                Session(action, SimpleNamespace(id=2, status="Resolved")),
                SimpleNamespace(email="admin@example.com", role="admin"),
                registry,
            )

        self.assertEqual(409, error.exception.status_code)
        self.assertEqual("APPROVED", action.status)
        self.assertEqual(0, provider.calls)


if __name__ == "__main__":
    unittest.main()
