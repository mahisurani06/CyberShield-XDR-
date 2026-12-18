import socket
import subprocess
import unittest
from datetime import datetime
from unittest.mock import patch

from app.core.config import RESPONSE_ENABLED_PROVIDERS
from app.schemas.response_execution import (
    ProviderErrorCode,
    ResponseExecutionRequest,
)
from app.services.mde_response_provider import MDEResponseProvider
from app.services.mock_response_provider import (
    create_default_response_provider_registry,
)


class MDEResponseProviderTests(unittest.TestCase):
    def setUp(self):
        self.provider = MDEResponseProvider()

    def request(self, **overrides):
        values = {
            "response_action_id": 1,
            "incident_id": 2,
            "action_type": "REQUEST_ISOLATION",
            "requested_by": "analyst@example.com",
            "approved_by": "admin@example.com",
            "approved_at": datetime(2026, 1, 1),
            "execution_attempt_id": "attempt-1",
            "request_correlation_id": "request-1",
            "timeout_seconds": 30,
            "dry_run": True,
            "provider_name": "mde",
            "provider_tenant_or_environment": "tenant-a",
            "external_machine_id": "real-mde-machine-id",
            "identity_mapping_id": 1,
            "identity_version": 1,
            "target_value": "untrusted-target",
        }
        values.update(overrides)
        return ResponseExecutionRequest(**values)

    def test_supports_only_isolation(self):
        self.assertTrue(self.provider.supports("REQUEST_ISOLATION"))
        self.assertFalse(self.provider.supports("REQUEST_IP_BLOCK"))
        self.assertFalse(self.provider.supports("ESCALATE"))
        self.assertFalse(self.provider.supports("COLLECT_EVIDENCE_REQUEST"))

    def test_dry_run_succeeds_without_network_activity(self):
        request = self.request()
        with patch.object(socket, "socket", side_effect=AssertionError):
            with patch.object(subprocess, "run", side_effect=AssertionError):
                result = self.provider.execute(request)

        self.assertTrue(result.success)
        self.assertEqual("mde", result.provider_name)
        self.assertEqual("mde", result.provider_type)
        self.assertTrue(result.dry_run)
        self.assertTrue(result.outcome_known)
        self.assertEqual("DRY_RUN_SIMULATED", result.provider_status)
        self.assertIn("no external request", result.message)

    def test_live_mode_fails_closed_without_network_activity(self):
        request = self.request(dry_run=False)
        with patch.object(socket, "socket", side_effect=AssertionError):
            with patch.object(subprocess, "run", side_effect=AssertionError):
                result = self.provider.execute(request)

        self.assertFalse(result.success)
        self.assertEqual(ProviderErrorCode.PROVIDER_UNAVAILABLE, result.error_code)
        self.assertEqual("DISABLED", result.provider_status)
        self.assertFalse(result.dry_run)
        self.assertTrue(result.outcome_known)
        self.assertFalse(result.retryable)
        self.assertIn("intentionally disabled", result.message)

    def test_invalid_isolation_type_is_rejected(self):
        with patch(
            "app.services.mde_response_provider.MDE_ISOLATION_TYPE",
            "Unsupported",
        ):
            result = self.provider.execute(self.request())

        self.assertFalse(result.success)
        self.assertEqual(ProviderErrorCode.INVALID_TARGET, result.error_code)

    def test_machine_identity_is_required_and_target_value_is_not_used(self):
        result = self.provider.execute(
            self.request(external_machine_id=None)
        )

        self.assertFalse(result.success)
        self.assertEqual(ProviderErrorCode.INVALID_TARGET, result.error_code)

    def test_dry_run_is_deterministic_except_for_timestamps(self):
        first = self.provider.execute(self.request())
        second = self.provider.execute(self.request())

        self.assertEqual(first.provider_correlation_id, second.provider_correlation_id)
        self.assertEqual(first.provider_status, second.provider_status)
        self.assertEqual(first.message, second.message)
        self.assertEqual(first.success, second.success)

    def test_registry_contains_mde_but_default_enables_only_mock(self):
        registry = create_default_response_provider_registry()

        self.assertEqual(frozenset({"mock"}), RESPONSE_ENABLED_PROVIDERS)
        self.assertIsInstance(registry.get("mde"), MDEResponseProvider)


if __name__ == "__main__":
    unittest.main()
