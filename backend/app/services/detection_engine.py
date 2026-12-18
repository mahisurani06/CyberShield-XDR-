from sqlalchemy.orm import Session
import asyncio
from datetime import datetime, timedelta
from fastapi import HTTPException

from app.models.alert import Alert
from app.models.security_log import SecurityLog
from app.models.incident import Incident
from app.models.asset import Asset

from app.services.detection_rules import DETECTION_RULES
from app.services.mitre_service import get_mitre_mapping
from app.services.ioc_detector import extract_iocs
from app.services.ioc_service import lookup_ioc
from app.services.websocket_manager import manager
from app.core.config import CORRELATION_WINDOW_MINUTES


def _is_alert_compatible_with_incident(
    new_rule_id: str | None,
    new_title: str,
    candidate_alerts: list[Alert],
) -> bool:
    if not candidate_alerts:
        return new_rule_id is None

    if new_rule_id is None:
        return new_title == candidate_alerts[0].title

    return any(
        candidate_alert.rule_id == new_rule_id
        for candidate_alert in candidate_alerts
        if candidate_alert.rule_id is not None
    )


def _find_matching_incident(
    db: Session,
    title: str,
    asset_id: int,
    rule_id: str | None,
    incident_cutoff: datetime,
) -> Incident | None:
    candidates = db.query(Incident).filter(
        Incident.title == title,
        Incident.status != "Resolved",
        Incident.asset_id == asset_id,
        Incident.created_at >= incident_cutoff
    ).all()

    for candidate in sorted(
        candidates,
        key=lambda incident: (incident.created_at, incident.id),
        reverse=True
    ):
        candidate_alerts = db.query(Alert).filter(
            Alert.incident_id == candidate.id,
            Alert.created_at >= incident_cutoff
        ).all()

        if _is_alert_compatible_with_incident(
            rule_id,
            title,
            candidate_alerts
        ):
            return candidate

    return None


def create_alert(
    db: Session,
    title: str,
    description: str,
    severity: str,
    asset_id: int,
    rule_id: str | None = None,
    category: str | None = None
):
    # --------------------------------
    # MITRE Mapping
    # --------------------------------

    mapping = get_mitre_mapping(db, title)

    # --------------------------------
    # IOC Detection
    # --------------------------------

    detected_iocs = extract_iocs(description)

    print("Detected IOCs:", detected_iocs)

    threat = None

    for ioc_type, indicator in detected_iocs:

        print(
            f"Detected IOC: {ioc_type} -> {indicator}"
        )

        threat = lookup_ioc(db, indicator)

        if threat:

            print(
                f"IOC Match: {indicator} "
                f"({threat.risk_level})"
            )

            break

    # --------------------------------
    # Find Existing Incident
    # --------------------------------

    incident_cutoff = datetime.utcnow() - timedelta(
        minutes=CORRELATION_WINDOW_MINUTES
    )

    incident = _find_matching_incident(
        db,
        title,
        asset_id,
        rule_id,
        incident_cutoff
    )

    # --------------------------------
    # Detection Information
    # --------------------------------

    print(
        "Detection Rule:",
        rule_id
    )

    print(
        "Detection Category:",
        category
    )

    print(
        "Alert Title:",
        repr(title)
    )

    if mapping:

        print(
            "MITRE Found:",
            mapping.technique_id
        )

    else:

        print(
            "MITRE Mapping Not Found"
        )

    # --------------------------------
    # Create Alert
    # --------------------------------

    alert = Alert(
        title=title,
        description=description,
        severity=severity,
        status="New",
        asset_id=asset_id,

        incident_id=(
            incident.id
            if incident
            else None
        ),

        rule_id=rule_id,

        detection_category=category,

        mitre_tactic=(
            mapping.tactic
            if mapping
            else None
        ),

        mitre_technique_id=(
            mapping.technique_id
            if mapping
            else None
        ),

        mitre_technique_name=(
            mapping.technique_name
            if mapping
            else None
        ),

        threat_level=(
            threat.risk_level
            if threat
            else None
        ),

        threat_source=(
            threat.source
            if threat
            else None
        ),

        threat_description=(
            threat.description
            if threat
            else None
        )
    )

    db.add(alert)

    db.commit()

    db.refresh(alert)

    # --------------------------------
    # Automatic Incident Creation
    # --------------------------------

    if severity in ["High", "Critical"] and incident is None:

        new_incident = Incident(
            title=title,
            description=description,
            severity=severity,
            status="Open",
            asset_id=asset_id,
            assigned_to="SOC Analyst"
        )

        db.add(new_incident)

        db.commit()

        db.refresh(new_incident)

        incident = new_incident

        print(
            "Automatic Incident Created:",
            incident.id
        )

        # --------------------------------
        # Link Alert to New Incident
        # --------------------------------

        alert.incident_id = incident.id

        db.commit()

        db.refresh(alert)

        print(
            "Alert linked to Incident:",
            incident.id
        )

        # --------------------------------
        # Broadcast Incident
        # --------------------------------

        asyncio.run(
            manager.broadcast(
                {
                    "type": "incident",
                    "id": incident.id,
                    "title": incident.title,
                    "description": incident.description,
                    "severity": incident.severity,
                    "status": incident.status,
                    "asset_id": incident.asset_id,
                    "assigned_to": incident.assigned_to,
                    "recommended_action": (
                        incident.recommended_action
                    )
                }
            )
        )

    # --------------------------------
    # Broadcast Alert
    # --------------------------------

    asyncio.run(
        manager.broadcast(
            {
                "type": "alert",
                "id": alert.id,
                "title": alert.title,
                "severity": alert.severity,
                "status": alert.status,
                "rule_id": rule_id,
                "category": category,
                "mitre_technique_id": (
                    alert.mitre_technique_id
                ),
                "mitre_technique_name": (
                    alert.mitre_technique_name
                )
            }
        )
    )

    print(
        f"Alert created successfully: "
        f"ID={alert.id}, "
        f"Rule={rule_id}"
    )


