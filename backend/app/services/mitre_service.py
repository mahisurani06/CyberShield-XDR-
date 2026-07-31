from sqlalchemy.orm import Session

from app.models.mitre_mapping import MitreMapping


def seed_mitre_mappings(db: Session):

    mappings = [

        {
            "detection_name": "Suspicious PowerShell Activity",
            "tactic": "Execution",
            "technique_id": "T1059.001",
            "technique_name": "PowerShell"
        },

        {
            "detection_name": "Brute Force Attack",
            "tactic": "Credential Access",
            "technique_id": "T1110",
            "technique_name": "Brute Force"
        },

        {
            "detection_name": "High Severity Security Event",
            "tactic": "Impact",
            "technique_id": "T1486",
            "technique_name": "Data Encrypted for Impact"
        }

    ]

    for mapping in mappings:

        existing = db.query(MitreMapping).filter(
            MitreMapping.detection_name == mapping["detection_name"]
        ).first()

        if existing:
            continue

        db.add(MitreMapping(**mapping))

    db.commit()


# get mapping using alert title
def get_mitre_mapping(
    db: Session,
    detection_name: str
):

    return db.query(MitreMapping).filter(
        MitreMapping.detection_name == detection_name
    ).first()


# get all mappings
def get_all_mappings(
    db: Session
):

    return db.query(MitreMapping).all()


# get mapping using technique id
def get_mapping_by_technique(
    db: Session,
    technique_id: str
):

    return db.query(MitreMapping).filter(
        MitreMapping.technique_id == technique_id
    ).first()