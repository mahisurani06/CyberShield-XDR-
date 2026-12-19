from datetime import datetime

from app.schemas.response_execution import (
    ProviderErrorCode,
    ProviderResult,
    ResponseExecutionRequest,
)


def create_unknown_provider_result(
    request: ResponseExecutionRequest,
    provider_name: str,
    provider_type: str,
    started_at: datetime,
    error_code: ProviderErrorCode,
    error: str,
) -> ProviderResult:
    timed_out = error_code == ProviderErrorCode.TIMEOUT
    return ProviderResult(
        success=False,
        provider_name=provider_name,
        provider_type=provider_type,
        provider_status="TIMEOUT" if timed_out else "OUTCOME_UNKNOWN",
        message=error,
        error_code=error_code,
        error=error,
        started_at=started_at,
        completed_at=None,
        dry_run=request.dry_run,
        retryable=False,
        outcome_known=False,
    )
