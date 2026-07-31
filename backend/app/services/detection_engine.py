from app.services.detection_rules import DETECTION_RULES
from sqlalchemy.orm import Session

from app.models.alert import Alert
from app.models.security_log import SecurityLog
from app.models.incident import Incident
from app.services.threat_service import lookup_ip
from app.services.mitre_service import get_mitre_mapping

def create_alert(
    db: Session,
    title: str,
    description: str,
    severity: str
):

    # get mitre details
    mapping = get_mitre_mapping(db, title)

    # check threat intel
    threat = lookup_ip(db, "192.168.1.10")

    if threat:
        print("Threat Found:", threat.risk_level)
    else:
        print("Threat Not Found")

    # find open incident
    incident = db.query(Incident).filter(
        Incident.title == title,
        Incident.status != "Resolved"
    ).first()

    print("Alert Title:", repr(title))

    if mapping:
        print("MITRE Found:", mapping.technique_id)
    else:
        print("MITRE Mapping Not Found")

    alert = Alert(
        title=title,
        description=description,
        severity=severity,
        status="New",
        asset_id=1,

        # link incident if found
        incident_id=incident.id if incident else None,

        # mitre details
        mitre_tactic=mapping.tactic if mapping else None,
        mitre_technique_id=mapping.technique_id if mapping else None,
        mitre_technique_name=mapping.technique_name if mapping else None
    )

    db.add(alert)
    db.commit()


def analyze_log(
    db: Session,
    log: SecurityLog
):

    message = log.message.lower()

    for rule in DETECTION_RULES:

        # keyword rule
        if "keywords" in rule:

            for keyword in rule["keywords"]:

                if keyword.lower() in message:

                    create_alert(
                        db,
                        rule["title"],
                        log.message,
                        rule["severity"]
                    )

                    return

        # severity rule
        if "severity_match" in rule:

            if log.severity == rule["severity_match"]:

                create_alert(
                    db,
                    rule["title"],
                    log.message,
                    rule["severity"]
                )

                return