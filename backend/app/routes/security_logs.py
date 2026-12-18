from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
import asyncio

from app.services.websocket_manager import manager
from app.database.database import get_db
from app.auth.oauth2 import get_current_user
from app.models.user import User
from app.models.alert import Alert 
from app.services.detection_engine import analyze_log
from app.services.correlation_engine import correlate_failed_logins

from app.models.security_log import SecurityLog
from app.schemas.security_log import (
    SecurityLogCreate,
    SecurityLogResponse
)

router = APIRouter(
    prefix="/logs",
    tags=["Security Logs"]
)


@router.post(
    "/ingest",
    response_model=SecurityLogResponse
)
def ingest_log(
    log: SecurityLogCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):

    new_log = SecurityLog(
        hostname=log.hostname,
        ip_address=log.ip_address,
        log_type=log.log_type,
        severity=log.severity,
        message=log.message,
        source=log.source
    )

    db.add(new_log)
    db.commit()
    db.refresh(new_log)

    asyncio.run(
      manager.broadcast(
        {
            "type": "log",
            "hostname": new_log.hostname,
            "ip_address": new_log.ip_address,
            "severity": new_log.severity,
            "message": new_log.message
        }
    ) 
)

    # Detection Engine
    analyze_log(db, new_log)

    # Correlation Engine
    correlate_failed_logins(db, new_log.ip_address)
    return new_log

@router.get("/", response_model=list[SecurityLogResponse])
def get_logs(
    severity: str | None = Query(None),
    hostname: str | None = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    query = db.query(SecurityLog)

    if severity:
        query = query.filter(SecurityLog.severity == severity)

    if hostname:
        query = query.filter(SecurityLog.hostname == hostname)

    return query.all()