def analyze_log(
    db: Session,
    log: SecurityLog
):

    message = log.message.lower()

    print(
        "\n========== DETECTION ENGINE =========="
    )

    print(
        "Analyzing log:",
        log.message
    )

    # --------------------------------
    # Evaluate Detection Rules
    # --------------------------------

    for rule in DETECTION_RULES:

        rule_id = rule.get(
            "rule_id"
        )

        title = rule.get(
            "title"
        )

        severity = rule.get(
            "severity"
        )

        category = rule.get(
            "category"
        )

        # --------------------------------
        # Keyword-based Detection
        # --------------------------------

        if "keywords" in rule:

            for keyword in rule["keywords"]:

                if keyword.lower() in message:

                    print(
                        "Detection matched!"
                    )

                    print(
                        "Rule ID:",
                        rule_id
                    )

                    print(
                        "Rule:",
                        title
                    )

                    print(
                        "Keyword:",
                        keyword
                    )

                    asset = db.query(Asset).filter(
                        Asset.ip_address == log.ip_address
                    ).first()

                    if asset is None:
                        raise HTTPException(
                            status_code=404,
                            detail="Asset not found"
                        )

                    create_alert(
                        db,
                        title,
                        log.message,
                        severity,
                        asset.id,
                        rule_id,
                        category
                    )

                    return

        # --------------------------------
        # Severity-based Detection
        # --------------------------------

        if "severity_match" in rule:

            if (
                log.severity
                == rule["severity_match"]
            ):

                print(
                    "Detection matched!"
                )

                print(
                    "Rule ID:",
                    rule_id
                )

                print(
                    "Rule:",
                    title
                )

                asset = db.query(Asset).filter(
                    Asset.ip_address == log.ip_address
                ).first()

                if asset is None:
                    raise HTTPException(
                        status_code=404,
                        detail="Asset not found"
                    )

                create_alert(
                    db,
                    title,
                    log.message,
                    severity,
                    asset.id,
                    rule_id,
                    category
                )

                return

    print(
        "No detection rule matched."
    )

    print(
        "======================================\n"
    )