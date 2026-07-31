from sqlalchemy import Column, Integer, String

from app.database.database import Base


class MitreMapping(Base):
    __tablename__ = "mitre_mappings"

    id = Column(Integer, primary_key=True, index=True)

    detection_name = Column(String, nullable=False)

    tactic = Column(String, nullable=False)

    technique_id = Column(String, nullable=False)

    technique_name = Column(String, nullable=False)