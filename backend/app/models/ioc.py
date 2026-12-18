from sqlalchemy import Column, Integer, String, Text, DateTime
from sqlalchemy.sql import func

from app.database.database import Base


class IOC(Base):
    __tablename__ = "iocs"

    id = Column(Integer, primary_key=True, index=True)

    indicator = Column(String, unique=True, nullable=False)

    indicator_type = Column(String, nullable=False)

    risk_level = Column(String, nullable=False)

    risk_score = Column(Integer, nullable=False)

    source = Column(String, nullable=True)

    description = Column(Text, nullable=True)

    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now()
    )