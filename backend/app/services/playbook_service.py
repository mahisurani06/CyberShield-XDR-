from sqlalchemy.orm import Session

from app.models.response_playbook import ResponsePlaybook


def seed_playbooks(db: Session):

    playbooks = [

        {
            "incident_type": "Brute Force Attack",
            "recommended_action": "Block Source IP",
            "priority": "High"
        },

        {
            "incident_type": "Suspicious PowerShell Activity",
            "recommended_action": "Isolate Endpoint",
            "priority": "High"
        },

        {
            "incident_type": "High Severity Security Event",
            "recommended_action": "Escalate to SOC Analyst",
            "priority": "Critical"
        }

    ]

    for item in playbooks:

        existing = db.query(ResponsePlaybook).filter(
            ResponsePlaybook.incident_type == item["incident_type"]
        ).first()

        if existing:
            continue

        db.add(ResponsePlaybook(**item))

    db.commit()


def get_playbook(
    db: Session,
    incident_type: str
):

    return db.query(ResponsePlaybook).filter(
        ResponsePlaybook.incident_type == incident_type
    ).first()


def get_all_playbooks(db: Session):

    return db.query(ResponsePlaybook).all()