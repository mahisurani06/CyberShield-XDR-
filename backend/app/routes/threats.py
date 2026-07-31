from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database.database import get_db

from app.services.threat_service import (
    seed_threat_intelligence,
    get_all_threats,
    lookup_ip
)

router = APIRouter(
    prefix="/threats",
    tags=["Threat Intelligence"]
)


# seed sample data
@router.post("/seed")
def seed_threats(
    db: Session = Depends(get_db)
):

    seed_threat_intelligence(db)

    return {
        "message": "Threat Intelligence seeded successfully."
    }


# get all threat records
@router.get("/")
def get_threats(
    db: Session = Depends(get_db)
):

    return get_all_threats(db)


# search by ip
@router.get("/{ip}")
def get_threat(
    ip: str,
    db: Session = Depends(get_db)
):

    result = lookup_ip(db, ip)

    if result:
        return result

    return {
        "message": "Threat not found."
    }