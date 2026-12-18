from pydantic import BaseModel


class AlertCreate(BaseModel):
    title: str
    description: str
    severity: str
    asset_id: int


class AlertUpdate(BaseModel):
    title: str
    description: str
    severity: str
    status: str


class AlertResponse(BaseModel):
    id: int
    title: str
    description: str
    severity: str
    status: str
    asset_id: int
    incident_id: int | None = None
    rule_id: str | None = None
    detection_category: str | None = None

    # MITRE details
    mitre_tactic: str | None = None
    mitre_technique_id: str | None = None
    mitre_technique_name: str | None = None

    # Threat Intelligence
    threat_level: str | None = None
    threat_source: str | None = None
    threat_description: str | None = None

    class Config:
        from_attributes = True