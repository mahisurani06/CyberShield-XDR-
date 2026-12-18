import unittest
from datetime import datetime
from unittest.mock import patch

from pydantic import ValidationError

from app.core.config import (
    RESPONSE_ENABLED_PROVIDERS,
    RESPONSE_EXECUTION_DRY_RUN_DEFAULT,
    RESPONSE_PROVIDER_TIMEOUT_SECONDS,
)
from app.schemas.response_execution import (
    ProviderErrorCode,
    ProviderResult,
    ResponseExecutionRequest,
)
from app.services.mock_response_provider import (
    MockResponseProvider,
    create_default_response_provider_registry,
)


class ResponseProviderTests(unittest.TestCase):
    def request(self, **overrides):
        values = {
            "response_action_id": 1,
            "incident_id": 2,
            "action_type": "REQUEST_ISOLATION",
            "requested_by": "analyst@example.com",
            "approved_by": "admin@example.com",
            "approved_at": datetime.utcnow(),
            "execution_attempt_id": "attempt-1",
            "request_correlation_id": "request-1",
            "timeout_seconds": 30,
            "dry_run": True,
        }
        values.update(overrides)
        return ResponseExecutionRequest(**values)

    def test_mock_provider_identity_and_capabilities(self):
        provider = MockResponseProvider()

        self.assertEqual("mock", provider.provider_name)
        self.assertEqual("mock", provider.provider_type)
        for action_type in (
            "ESCALATE",
            "COLLECT_EVIDENCE_REQUEST",
            "REQUEST_ISOLATION",
            "REQUEST_IP_BLOCK",
        ):
            self.assertTrue(provider.supports(action_type))
        self.assertFalse(provider.supports("UNSUPPORTED_ACTION"))

    def test_registry_resolves_known_provider_and_rejects_unknown_or_unsupported(self):
        registry = create_default_response_provider_registry()

        self.assertIsInstance(registry.get("mock"), MockResponseProvider)
        self.assertIsInstance(
            registry.validate_action("mock", "REQUEST_IP_BLOCK"),
            MockResponseProvider,
        )
        with self.assertRaisesRegex(ValueError, "Unknown provider"):
            registry.get("unknown")
        with self.assertRaisesRegex(ValueError, "does not support"):
            registry.validate_action("mock", "UNSUPPORTED_ACTION")

    def test_registry_does_not_import_provider_names(self):
        registry = create_default_response_provider_registry()

        with self.assertRaises(ValueError):
            registry.get("os.system")

    def test_execution_request_requires_normalized_fields(self):
        request = self.request()

        self.assertTrue(request.dry_run)
        self.assertEqual(1, request.response_action_id)
        with self.assertRaises(ValidationError):
            self.request(response_action_id=0)
        with self.assertRaises(ValidationError):
            self.request(timeout_seconds=0)
        with self.assertRaises(ValidationError):
            ResponseExecutionRequest(
                **{
                    **request.model_dump(),
                    "unexpected": "value",
                }
            )

    def test_provider_result_normalizes_success_and_failure_fields(self):
        now = datetime.utcnow()
        success = ProviderResult(
            success=True,
            provider_name="mock",
            provider_type="mock",
            provider_correlation_id="provider-1",
            provider_status="SIMULATED",
            message="simulated",
            started_at=now,
            completed_at=now,
            dry_run=True,
            retryable=False,
            outcome_known=True,
        )
        failure = ProviderResult(
            success=False,
            provider_name="mock",
            provider_type="mock",
            provider_status="FAILED",
            error_code=ProviderErrorCode.PROVIDER_REJECTED,
            error="provider rejected request",
            started_at=now,
            dry_run=True,
            retryable=True,
            outcome_known=False,
        )

        self.assertEqual("provider-1", success.provider_correlation_id)
        self.assertTrue(success.dry_run)
        self.assertFalse(failure.success)
        self.assertEqual(ProviderErrorCode.PROVIDER_REJECTED, failure.error_code)
        self.assertTrue(failure.retryable)
        self.assertFalse(failure.outcome_known)

    def test_mock_provider_is_dry_run_and_does_not_use_network_or_shell(self):
        provider = MockResponseProvider()

        with patch("socket.socket", side_effect=AssertionError("network call")):
            with patch("subprocess.run", side_effect=AssertionError("shell call")):
                result = provider.execute(self.request())

        self.assertTrue(result.success)
        self.assertTrue(result.dry_run)
        self.assertEqual("mock", result.provider_name)

    def test_default_configuration_is_safe(self):
        self.assertTrue(RESPONSE_EXECUTION_DRY_RUN_DEFAULT)
        self.assertEqual(30, RESPONSE_PROVIDER_TIMEOUT_SECONDS)
        self.assertEqual(frozenset({"mock"}), RESPONSE_ENABLED_PROVIDERS)


if __name__ == "__main__":
    unittest.main()
