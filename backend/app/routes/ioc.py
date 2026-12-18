from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database.database import get_db
from app.services.ioc_service import (
    seed_iocs,
    lookup_ioc,
    get_all_iocs
)

router = APIRouter(
    prefix="/ioc",
    tags=["IOC"]
)


@router.post("/seed")
def seed_ioc_data(
    db: Session = Depends(get_db)
):

    seed_iocs(db)

    return {
        "message": "IOC data seeded successfully."
    }


@router.get("/")
def all_iocs(
    db: Session = Depends(get_db)
):

    return get_all_iocs(db)


@router.get("/{indicator}")
def get_ioc(
    indicator: str,
    db: Session = Depends(get_db)
):

    ioc = lookup_ioc(db, indicator)

    if not ioc:
        return {
            "message": "IOC not found."
        }

    return ioc