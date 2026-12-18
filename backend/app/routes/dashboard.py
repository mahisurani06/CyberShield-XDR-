from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database.database import get_db
from app.auth.oauth2 import get_current_user
from app.models.user import User
from app.services.dashboard_service import get_threat_summary
from app.models.ioc import IOC
from app.services.live_dashboard_service import get_live_dashboard

router = APIRouter(
    prefix="/dashboard",
    tags=["Dashboard"]
)

from app.models.asset import Asset
from app.models.alert import Alert
from app.models.incident import Incident


@router.get("/summary")
def dashboard_summary(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    total_assets = db.query(Asset).count()

    online_assets = db.query(Asset).filter(
        Asset.status == "Online"
    ).count()

    offline_assets = db.query(Asset).filter(
        Asset.status == "Offline"
    ).count()

    total_alerts = db.query(Alert).count()

    new_alerts = db.query(Alert).filter(
        Alert.status == "New"
    ).count()

    investigating_alerts = db.query(Alert).filter(
        Alert.status == "Investigating"
    ).count()

    resolved_alerts = db.query(Alert).filter(
        Alert.status == "Resolved"
    ).count()

    total_incidents = db.query(Incident).count()

    open_incidents = db.query(Incident).filter(
        Incident.status == "Open"
    ).count()

    in_progress_incidents = db.query(Incident).filter(
        Incident.status == "In Progress"
    ).count()

    resolved_incidents = db.query(Incident).filter(
        Incident.status == "Resolved"
    ).count()

    return {
        "assets": {
            "total": total_assets,
            "online": online_assets,
            "offline": offline_assets
        },
        "alerts": {
            "total": total_alerts,
            "new": new_alerts,
            "investigating": investigating_alerts,
            "resolved": resolved_alerts
        },
        "incidents": {
            "total": total_incidents,
            "open": open_incidents,
            "in_progress": in_progress_incidents,
            "resolved": resolved_incidents
        }
    }

@router.get("/severity")
def alert_severity_summary(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    high = db.query(Alert).filter(Alert.severity == "High").count()

    medium = db.query(Alert).filter(Alert.severity == "Medium").count()

    low = db.query(Alert).filter(Alert.severity == "Low").count()

    return {
        "high": high,
        "medium": medium,
        "low": low
    }


@router.get("/incidents/status")
def incident_status_summary(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    open_count = db.query(Incident).filter(
        Incident.status == "Open"
    ).count()

    in_progress = db.query(Incident).filter(
        Incident.status == "In Progress"
    ).count()

    resolved = db.query(Incident).filter(
        Incident.status == "Resolved"
    ).count()

    return {
        "open": open_count,
        "in_progress": in_progress,
        "resolved": resolved
    }

@router.get("/assets/status")
def asset_status_summary(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    online = db.query(Asset).filter(
        Asset.status == "Online"
    ).count()

    offline = db.query(Asset).filter(
        Asset.status == "Offline"
    ).count()

    return {
        "online": online,
        "offline": offline
    }

@router.get("/threats")
def threat_summary(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):

    return get_threat_summary(db)

@router.get("/iocs")
def ioc_summary(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    total = db.query(IOC).count()

    ip = db.query(IOC).filter(
        IOC.indicator_type == "IP"
    ).count()

    domain = db.query(IOC).filter(
        IOC.indicator_type == "Domain"
    ).count()

    file_hash = db.query(IOC).filter(
        IOC.indicator_type == "Hash"
    ).count()

    email = db.query(IOC).filter(
        IOC.indicator_type == "Email"
    ).count()

    return {
        "total": total,
        "ip": ip,
        "domain": domain,
        "hash": file_hash,
        "email": email
    }

@router.get("/iocs/top")
def top_iocs(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    top = (
        db.query(IOC)
        .order_by(IOC.risk_score.desc())
        .limit(5)
        .all()
    )

    return [
        {
            "indicator": ioc.indicator,
            "type": ioc.indicator_type,
            "risk_level": ioc.risk_level,
            "risk_score": ioc.risk_score,
            "source": ioc.source
        }
        for ioc in top
    ]

@router.get("/live")
def live_dashboard(db: Session = Depends(get_db)):
    return get_live_dashboard(db)