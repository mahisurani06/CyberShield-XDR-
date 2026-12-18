from sqlalchemy.orm import Session

from app.models.ioc import IOC


def update_threat_feed(db: Session):
    """
    Simulates downloading a new threat feed.
    """

    feed = [
        {
            "indicator": "185.199.110.153",
            "indicator_type": "IP",
            "risk_level": "High",
            "risk_score": 88,
            "source": "Threat Feed",
            "description": "Known C2 Server"
        },
        {
            "indicator": "malicious-login.com",
            "indicator_type": "Domain",
            "risk_level": "Critical",
            "risk_score": 100,
            "source": "Threat Feed",
            "description": "Credential Phishing Domain"
        },
        {
            "indicator": "9c1185a5c5e9fc54612808977ee8f548",
            "indicator_type": "Hash",
            "risk_level": "High",
            "risk_score": 95,
            "source": "Threat Feed",
            "description": "Known Malware Hash"
        }
    ]

    added = 0

    for item in feed:

        exists = db.query(IOC).filter(
            IOC.indicator == item["indicator"]
        ).first()

        if not exists:

            db.add(
                IOC(
                    indicator=item["indicator"],
                    indicator_type=item["indicator_type"],
                    risk_level=item["risk_level"],
                    risk_score=item["risk_score"],
                    source=item["source"],
                    description=item["description"]
                )
            )

            added += 1

    db.commit()

    return added