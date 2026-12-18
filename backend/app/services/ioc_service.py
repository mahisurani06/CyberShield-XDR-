from sqlalchemy.orm import Session

from app.models.ioc import IOC


def seed_iocs(db: Session):
 
    indicators = [

        {
            "indicator": "192.168.1.10",
            "indicator_type": "IP",
            "risk_level": "High",
            "risk_score": 90,
            "source": "AbuseIPDB",
            "description": "Known Brute Force IP"
        },

        {
            "indicator": "evil.com",
            "indicator_type": "Domain",
            "risk_level": "Critical",
            "risk_score": 100,
            "source": "VirusTotal",
            "description": "Known Phishing Domain"
        },

        {
            "indicator": "44d88612fea8a8f36de82e1278abb02f",
            "indicator_type": "Hash",
            "risk_level": "High",
            "risk_score": 95,
            "source": "MalwareBazaar",
            "description": "Malware Sample"
        },

        {
            "indicator": "attacker@gmail.com",
            "indicator_type": "Email",
            "risk_level": "Medium",
            "risk_score": 60,
            "source": "SpamHaus",
            "description": "Known Spam Sender"
        }

    ]

    for item in indicators:

        existing = db.query(IOC).filter(
            IOC.indicator == item["indicator"]
        ).first()

        if existing:
            continue

        db.add(IOC(**item))

    db.commit()


def lookup_ioc(db: Session, indicator: str):

    return db.query(IOC).filter(
        IOC.indicator == indicator
    ).first()


def get_all_iocs(db: Session):

    return db.query(IOC).all()