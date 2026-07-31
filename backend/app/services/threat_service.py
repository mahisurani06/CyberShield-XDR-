from sqlalchemy.orm import Session

from app.models.threat_lookup import ThreatLookup


def seed_threat_intelligence(db: Session):

    indicators = [

        {
            "ip_address": "192.168.1.10",
            "indicator_type": "IP",
            "risk_level": "High",
            "risk_score": 90,
            "source": "AbuseIPDB",
            "description": "Known Brute Force IP",
            "user_email": "system"
        },

        {
            "ip_address": "8.8.8.8",
            "indicator_type": "IP",
            "risk_level": "Low",
            "risk_score": 5,
            "source": "Google",
            "description": "Trusted Public DNS",
            "user_email": "system"
        }

    ]

    for item in indicators:

        existing = db.query(ThreatLookup).filter(
            ThreatLookup.ip_address == item["ip_address"]
        ).first()

        if existing:
            continue

        db.add(ThreatLookup(**item))

    db.commit()


def lookup_ip(db: Session, ip: str):

    return db.query(ThreatLookup).filter(
        ThreatLookup.ip_address == ip
    ).first()


def get_all_threats(db: Session):

    return db.query(ThreatLookup).all()