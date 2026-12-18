from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database.database import get_db
from app.services.threat_feed_service import update_threat_feed

router = APIRouter(
    prefix="/threat-feed",
    tags=["Threat Feed"]
)


@router.post("/update")
def update_feed(db: Session = Depends(get_db)):
    count = update_threat_feed(db)

    return {
        "message": "Threat feed updated successfully.",
        "new_iocs_added": count
    }