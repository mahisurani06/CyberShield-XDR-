from sqlalchemy import Column, Integer, String, ForeignKey, DateTime
from sqlalchemy.orm import relationship
from datetime import datetime

from app.database.database import Base


class Alert(Base):
    __tablename__ = "alerts"

    id = Column(Integer, primary_key=True, index=True)

    created_at = Column(
    DateTime,
    default=datetime.utcnow,
    nullable=False
)

    title = Column(String, nullable=False)

    description = Column(String, nullable=False)

    severity = Column(String, nullable=False)

    status = Column(String, default="New")

    asset_id = Column(Integer, ForeignKey("assets.id"))

    asset = relationship("Asset")

    incident_id = Column(
       Integer,
       ForeignKey("incidents.id"),
       nullable=True
   )

    incident = relationship("Incident")
 
    rule_id = Column(String, nullable=True)

    detection_category = Column(String, nullable=True)

    mitre_tactic = Column(String, nullable=True)

    mitre_technique_id = Column(String, nullable=True)

    mitre_technique_name = Column(String, nullable=True)

    threat_level = Column(String, nullable=True)

    threat_source = Column(String, nullable=True)

    threat_description = Column(String, nullable=True)