from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256

from app.core.config import (
    MDE_ISOLATION_COMMENT_TEMPLATE,
    MDE_ISOLATION_TYPE,
)
from app.schemas.response_execution import (
    ProviderErrorCode,
    ProviderResult,
    ResponseExecutionRequest,
)
from app.services.response_providers import ResponseProvider


SUPPORTED_ACTION_TYPES = frozenset({"REQUEST_ISOLATION"})
ALLOWED_ISOLATION_TYPES = frozenset({"Full", "Selective"})


@dataclass(frozen=True)
class MDEIsolationRequest:
    machine_id: str
    comment: str
    isolation_type: str


class MDEResponseProvider(ResponseProvider):
    @property
    def provider_name(self) -> str:
        return "mde"

    @property
    def provider_type(self) -> str:
        return "mde"

    def supports(self, action_type: str) -> bool:
        return action_type.strip().upper() in SUPPORTED_ACTION_TYPES

    def _build_isolation_request(
        self,
        request: ResponseExecutionRequest,
    ) -> MDEIsolationRequest:
        if not self.supports(request.action_type):
            raise ValueError(
                f"MDE provider does not support action type {request.action_type}"
            )
        if request.provider_name != self.provider_name:
            raise ValueError("MDE provider identity is missing or invalid")
        if not request.external_machine_id:
            raise ValueError("MDE machine identity is required")
        if MDE_ISOLATION_TYPE not in ALLOWED_ISOLATION_TYPES:
            raise ValueError("MDE isolation type is not supported")
        return MDEIsolationRequest(
            machine_id=request.external_machine_id,
            comment=MDE_ISOLATION_COMMENT_TEMPLATE,
            isolation_type=MDE_ISOLATION_TYPE,
        )

    def execute(self, request: ResponseExecutionRequest) -> ProviderResult:
        started_at = datetime.utcnow()
        try:
            isolation_request = self._build_isolation_request(request)
        except ValueError as error:
            return ProviderResult(
                success=False,
                provider_name=self.provider_name,
                provider_type=self.provider_type,
                provider_status="INVALID_REQUEST",
                error_code=ProviderErrorCode.INVALID_TARGET,
                error=str(error),
                started_at=started_at,
                completed_at=datetime.utcnow(),
                dry_run=request.dry_run,
                retryable=False,
                outcome_known=True,
            )

        if not request.dry_run:
            return ProviderResult(
                success=False,
                provider_name=self.provider_name,
                provider_type=self.provider_type,
                provider_status="DISABLED",
                message=(
                    "Live MDE execution is intentionally disabled because "
                    "the project has no verified MDE environment or credentials"
                ),
                error_code=ProviderErrorCode.PROVIDER_UNAVAILABLE,
                started_at=started_at,
                completed_at=datetime.utcnow(),
                dry_run=False,
                retryable=False,
                outcome_known=True,
            )

        fingerprint = sha256(
            "|".join(
                (
                    isolation_request.machine_id,
                    isolation_request.comment,
                    isolation_request.isolation_type,
                )
            ).encode("utf-8")
        ).hexdigest()[:16]
        return ProviderResult(
            success=True,
            provider_name=self.provider_name,
            provider_type=self.provider_type,
            provider_correlation_id=f"mde-dry-run-{fingerprint}",
            provider_status="DRY_RUN_SIMULATED",
            message=(
                "MDE isolation was simulated; no external request was made"
            ),
            started_at=started_at,
            completed_at=datetime.utcnow(),
            dry_run=True,
            retryable=False,
            outcome_known=True,
        )
