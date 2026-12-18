from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database.database import get_db

from app.services.playbook_service import (
    seed_playbooks,
    get_all_playbooks,
    get_playbook
)

router = APIRouter(
    prefix="/playbooks",
    tags=["Response Playbooks"]
)


@router.post("/seed")
def seed(db: Session = Depends(get_db)):

    seed_playbooks(db)

    return {
        "message": "Playbooks seeded successfully."
    }


@router.get("/")
def all_playbooks(db: Session = Depends(get_db)):

    return get_all_playbooks(db)


@router.get("/{incident_type}")
def one_playbook(
    incident_type: str,
    db: Session = Depends(get_db)
):

    return get_playbook(
        db,
        incident_type
    )