from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database.database import get_db

from app.services.analytics_service import (
    get_dashboard_summary,
    get_security_trends
)


router = APIRouter(
    prefix="/analytics",
    tags=["Analytics"]
)


# =========================================================
# DASHBOARD SUMMARY
# =========================================================

@router.get("/summary")
def dashboard_summary(
    db: Session = Depends(get_db)
):
    return get_dashboard_summary(db)


# =========================================================
# SECURITY TRENDS
# =========================================================

@router.get("/trends")
def security_trends(
    db: Session = Depends(get_db)
):
    return get_security_trends(db)