from datetime import datetime

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)

from app.database.database import Base


class ResponseActionExecution(Base):
    __tablename__ = "response_action_executions"
    __table_args__ = (
        Index(
            "ix_response_action_executions_recovery",
            "status",
            "lease_expires_at",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    response_action_id = Column(
        Integer,
        ForeignKey("response_actions.id"),
        nullable=False,
        index=True,
    )
    attempt_number = Column(Integer, nullable=False)
    execution_attempt_id = Column(String(255), unique=True, nullable=False)
    worker_id = Column(String(255), nullable=False)
    status = Column(String(32), nullable=False)
    provider_name = Column(String(64), nullable=True)
    provider_type = Column(String(64), nullable=True)
    claimed_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    lease_expires_at = Column(DateTime, nullable=False)
    last_heartbeat_at = Column(DateTime, nullable=False)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    provider_correlation_id = Column(String(255), nullable=True)
    outcome_known = Column(Boolean, nullable=False, default=False)
    retryable = Column(Boolean, nullable=False, default=False)
    result = Column(Text, nullable=True)
    error_code = Column(String(64), nullable=True)
    error_message = Column(String(1000), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
