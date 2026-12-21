from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)


class ReconciliationDecision(StrEnum):
    CONFIRMED_SUCCEEDED = "CONFIRMED_SUCCEEDED"
    CONFIRMED_NO_EFFECT = "CONFIRMED_NO_EFFECT"
    UNRESOLVED = "UNRESOLVED"


class ResponseActionReconciliationCreate(BaseModel):
    decision: ReconciliationDecision
    submission_key: UUID
    expected_previous_reconciliation_id: int | None = Field(
        default=None,
        gt=0,
    )
    reason: str = Field(..., min_length=1, max_length=2000)
    evidence_type: str = Field(..., min_length=1, max_length=64)
    evidence_reference: str | None = Field(default=None, max_length=1000)
    evidence_details: str | None = Field(default=None, max_length=4000)

    @field_validator("reason", "evidence_type")
    @classmethod
    def validate_required_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Value must not be empty")
        return normalized

    @field_validator("evidence_reference", "evidence_details")
    @classmethod
    def validate_optional_evidence(
        cls,
        value: str | None,
    ) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("Evidence must not be empty when provided")
        return normalized

    @model_validator(mode="after")
    def require_evidence(self) -> "ResponseActionReconciliationCreate":
        if not self.evidence_reference and not self.evidence_details:
            raise ValueError(
                "Provide an evidence reference or evidence details"
            )
        return self

    model_config = ConfigDict(extra="forbid")


class ResponseActionReconciliationResponse(BaseModel):
    id: int
    response_action_id: int
    supersedes_reconciliation_id: int | None
    response_action_execution_id: int | None
    execution_attempt_id: str | None
    attempt_number: int | None
    administrator_id: int
    administrator_email: str
    administrator_full_name: str
    administrator_role: str
    decision: ReconciliationDecision
    submission_key: UUID
    reason: str
    evidence_type: str
    evidence_reference: str | None
    evidence_details: str | None
    reconciled_at: datetime
    prior_action_status: str
    prior_execution_status: str | None
    prior_outcome_known: bool | None
    prior_retryable: bool | None

    model_config = ConfigDict(from_attributes=True)
