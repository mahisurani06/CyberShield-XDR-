from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ProviderIdentityCreate(BaseModel):
    asset_id: int
    provider_name: str = Field(..., min_length=1, max_length=64)
    tenant_or_environment: str = Field(..., min_length=1, max_length=255)
    external_machine_id: str = Field(..., min_length=1, max_length=255)
    identity_type: str = Field(..., min_length=1, max_length=64)
    created_by: str = Field(..., min_length=1, max_length=255)
    updated_by: str = Field(..., min_length=1, max_length=255)
    identity_version: int = Field(default=1, ge=1)

    @field_validator(
        "provider_name",
        "tenant_or_environment",
        "external_machine_id",
        "identity_type",
        "created_by",
        "updated_by",
    )
    @classmethod
    def validate_nonempty_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("identity fields must not be empty")
        return normalized


class ProviderIdentityResponse(BaseModel):
    id: int
    asset_id: int
    provider_name: str
    tenant_or_environment: str
    external_machine_id: str
    identity_type: str
    state: str
    verification_status: str
    verified_at: datetime | None = None
    last_reconciled_at: datetime | None = None
    revoked_at: datetime | None = None
    revoked_reason: str | None = None
    created_by: str
    updated_by: str
    identity_version: int
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)
