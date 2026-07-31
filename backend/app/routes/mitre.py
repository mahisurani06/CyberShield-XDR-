from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database.database import get_db

from app.services.mitre_service import (
    seed_mitre_mappings,
    get_all_mappings,
    get_mapping_by_technique
)

router = APIRouter(
    prefix="/mitre",
    tags=["MITRE ATT&CK"]
)


@router.post("/seed")
def seed_database(
    db: Session = Depends(get_db)
):

    seed_mitre_mappings(db)

    return {
        "message": "MITRE mappings seeded successfully."
    }

# get all mitre mappings
@router.get("/mappings")
def get_mappings(
    db: Session = Depends(get_db)
):
    return get_all_mappings(db)


# get mapping by technique id
@router.get("/{technique_id}")
def get_mapping(
    technique_id: str,
    db: Session = Depends(get_db)
):
    return get_mapping_by_technique(db, technique_id)