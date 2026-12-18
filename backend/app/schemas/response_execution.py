from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class ProviderErrorCode(StrEnum):
    TIMEOUT = "TIMEOUT"
    CONNECTION_FAILURE = "CONNECTION_FAILURE"
    PROVIDER_AUTHENTICATION_FAILURE = "PROVIDER_AUTHENTICATION_FAILURE"
    PROVIDER_REJECTED = "PROVIDER_REJECTED"
    UNSUPPORTED_ACTION = "UNSUPPORTED_ACTION"
    UNKNOWN_PROVIDER = "UNKNOWN_PROVIDER"
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    MALFORMED_PROVIDER_RESPONSE = "MALFORMED_PROVIDER_RESPONSE"
    DUPLICATE_EXECUTION = "DUPLICATE_EXECUTION"
    INVALID_TARGET = "INVALID_TARGET"
    UNKNOWN_OUTCOME = "UNKNOWN_OUTCOME"


class ResponseExecutionRequest(BaseModel):
    response_action_id: int = Field(..., gt=0)
    incident_id: int = Field(..., gt=0)
    action_type: str = Field(..., min_length=1, max_length=64)
    target_asset_id: int | None = Field(default=None, gt=0)
    target_value: str | None = Field(default=None, max_length=1000)
    provider_name: str | None = Field(default=None, min_length=1, max_length=64)
    provider_tenant_or_environment: str | None = Field(
        default=None,
        min_length=1,
        max_length=255,
    )
    external_machine_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=255,
    )
    identity_mapping_id: int | None = Field(default=None, gt=0)
    identity_version: int | None = Field(default=None, ge=1)
    requested_by: str = Field(..., min_length=1)
    approved_by: str = Field(..., min_length=1)
    approved_at: datetime
    dry_run: bool = True
    execution_attempt_id: str = Field(..., min_length=1, max_length=255)
    request_correlation_id: str = Field(..., min_length=1, max_length=255)
    timeout_seconds: int = Field(..., gt=0)

    model_config = ConfigDict(extra="forbid")


class ProviderResult(BaseModel):
    success: bool
    provider_name: str = Field(..., min_length=1)
    provider_type: str = Field(..., min_length=1)
    provider_correlation_id: str | None = None
    provider_status: str | None = None
    message: str | None = None
    error_code: ProviderErrorCode | None = None
    error: str | None = None
    started_at: datetime
    completed_at: datetime | None = None
    dry_run: bool
    retryable: bool = False
    outcome_known: bool = True

    model_config = ConfigDict(extra="forbid")
