
from datetime import datetime, timedelta

from sqlalchemy.orm import Session
from sqlalchemy import func

from app.models.alert import Alert
from app.models.incident import Incident
from app.models.ioc import IOC


# =========================================================
# DASHBOARD SUMMARY
# =========================================================

def get_dashboard_summary(db: Session):

    total_alerts = db.query(Alert).count()

    high_alerts = db.query(Alert).filter(
        Alert.severity == "High"
    ).count()

    critical_alerts = db.query(Alert).filter(
        Alert.severity == "Critical"
    ).count()

    total_incidents = db.query(Incident).count()

    open_incidents = db.query(Incident).filter(
        Incident.status == "Open"
    ).count()

    resolved_incidents = db.query(Incident).filter(
        Incident.status == "Resolved"
    ).count()

    total_iocs = db.query(IOC).count()

    return {
        "total_alerts": total_alerts,
        "high_alerts": high_alerts,
        "critical_alerts": critical_alerts,
        "total_incidents": total_incidents,
        "open_incidents": open_incidents,
        "resolved_incidents": resolved_incidents,
        "total_iocs": total_iocs
    }


# =========================================================
# 7-DAY SECURITY TRENDS
# =========================================================

def get_security_trends(
    db: Session,
    days: int = 7
):

    # -----------------------------------------------------
    # Calculate starting date
    # -----------------------------------------------------

    end_date = datetime.utcnow()
    start_date = end_date - timedelta(days=days - 1)

    # -----------------------------------------------------
    # Get alert counts grouped by date
    # -----------------------------------------------------

    alert_results = (
        db.query(
            func.date(Alert.created_at).label("date"),
            func.count(Alert.id).label("count")
        )
        .filter(
            Alert.created_at >= start_date
        )
        .group_by(
            func.date(Alert.created_at)
        )
        .all()
    )

    # -----------------------------------------------------
    # Convert alert results into dictionary
    # -----------------------------------------------------

    alert_counts = {
        str(row.date): row.count
        for row in alert_results
    }

    # -----------------------------------------------------
    # Get incident counts grouped by date
    # -----------------------------------------------------

    incident_results = (
        db.query(
            func.date(Incident.created_at).label("date"),
            func.count(Incident.id).label("count")
        )
        .filter(
            Incident.created_at >= start_date
        )
        .group_by(
            func.date(Incident.created_at)
        )
        .all()
    )

    # -----------------------------------------------------
    # Convert incident results into dictionary
    # -----------------------------------------------------

    incident_counts = {
        str(row.date): row.count
        for row in incident_results
    }

    # -----------------------------------------------------
    # Build complete daily timeline
    # -----------------------------------------------------

    trends = []

    for i in range(days):

        current_date = (
            start_date + timedelta(days=i)
        ).date()

        date_string = str(current_date)

        trends.append({
            "date": date_string,
            "alerts": alert_counts.get(
                date_string,
                0
            ),
            "incidents": incident_counts.get(
                date_string,
                0
            )
        })

    return trends