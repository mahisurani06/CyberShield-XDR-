from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import relationship
from app.database.database import Base


class ProviderIdentity(Base):
    __tablename__ = "provider_identities"
    __table_args__ = (
        UniqueConstraint(
            "provider_name",
            "tenant_or_environment",
            "external_machine_id",
            name="uq_provider_identity_external",
        ),
        CheckConstraint(
            "state IN ('ACTIVE', 'STALE', 'REVOKED')",
            name="ck_provider_identity_state",
        ),
        CheckConstraint(
            "verification_status IN ('UNVERIFIED', 'VERIFIED')",
            name="ck_provider_identity_verification",
        ),
        Index(
            "uq_active_mde_identity_per_asset_tenant",
            "asset_id",
            "tenant_or_environment",
            unique=True,
            postgresql_where=text(
                "provider_name = 'mde' AND state = 'ACTIVE'"
            ),
            sqlite_where=text(
                "provider_name = 'mde' AND state = 'ACTIVE'"
            ),
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    asset_id = Column(
        Integer,
        ForeignKey("assets.id"),
        nullable=False,
        index=True,
    )
    provider_name = Column(String(64), nullable=False, index=True)
    tenant_or_environment = Column(String(255), nullable=False)
    external_machine_id = Column(String(255), nullable=False)
    identity_type = Column(String(64), nullable=False)
    state = Column(String(32), nullable=False, default="ACTIVE")
    verification_status = Column(
        String(32),
        nullable=False,
        default="UNVERIFIED",
    )
    verified_at = Column(DateTime, nullable=True)
    last_reconciled_at = Column(DateTime, nullable=True)
    revoked_at = Column(DateTime, nullable=True)
    revoked_reason = Column(String(1000), nullable=True)
    created_by = Column(String(255), nullable=False)
    updated_by = Column(String(255), nullable=False)
    identity_version = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(
        DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )

    asset = relationship("Asset", back_populates="provider_identities")
