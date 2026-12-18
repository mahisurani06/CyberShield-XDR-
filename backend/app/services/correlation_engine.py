from sqlalchemy.orm import Session
from datetime import datetime, timedelta, timezone

from app.models.security_log import SecurityLog
from app.models.incident import Incident
from app.models.alert import Alert
from app.models.asset import Asset
from fastapi import HTTPException

from app.services.mitre_service import get_mitre_mapping
from app.services.playbook_service import get_playbook
from app.services.threat_service import lookup_ip
from app.services.websocket_manager import manager
from app.core.config import CORRELATION_WINDOW_MINUTES

def correlate_failed_logins(
    db: Session,
    ip_address: str
):
    """
    Detect brute-force attacks based on repeated failed login events.
    """

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(
        minutes=CORRELATION_WINDOW_MINUTES
    )
    incident_cutoff = cutoff.replace(tzinfo=None)

    failed_login_count = db.query(SecurityLog).filter(
        SecurityLog.ip_address == ip_address,
        SecurityLog.message.ilike("%failed login%"),
        SecurityLog.timestamp >= cutoff
    ).count()

    if failed_login_count >= 5:

        asset = db.query(Asset).filter(
            Asset.ip_address == ip_address
        ).first()

        if asset is None:
            raise HTTPException(
                status_code=404,
                detail="Asset not found"
            )

        # Get response playbook
        playbook = get_playbook(db, "Brute Force Attack")
        print("Playbook:", playbook)

        # Check if incident already exists
        existing = db.query(Incident).filter(
            Incident.title == "Brute Force Attack",
            Incident.status != "Resolved",
            Incident.asset_id == asset.id,
            Incident.created_at >= incident_cutoff
        ).first()

        if existing:
            incident = existing
        else:
            incident = Incident(
                title="Brute Force Attack",
                description=f"Detected {failed_login_count} failed login attempts from {ip_address}.",
                severity="High",
                status="Open",
                asset_id=asset.id,
                assigned_to="SOC Analyst",
                recommended_action=(
                    playbook.recommended_action
                    if playbook
                    else None
                )
            )

            db.add(incident)
            db.commit()
            db.refresh(incident)

            import asyncio

            asyncio.run(
                manager.broadcast(
                  {
                    "type": "incident",
                    "title": incident.title,
                    "severity": incident.severity,
                    "status": incident.status
        }
    )
)

            print("Incident ID:", incident.id)

        # MITRE Mapping
        mapping = get_mitre_mapping(db, "Brute Force Attack")
        print("MITRE:", mapping)

        # Threat Intelligence Lookup
        threat = lookup_ip(db, ip_address)

        if threat:
            print("Threat Found:", threat.risk_level)
        else:
            print("Threat Not Found")

        # Create Alert
        alert = Alert(
            title="Brute Force Attack",
            description=incident.description,
            severity="High",
            status="New",
            asset_id=asset.id,
            incident_id=incident.id,

            # MITRE
            mitre_tactic=mapping.tactic if mapping else None,
            mitre_technique_id=mapping.technique_id if mapping else None,
            mitre_technique_name=mapping.technique_name if mapping else None,

            # Threat Intelligence
            threat_level=threat.risk_level if threat else None,
            threat_source=threat.source if threat else None,
            threat_description=threat.description if threat else None
        )

        print("Creating Brute Force Alert...")
        db.add(alert)
        db.commit()
        print("Brute Force Alert Saved")