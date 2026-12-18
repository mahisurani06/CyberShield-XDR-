from datetime import datetime

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import relationship

from app.database.database import Base


class ResponseAction(Base):
    __tablename__ = "response_actions"

    id = Column(Integer, primary_key=True, index=True)

    incident_id = Column(
        Integer,
        ForeignKey("incidents.id"),
        nullable=False
    )

    action_type = Column(String, nullable=False)

    status = Column(String, nullable=False)

    requested_by = Column(String, nullable=False)

    approved_by = Column(String, nullable=True)

    approved_at = Column(DateTime, nullable=True)

    target_asset_id = Column(
        Integer,
        ForeignKey("assets.id"),
        nullable=True
    )

    target_value = Column(String, nullable=True)

    idempotency_key = Column(String, unique=True, nullable=False)

    requested_at = Column(
        DateTime,
        default=datetime.utcnow,
        nullable=False
    )

    started_at = Column(DateTime, nullable=True)

    completed_at = Column(DateTime, nullable=True)

    result = Column(String, nullable=True)

    error_message = Column(String, nullable=True)

    provider_name = Column(String(64), nullable=True)
    provider_tenant_or_environment = Column(String(255), nullable=True)
    external_machine_id = Column(String(255), nullable=True)
    identity_mapping_id = Column(
        Integer,
        ForeignKey("provider_identities.id"),
        nullable=True,
    )
    identity_version = Column(Integer, nullable=True)

    provider_identity = relationship("ProviderIdentity")
