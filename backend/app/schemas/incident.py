from pydantic import BaseModel
from pydantic import Field
from datetime import datetime


class IncidentCreate(BaseModel):
    title: str
    description: str
    severity: str
    asset_id: int
    assigned_to: str


class IncidentUpdate(BaseModel):
    title: str
    description: str
    severity: str
    status: str
    assigned_to: str


class IncidentResolve(BaseModel):
    reason: str = Field(..., max_length=1000)


class IncidentResponse(BaseModel):
    id: int
    title: str
    description: str
    severity: str
    status: str
    asset_id: int
    assigned_to: str
    recommended_action: str | None = None
    resolved_at: datetime | None = None
    resolved_by: str | None = None
    resolution_reason: str | None = None

    class Config:
        from_attributes = True