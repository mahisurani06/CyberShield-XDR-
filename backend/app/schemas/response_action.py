from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


ALLOWED_ACTION_TYPES = {
    "ESCALATE",
    "COLLECT_EVIDENCE_REQUEST",
    "REQUEST_ISOLATION",
    "REQUEST_IP_BLOCK",
}


class ResponseActionCreate(BaseModel):
    action_type: str = Field(..., max_length=64)
    target_asset_id: int | None = None
    target_value: str | None = Field(default=None, max_length=1000)
    idempotency_key: str = Field(..., max_length=255)

    @field_validator("action_type")
    @classmethod
    def validate_action_type(cls, value: str) -> str:
        normalized = value.strip().upper()
        if normalized not in ALLOWED_ACTION_TYPES:
            raise ValueError("Unsupported response action type")
        return normalized

    @field_validator("target_value")
    @classmethod
    def validate_target_value(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("target_value must not be empty")
        return normalized

    @field_validator("idempotency_key")
    @classmethod
    def validate_idempotency_key(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("idempotency_key must not be empty")
        return normalized


class ResponseActionReject(BaseModel):
    reason: str = Field(..., max_length=1000)

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("reason must not be empty")
        return normalized


class ResponseActionResponse(BaseModel):
    id: int
    incident_id: int
    action_type: str
    status: str
    requested_by: str
    approved_by: str | None = None
    approved_at: datetime | None = None
    target_asset_id: int | None = None
    target_value: str | None = None
    idempotency_key: str
    requested_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    result: str | None = None
    error_message: str | None = None
    provider_name: str | None = None
    provider_tenant_or_environment: str | None = None
    external_machine_id: str | None = None
    identity_mapping_id: int | None = None
    identity_version: int | None = None

    model_config = ConfigDict(from_attributes=True)
