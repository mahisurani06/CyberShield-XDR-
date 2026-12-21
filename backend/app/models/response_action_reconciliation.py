from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
    text,
)
from sqlalchemy.orm import relationship

from app.database.database import Base


class ResponseActionReconciliation(Base):
    __tablename__ = "response_action_reconciliations"
    __table_args__ = (
        CheckConstraint(
            "decision IN "
            "('CONFIRMED_SUCCEEDED', 'CONFIRMED_NO_EFFECT', 'UNRESOLVED')",
            name="ck_response_action_reconciliations_decision",
        ),
        CheckConstraint(
            "supersedes_reconciliation_id IS NULL "
            "OR supersedes_reconciliation_id < id",
            name="ck_response_action_reconciliations_predecessor_older",
        ),
        UniqueConstraint(
            "id",
            "response_action_id",
            name="uq_response_action_reconciliations_id_action",
        ),
        ForeignKeyConstraint(
            ["supersedes_reconciliation_id", "response_action_id"],
            [
                "response_action_reconciliations.id",
                "response_action_reconciliations.response_action_id",
            ],
            name=(
                "fk_response_action_reconciliations_supersedes_same_action"
            ),
        ),
        Index(
            "uq_response_action_reconciliations_root",
            "response_action_id",
            unique=True,
            postgresql_where=text("supersedes_reconciliation_id IS NULL"),
            sqlite_where=text("supersedes_reconciliation_id IS NULL"),
        ),
        Index(
            "uq_response_action_reconciliations_supersedes",
            "supersedes_reconciliation_id",
            unique=True,
            postgresql_where=text(
                "supersedes_reconciliation_id IS NOT NULL"
            ),
            sqlite_where=text(
                "supersedes_reconciliation_id IS NOT NULL"
            ),
        ),
        Index(
            "uq_response_action_reconciliations_submission_key",
            "submission_key",
            unique=True,
        ),
    )

    id = Column(Integer, primary_key=True)
    response_action_id = Column(
        Integer,
        ForeignKey("response_actions.id"),
        nullable=False,
        index=True,
    )
    supersedes_reconciliation_id = Column(
        Integer,
        nullable=True,
    )
    response_action_execution_id = Column(
        Integer,
        ForeignKey("response_action_executions.id"),
        nullable=True,
        index=True,
    )
    execution_attempt_id = Column(String(255), nullable=True)
    attempt_number = Column(Integer, nullable=True)
    administrator_id = Column(
        Integer,
        ForeignKey("users.id"),
        nullable=False,
        index=True,
    )
    administrator_email = Column(String(255), nullable=False)
    administrator_full_name = Column(String(255), nullable=False)
    administrator_role = Column(String(32), nullable=False)
    decision = Column(String(32), nullable=False)
    submission_key = Column(String(36), nullable=False)
    reason = Column(Text, nullable=False)
    evidence_type = Column(String(64), nullable=False)
    evidence_reference = Column(String(1000), nullable=True)
    evidence_details = Column(Text, nullable=True)
    reconciled_at = Column(
        DateTime,
        nullable=False,
        default=datetime.utcnow,
    )
    prior_action_status = Column(String(32), nullable=False)
    prior_execution_status = Column(String(32), nullable=True)
    prior_outcome_known = Column(Boolean, nullable=True)
    prior_retryable = Column(Boolean, nullable=True)

    response_action = relationship("ResponseAction")
    execution_attempt = relationship("ResponseActionExecution")
    administrator = relationship("User")
    supersedes_reconciliation = relationship(
        "ResponseActionReconciliation",
        remote_side=[id, response_action_id],
        foreign_keys=[
            supersedes_reconciliation_id,
            response_action_id,
        ],
        viewonly=True,
    )


@event.listens_for(ResponseActionReconciliation, "before_update")
def _prevent_reconciliation_update(_mapper, _connection, _target) -> None:
    raise ValueError("Response reconciliation history is append-only")


@event.listens_for(ResponseActionReconciliation, "before_delete")
def _prevent_reconciliation_delete(_mapper, _connection, _target) -> None:
    raise ValueError("Response reconciliation history is append-only")
