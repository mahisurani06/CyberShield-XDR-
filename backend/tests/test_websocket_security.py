import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from fastapi import WebSocketDisconnect

from app.routes.websocket import websocket_dashboard
from app.services.websocket_manager import ConnectionManager


class FakeWebSocket:
    def __init__(self, headers):
        self.headers = headers
        self.close = AsyncMock()
        self.accept = AsyncMock()


class FakeUserQuery:
    def __init__(self, user):
        self.user = user

    def filter(self, *expressions):
        return self

    def first(self):
        return self.user


class FakeDatabase:
    def __init__(self, user):
        self.user = user
        self.closed = False

    def query(self, model):
        return FakeUserQuery(self.user)

    def close(self):
        self.closed = True


class FakeManager:
    def __init__(self):
        self.connect = AsyncMock()
        self.disconnect = Mock()


class WebSocketSecurityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.user = SimpleNamespace(
            email="analyst@example.com",
            role="analyst",
            is_active=True,
        )

    async def test_missing_authentication_is_rejected_and_not_registered(self):
        websocket = FakeWebSocket({"origin": "http://localhost:5173"})
        manager = FakeManager()

        with patch(
            "app.routes.websocket.manager",
            manager,
        ), patch(
            "app.routes.websocket.SessionLocal",
            return_value=FakeDatabase(self.user),
        ):
            await websocket_dashboard(websocket)

        websocket.close.assert_awaited_once_with(code=1008)
        manager.connect.assert_not_awaited()

    async def test_invalid_expired_and_unauthorized_tokens_are_rejected(self):
        for token in ("invalid", "expired"):
            websocket = FakeWebSocket(
                {
                    "origin": "http://localhost:5173",
                    "sec-websocket-protocol": f"bearer, {token}",
                }
            )
            manager = FakeManager()

            with patch(
                "app.routes.websocket.manager",
                manager,
            ), patch(
                "app.routes.websocket.verify_access_token",
                return_value=None,
            ), patch(
                "app.routes.websocket.SessionLocal",
                return_value=FakeDatabase(self.user),
            ):
                await websocket_dashboard(websocket)

            websocket.close.assert_awaited_once_with(code=1008)
            manager.connect.assert_not_awaited()

        unauthorized = SimpleNamespace(
            email="viewer@example.com",
            role="viewer",
            is_active=True,
        )
        websocket = FakeWebSocket(
            {
                "origin": "http://localhost:5173",
                "sec-websocket-protocol": "bearer, valid",
            }
        )
        manager = FakeManager()

        with patch(
            "app.routes.websocket.manager",
            manager,
        ), patch(
            "app.routes.websocket.verify_access_token",
            return_value={"sub": unauthorized.email},
        ), patch(
            "app.routes.websocket.SessionLocal",
            return_value=FakeDatabase(unauthorized),
        ):
            await websocket_dashboard(websocket)

        websocket.close.assert_awaited_once_with(code=1008)
        manager.connect.assert_not_awaited()

    async def test_missing_origin_is_rejected(self):
        websocket = FakeWebSocket(
            {"sec-websocket-protocol": "bearer, valid"}
        )
        manager = FakeManager()

        with patch("app.routes.websocket.manager", manager):
            await websocket_dashboard(websocket)

        websocket.close.assert_awaited_once_with(code=1008)
        manager.connect.assert_not_awaited()

    async def test_disallowed_origin_is_rejected(self):
        websocket = FakeWebSocket(
            {
                "origin": "https://evil.example",
                "sec-websocket-protocol": "bearer, valid",
            }
        )
        manager = FakeManager()

        with patch("app.routes.websocket.manager", manager):
            await websocket_dashboard(websocket)

        websocket.close.assert_awaited_once_with(code=1008)
        manager.connect.assert_not_awaited()

    async def test_authorized_user_is_registered_with_bearer_subprotocol(self):
        websocket = FakeWebSocket(
            {
                "origin": "http://localhost:5173",
                "sec-websocket-protocol": "bearer, valid",
            }
        )
        manager = FakeManager()
        database = FakeDatabase(self.user)

        with patch(
            "app.routes.websocket.manager",
            manager,
        ), patch(
            "app.routes.websocket.verify_access_token",
            return_value={"sub": self.user.email},
        ), patch(
            "app.routes.websocket.SessionLocal",
            return_value=database,
        ), patch(
            "app.routes.websocket.asyncio.sleep",
            new_callable=AsyncMock,
            side_effect=WebSocketDisconnect(),
        ):
            await websocket_dashboard(websocket)

        manager.connect.assert_awaited_once_with(
            websocket,
            subprotocol="bearer",
        )
        manager.disconnect.assert_called_once_with(websocket)
        self.assertTrue(database.closed)

    async def test_connection_manager_broadcasts_and_disconnects(self):
        manager = ConnectionManager()
        first = SimpleNamespace(send_json=AsyncMock())
        second = SimpleNamespace(send_json=AsyncMock())

        manager.active_connections.extend([first, second])
        await manager.broadcast({"type": "incident", "id": 1})

        first.send_json.assert_awaited_once_with(
            {"type": "incident", "id": 1}
        )
        second.send_json.assert_awaited_once_with(
            {"type": "incident", "id": 1}
        )

        manager.disconnect(first)
        manager.disconnect(first)
        self.assertEqual([second], manager.active_connections)


if __name__ == "__main__":
    unittest.main()
