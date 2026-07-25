from sqlalchemy import Column, Integer, String, DateTime
from sqlalchemy.sql import func

from app.database.database import Base


class SecurityLog(Base):
    __tablename__ = "security_logs"

    id = Column(Integer, primary_key=True, index=True)

    hostname = Column(String, nullable=False)

    ip_address = Column(String, nullable=False)

    log_type = Column(String, nullable=False)

    severity = Column(String, nullable=False)

    message = Column(String, nullable=False)

    source = Column(String, nullable=False)

    timestamp = Column(
        DateTime(timezone=True),
        server_default=func.now()
    )