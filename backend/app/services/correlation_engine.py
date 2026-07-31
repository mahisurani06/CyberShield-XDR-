from sqlalchemy.orm import Session

from app.models.security_log import SecurityLog
from app.models.incident import Incident
from app.models.alert import Alert
from app.services.mitre_service import get_mitre_mapping


def correlate_failed_logins(
    db: Session,
    ip_address: str
):
    """
    Detect brute-force attacks based on repeated failed login events.
    """

    failed_login_count = db.query(SecurityLog).filter(
        SecurityLog.ip_address == ip_address,
        SecurityLog.message.ilike("%failed login%")
    ).count()

    if failed_login_count >= 5:

        existing = db.query(Incident).filter(
            Incident.title == "Brute Force Attack",
            Incident.status != "Resolved"
        ).first()

        if existing:
            incident = existing
        else:
            incident = Incident(
                title="Brute Force Attack",
                description=f"Detected {failed_login_count} failed login attempts from {ip_address}.",
                severity="High",
                status="Open",
                asset_id=1,
                assigned_to="SOC Analyst"
            )

            db.add(incident)
            db.commit()
            db.refresh(incident)

        print("Incident ID:", incident.id)

        # get mitre mapping
        mapping = get_mitre_mapping(db, "Brute Force Attack")
        print("MITRE:", mapping)

        # create linked alert
        alert = Alert(
            title="Brute Force Attack",
            description=incident.description,
            severity="High",
            status="New",
            asset_id=1,
            incident_id=incident.id,

            mitre_tactic=mapping.tactic if mapping else None,
            mitre_technique_id=mapping.technique_id if mapping else None,
            mitre_technique_name=mapping.technique_name if mapping else None
        )

        print("Creating Brute Force Alert...")
        db.add(alert)
        db.commit()
        print("Brute Force Alert Saved")