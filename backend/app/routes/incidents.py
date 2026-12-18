from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database.database import get_db
from app.models.incident import Incident
from app.models.asset import Asset

from app.schemas.incident import (
    IncidentCreate,
    IncidentUpdate,
    IncidentResponse,
    IncidentResolve
)

from app.auth.oauth2 import get_current_user
from app.security.roles import analyst_required, admin_required

# WebSocket manager
from app.services.websocket_manager import manager
from app.utils.audit import create_audit_log


router = APIRouter(
    prefix="/incidents",
    tags=["Incidents"]
)


# =========================================================
# CREATE INCIDENT
# =========================================================

@router.post("/", response_model=IncidentResponse)
async def create_incident(
    incident: IncidentCreate,
    db: Session = Depends(get_db),
    current_user=Depends(analyst_required)
):

    # -----------------------------------------------------
    # Check asset
    # -----------------------------------------------------

    asset = db.query(Asset).filter(
        Asset.id == incident.asset_id
    ).first()

    if asset is None:
        raise HTTPException(
            status_code=404,
            detail="Asset not found"
        )

    # -----------------------------------------------------
    # Create incident in database
    # -----------------------------------------------------

    new_incident = Incident(
        title=incident.title,
        description=incident.description,
        severity=incident.severity,
        asset_id=incident.asset_id,
        assigned_to=incident.assigned_to
    )

    db.add(new_incident)

    db.commit()

    db.refresh(new_incident)

    # -----------------------------------------------------
    # Send incident to WebSocket clients
    # -----------------------------------------------------

    incident_event = {
        "type": "incident",
        "id": new_incident.id,
        "title": new_incident.title,
        "description": new_incident.description,
        "severity": new_incident.severity,
        "status": new_incident.status,
        "asset_id": new_incident.asset_id,
        "assigned_to": new_incident.assigned_to,
        "recommended_action": new_incident.recommended_action
    }

    print("Broadcasting incident:", incident_event)

    await manager.broadcast(incident_event)

    # -----------------------------------------------------
    # Return incident
    # -----------------------------------------------------

    return new_incident


# =========================================================
# GET ALL INCIDENTS
# =========================================================

@router.get("/", response_model=list[IncidentResponse])
def get_incidents(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):

    return db.query(Incident).all()


# =========================================================
# GET SINGLE INCIDENT
# =========================================================

@router.get("/{incident_id}", response_model=IncidentResponse)
def get_incident(
    incident_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user)
):

    incident = db.query(Incident).filter(
        Incident.id == incident_id
    ).first()

    if incident is None:
        raise HTTPException(
            status_code=404,
            detail="Incident not found"
        )

    return incident


## =========================================================
# UPDATE INCIDENT
# =========================================================

@router.put("/{incident_id}", response_model=IncidentResponse)
async def update_incident(
    incident_id: int,
    updated: IncidentUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(analyst_required)
):

    incident = db.query(Incident).filter(
        Incident.id == incident_id
    ).first()

    if incident is None:
        raise HTTPException(
            status_code=404,
            detail="Incident not found"
        )

    if updated.status == "Resolved":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Use POST /incidents/{incident_id}/resolve to resolve an incident"
        )

    # -----------------------------------------------------
    # Update incident
    # -----------------------------------------------------

    incident.title = updated.title
    incident.description = updated.description
    incident.severity = updated.severity
    incident.status = updated.status
    incident.assigned_to = updated.assigned_to

    db.commit()

    db.refresh(incident)

    # -----------------------------------------------------
    # Broadcast updated incident
    # -----------------------------------------------------

    incident_event = {
        "type": "incident",
        "id": incident.id,
        "title": incident.title,
        "description": incident.description,
        "severity": incident.severity,
        "status": incident.status,
        "asset_id": incident.asset_id,
        "assigned_to": incident.assigned_to,
        "recommended_action": incident.recommended_action
    }

    print("Broadcasting updated incident:", incident_event)

    await manager.broadcast(incident_event)

    # -----------------------------------------------------
    # Return updated incident
    # -----------------------------------------------------

    return incident


@router.post("/{incident_id}/resolve", response_model=IncidentResponse)
async def resolve_incident(
    incident_id: int,
    resolution: IncidentResolve,
    db: Session = Depends(get_db),
    current_user=Depends(analyst_required)
):
    reason = resolution.reason.strip()
    if not reason:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Resolution reason must not be empty"
        )

    incident = db.query(Incident).filter(
        Incident.id == incident_id
    ).first()

    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Incident not found"
        )

    if incident.status == "Resolved":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Incident is already resolved"
        )

    if incident.status not in {"Open", "In Progress"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Incident is not in an active state"
        )

    incident.status = "Resolved"
    incident.resolved_at = datetime.utcnow()
    incident.resolved_by = current_user.email
    incident.resolution_reason = reason

    create_audit_log(
        db=db,
        user_email=current_user.email,
        action="Incident resolved",
        module="incidents",
        details=(
            f"incident_id={incident.id}; "
            f"title={incident.title}; "
            f"asset_id={incident.asset_id}; "
            f"reason={reason}"
        ),
        commit=False
    )

    try:
        db.commit()
        db.refresh(incident)
    except Exception:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Incident resolution could not be saved"
        )

    incident_event = {
        "type": "incident",
        "id": incident.id,
        "title": incident.title,
        "description": incident.description,
        "severity": incident.severity,
        "status": incident.status,
        "asset_id": incident.asset_id,
        "assigned_to": incident.assigned_to,
        "recommended_action": incident.recommended_action
    }

    await manager.broadcast(incident_event)

    return incident

# =========================================================
# DELETE INCIDENT
# =========================================================

@router.delete("/{incident_id}")
def delete_incident(
    incident_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(admin_required)
):

    incident = db.query(Incident).filter(
        Incident.id == incident_id
    ).first()

    if incident is None:
        raise HTTPException(
            status_code=404,
            detail="Incident not found"
        )

    db.delete(incident)

    db.commit()

    return {
        "message": "Incident deleted successfully"
    }