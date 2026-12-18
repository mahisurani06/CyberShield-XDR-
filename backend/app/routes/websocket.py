import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.auth.jwt_handler import verify_access_token
from app.core.config import WEBSOCKET_ALLOWED_ORIGINS
from app.database.database import SessionLocal
from app.models.user import User
from app.services.websocket_manager import manager

router = APIRouter(tags=["WebSocket"])


def _requested_protocols(websocket: WebSocket) -> list[str]:
    return [
        value.strip()
        for value in websocket.headers.get(
            "sec-websocket-protocol",
            "",
        ).split(",")
        if value.strip()
    ]


def _extract_access_token(websocket: WebSocket) -> str | None:
    protocols = _requested_protocols(websocket)
    tokens = [
        protocol
        for protocol in protocols
        if protocol.lower() != "bearer"
    ]
    if len(tokens) != 1:
        return None
    return tokens[0]


def _origin_is_allowed(websocket: WebSocket) -> bool:
    origin = websocket.headers.get("origin")
    return bool(origin) and origin.rstrip("/") in WEBSOCKET_ALLOWED_ORIGINS


def _authenticated_user(websocket: WebSocket) -> User | None:
    token = _extract_access_token(websocket)
    if token is None:
        return None

    payload = verify_access_token(token)
    if payload is None:
        return None

    email = payload.get("sub")
    if not isinstance(email, str) or not email:
        return None

    db = SessionLocal()
    try:
        user = db.query(User).filter(User.email == email).first()
        if (
            user is None
            or not user.is_active
            or user.role not in {"admin", "analyst"}
        ):
            return None
        return user
    finally:
        db.close()


@router.websocket("/ws/dashboard")
async def websocket_dashboard(websocket: WebSocket):
    if not _origin_is_allowed(websocket):
        await websocket.close(code=1008)
        return

    if _authenticated_user(websocket) is None:
        await websocket.close(code=1008)
        return

    await manager.connect(websocket, subprotocol="bearer")

    try:
        while True:
            # Keep connection alive
            await asyncio.sleep(1)

    except WebSocketDisconnect:
        manager.disconnect(websocket)

    except Exception:
        manager.disconnect(websocket)