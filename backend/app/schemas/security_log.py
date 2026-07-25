from pydantic import BaseModel


class SecurityLogCreate(BaseModel):
    hostname: str
    ip_address: str
    log_type: str
    severity: str
    message: str
    source: str


class SecurityLogResponse(SecurityLogCreate):
    id: int

    class Config:
        from_attributes = True