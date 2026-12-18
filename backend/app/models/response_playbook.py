from sqlalchemy import Column, Integer, String, DateTime
from sqlalchemy.sql import func

from app.database.database import Base


class ResponsePlaybook(Base):
    __tablename__ = "response_playbooks"

    id = Column(Integer, primary_key=True, index=True)

    incident_type = Column(String, nullable=False)

    recommended_action = Column(String, nullable=False)

    priority = Column(String, nullable=False)

    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now()
    )