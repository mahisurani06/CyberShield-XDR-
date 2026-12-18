from sqlalchemy.orm import Session

from app.models.alert import Alert
from app.models.incident import Incident
from app.models.security_log import SecurityLog


def get_live_dashboard(db: Session):

    alerts = (
        db.query(Alert)
        .order_by(Alert.id.desc())
        .limit(10)
        .all()
    )

    incidents = (
        db.query(Incident)
        .order_by(Incident.id.desc())
        .limit(10)
        .all()
    )

    logs = (
        db.query(SecurityLog)
        .order_by(SecurityLog.id.desc())
        .limit(10)
        .all()
    )

    return {
        "alerts": alerts,
        "incidents": incidents,
        "logs": logs
    }