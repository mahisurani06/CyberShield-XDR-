from datetime import datetime

from app.schemas.response_execution import (
    ProviderErrorCode,
    ProviderResult,
    ResponseExecutionRequest,
)
from app.services.response_providers import ResponseProvider


SUPPORTED_ACTION_TYPES = frozenset(
    {
        "ESCALATE",
        "COLLECT_EVIDENCE_REQUEST",
        "REQUEST_ISOLATION",
        "REQUEST_IP_BLOCK",
    }
)


class MockResponseProvider(ResponseProvider):
    @property
    def provider_name(self) -> str:
        return "mock"

    @property
    def provider_type(self) -> str:
        return "mock"

    def supports(self, action_type: str) -> bool:
        return action_type.strip().upper() in SUPPORTED_ACTION_TYPES

    def execute(self, request: ResponseExecutionRequest) -> ProviderResult:
        started_at = datetime.utcnow()
        completed_at = datetime.utcnow()
        return ProviderResult(
            success=True,
            provider_name=self.provider_name,
            provider_type=self.provider_type,
            provider_correlation_id=f"mock-{request.execution_attempt_id}",
            provider_status="SIMULATED",
            message="Mock response provider simulated the requested action",
            started_at=started_at,
            completed_at=completed_at,
            dry_run=request.dry_run,
            retryable=False,
            outcome_known=True,
        )


def create_default_response_provider_registry() -> "ResponseProviderRegistry":
    from app.services.response_providers import ResponseProviderRegistry
    from app.services.mde_response_provider import MDEResponseProvider

    registry = ResponseProviderRegistry()
    registry.register(MockResponseProvider())
    registry.register(MDEResponseProvider())
    return registry
