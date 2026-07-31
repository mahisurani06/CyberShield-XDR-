from sqlalchemy.orm import Session

from app.models.threat_lookup import ThreatLookup


# total threat records
def get_threat_summary(db: Session):

    total = db.query(ThreatLookup).count()

    high = db.query(ThreatLookup).filter(
        ThreatLookup.risk_level == "High"
    ).count()

    medium = db.query(ThreatLookup).filter(
        ThreatLookup.risk_level == "Medium"
    ).count()

    low = db.query(ThreatLookup).filter(
        ThreatLookup.risk_level == "Safe"
    ).count()

    return {
        "total": total,
        "high": high,
        "medium": medium,
        "low": low
    }