import inspect
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.models.response_action import ResponseAction
from app.models.provider_identity import ProviderIdentity
from app.routes.response_actions import (
    approve_response_action,
    create_response_action,
    execute_response_action_route,
    get_response_action,
    list_response_actions,
    reject_response_action,
)
from app.schemas.response_action import (
    ResponseActionCreate,
    ResponseActionReject,
)


class FakeQuery:
    def __init__(self, values):
        self.values = values

    def filter(self, *filters):
        filtered = self.values
        for expression in filters:
            key = expression.left.key
            value = expression.right.value
            if key == "idempotency_key":
                filtered = [
                    item for item in filtered
                    if item is not None and item.idempotency_key == value
                ]
            elif key == "id":
                filtered = [
                    item for item in filtered
                    if item is not None and item.id == value
                ]
            elif key == "incident_id":
                filtered = [
                    item for item in filtered
                    if item is not None and item.incident_id == value
                ]
            elif key == "asset_id":
                filtered = [
                    item for item in filtered
                    if item is not None and item.asset_id == value
                ]
            elif key == "provider_name":
                filtered = [
                    item for item in filtered
                    if item is not None and item.provider_name == value
                ]
        return FakeQuery(filtered)

    def order_by(self, expression):
        return self

    def first(self):
        return self.values[0] if self.values else None

    def all(self):
        return self.values


class FakeSession:
    def __init__(
        self,
        incident,
        asset,
        actions=None,
        fail_commit=False,
        identities=None,
    ):
        self.incident = incident
        self.asset = asset
        self.actions = list(actions or [])
        self.audit_logs = []
        self.fail_commit = fail_commit
        self.identities = list(identities or [])
        self.next_id = 1
        self.rollback_count = 0

    def query(self, model):
        if model.__name__ == "Incident":
            return FakeQuery([self.incident])
        if model.__name__ == "Asset":
            return FakeQuery([self.asset])
        if model.__name__ == "ResponseAction":
            return FakeQuery(self.actions)
        if model is ProviderIdentity:
            return FakeQuery(self.identities)
        return FakeQuery([])

    def add(self, item):
        if isinstance(item, ResponseAction):
            item.id = self.next_id
            self.next_id += 1
            self.actions.append(item)
        else:
            self.audit_logs.append(item)

    def flush(self):
        return None

    def commit(self):
        if self.fail_commit:
            raise SQLAlchemyError("persistence failure")

    def rollback(self):
        self.rollback_count += 1

    def refresh(self, item):
        if item.requested_at is None:
            item.requested_at = datetime.utcnow()


def active_incident(status="Open"):
    return SimpleNamespace(id=42, status=status, asset_id=2)


class ResponseActionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.user = SimpleNamespace(email="analyst@example.com", role="analyst")
        self.approver = SimpleNamespace(
            email="approver@example.com",
            role="analyst",
        )
        self.asset = SimpleNamespace(id=2)
        self.broadcast_patch = patch(
            "app.routes.response_actions.manager.broadcast",
            new_callable=AsyncMock,
        )
        self.broadcast = self.broadcast_patch.start()

    def tearDown(self):
        self.broadcast_patch.stop()

    def action_data(self, key="key-1", action_type="REQUEST_ISOLATION"):
        return ResponseActionCreate(
            action_type=action_type,
            target_asset_id=2,
            target_value="endpoint-2",
            idempotency_key=key,
        )

    async def test_create_starts_requested_and_audits_authenticated_actor(self):
        db = FakeSession(active_incident(), self.asset)

        action = await create_response_action(
            42, self.action_data(), db, self.user
        )

        self.assertEqual("REQUESTED", action.status)
        self.assertIsNone(action.approved_at)
        self.assertEqual("analyst@example.com", action.requested_by)
        self.assertEqual(1, len(db.audit_logs))
        self.assertIn("action_id=1", db.audit_logs[0].details)
        self.assertEqual(1, len(db.actions))
        self.broadcast.assert_awaited_once()

    async def test_idempotency_returns_existing_action(self):
        existing = ResponseAction(
            id=7,
            incident_id=42,
            action_type="REQUEST_ISOLATION",
            status="REQUESTED",
            requested_by="analyst@example.com",
            target_asset_id=2,
            target_value="endpoint-2",
            idempotency_key="key-1",
        )
        db = FakeSession(active_incident(), self.asset, [existing])

        result = await create_response_action(
            42, self.action_data(), db, self.user
        )

        self.assertIs(existing, result)
        self.assertEqual(1, len(db.actions))
        self.assertEqual([], db.audit_logs)
        self.broadcast.assert_not_awaited()

    async def test_idempotency_replay_by_another_user_is_forbidden(self):
        existing = ResponseAction(
            id=7,
            incident_id=42,
            action_type="REQUEST_ISOLATION",
            status="REQUESTED",
            requested_by="user-a@example.com",
            target_asset_id=2,
            target_value="endpoint-2",
            idempotency_key="test-key-123",
        )
        db = FakeSession(active_incident(), self.asset, [existing])

        with self.assertRaises(HTTPException) as error:
            await create_response_action(
                42,
                self.action_data("test-key-123"),
                db,
                SimpleNamespace(email="user-b@example.com", role="analyst"),
            )

        self.assertEqual(403, error.exception.status_code)
        self.assertEqual(
            "Not authorized to reuse this idempotency key",
            error.exception.detail,
        )
        self.assertNotIn("7", str(error.exception.detail))
        self.assertEqual(1, len(db.actions))
        self.assertEqual([], db.audit_logs)
        self.broadcast.assert_not_awaited()

    async def test_idempotency_key_reused_for_another_incident_is_conflict(self):
        existing = ResponseAction(
            id=7,
            incident_id=99,
            action_type="REQUEST_ISOLATION",
            status="REQUESTED",
            requested_by="analyst@example.com",
            target_asset_id=2,
            target_value="endpoint-2",
            idempotency_key="cross-incident-key",
        )
        db = FakeSession(active_incident(), self.asset, [existing])

        with self.assertRaises(HTTPException) as error:
            await create_response_action(
                42,
                self.action_data("cross-incident-key"),
                db,
                self.user,
            )

        self.assertEqual(409, error.exception.status_code)
        self.assertNotIn("7", str(error.exception.detail))
        self.assertEqual(1, len(db.actions))
        self.assertEqual([], db.audit_logs)
        self.broadcast.assert_not_awaited()

    async def test_idempotency_replay_with_changed_request_is_conflict(self):
        existing = ResponseAction(
            id=7,
            incident_id=42,
            action_type="REQUEST_IP_BLOCK",
            status="REQUESTED",
            requested_by="analyst@example.com",
            target_asset_id=2,
            target_value="endpoint-2",
            idempotency_key="changed-request-key",
        )
        db = FakeSession(active_incident(), self.asset, [existing])

        with self.assertRaises(HTTPException) as error:
            await create_response_action(
                42,
                self.action_data("changed-request-key"),
                db,
                self.user,
            )

        self.assertEqual(409, error.exception.status_code)
        self.assertNotIn("7", str(error.exception.detail))
        self.assertEqual(1, len(db.actions))
        self.assertEqual([], db.audit_logs)
        self.broadcast.assert_not_awaited()

    async def test_requester_cannot_approve_own_action(self):
        action = ResponseAction(
            id=8,
            incident_id=42,
            action_type="REQUEST_IP_BLOCK",
            status="REQUESTED",
            requested_by=self.user.email,
            idempotency_key="self-approval",
        )
        db = FakeSession(active_incident(), self.asset, [action])

        with self.assertRaises(HTTPException) as error:
            await approve_response_action(8, db, self.user)

        self.assertEqual(403, error.exception.status_code)
        self.assertEqual("REQUESTED", action.status)
        self.assertIsNone(action.approved_by)
        self.assertIsNone(action.approved_at)
        self.assertEqual([], db.audit_logs)
        self.broadcast.assert_not_awaited()

        with self.assertRaises(HTTPException) as retry_error:
            await approve_response_action(8, db, self.user)
        self.assertEqual(403, retry_error.exception.status_code)
        self.assertEqual("REQUESTED", action.status)
        self.assertEqual([], db.audit_logs)
        self.broadcast.assert_not_awaited()

    async def test_different_analyst_can_approve_requester_action(self):
        action = ResponseAction(
            id=9,
            incident_id=42,
            action_type="REQUEST_ISOLATION",
            status="REQUESTED",
            requested_by=self.user.email,
            target_asset_id=2,
            idempotency_key="independent-approval",
        )
        db = FakeSession(active_incident(), self.asset, [action])
        db.identities.append(
            SimpleNamespace(
                id=31,
                asset_id=2,
                provider_name="mde",
                tenant_or_environment="tenant-a",
                external_machine_id="machine-2",
                identity_version=1,
                state="ACTIVE",
                verification_status="VERIFIED",
                revoked_at=None,
            )
        )

        approved = await approve_response_action(9, db, self.approver)

        self.assertEqual("APPROVED", approved.status)
        self.assertEqual(self.approver.email, approved.approved_by)
        self.assertIsNotNone(approved.approved_at)
        self.assertEqual(1, len(db.audit_logs))
        self.assertEqual("Response action approved", db.audit_logs[0].action)
        self.broadcast.assert_awaited_once()

    async def test_admin_cannot_approve_own_action_but_different_admin_can(self):
        admin_requester = SimpleNamespace(
            email="admin-a@example.com",
            role="admin",
        )
        admin_approver = SimpleNamespace(
            email="admin-b@example.com",
            role="admin",
        )
        action = ResponseAction(
            id=12,
            incident_id=42,
            action_type="REQUEST_ISOLATION",
            status="REQUESTED",
            requested_by=admin_requester.email,
            target_asset_id=2,
            idempotency_key="admin-separation",
        )
        db = FakeSession(active_incident(), self.asset, [action])
        db.identities.append(
            SimpleNamespace(
                id=32,
                asset_id=2,
                provider_name="mde",
                tenant_or_environment="tenant-a",
                external_machine_id="machine-2",
                identity_version=1,
                state="ACTIVE",
                verification_status="VERIFIED",
                revoked_at=None,
            )
        )

        with self.assertRaises(HTTPException) as error:
            await approve_response_action(12, db, admin_requester)
        self.assertEqual(403, error.exception.status_code)
        self.assertEqual("REQUESTED", action.status)
        self.assertEqual([], db.audit_logs)
        self.broadcast.assert_not_awaited()

        approved = await approve_response_action(12, db, admin_approver)
        self.assertEqual("APPROVED", approved.status)
        self.assertEqual(admin_approver.email, approved.approved_by)
        self.assertIsNotNone(approved.approved_at)
        self.assertEqual(1, len(db.audit_logs))
        self.broadcast.assert_awaited_once()

    async def test_requester_cannot_reject_own_action(self):
        action = ResponseAction(
            id=13,
            incident_id=42,
            action_type="REQUEST_IP_BLOCK",
            status="REQUESTED",
            requested_by=self.user.email,
            idempotency_key="self-rejection",
        )
        db = FakeSession(active_incident(), self.asset, [action])

        with self.assertRaises(HTTPException) as error:
            await reject_response_action(
                13,
                ResponseActionReject(reason="Requester cannot self-review"),
                db,
                self.user,
            )

        self.assertEqual(403, error.exception.status_code)
        self.assertEqual("REQUESTED", action.status)
        self.assertIsNone(action.error_message)
        self.assertEqual([], db.audit_logs)
        self.broadcast.assert_not_awaited()

    async def test_resolved_incident_and_missing_asset_are_rejected(self):
        with self.assertRaises(HTTPException) as resolved_error:
            await create_response_action(
                42,
                self.action_data(),
                FakeSession(active_incident("Resolved"), self.asset),
                self.user,
            )
        self.assertEqual(409, resolved_error.exception.status_code)

        db = FakeSession(active_incident(), None)
        with self.assertRaises(HTTPException) as asset_error:
            await create_response_action(
                42, self.action_data(), db, self.user
            )
        self.assertEqual(404, asset_error.exception.status_code)

    async def test_approval_and_rejection_enforce_state_machine(self):
        action = ResponseAction(
            id=1,
            incident_id=42,
            action_type="REQUEST_ISOLATION",
            status="REQUESTED",
            requested_by="analyst@example.com",
            target_asset_id=2,
            idempotency_key="key-1",
        )
        db = FakeSession(active_incident(), self.asset, [action])
        db.identities.append(
            SimpleNamespace(
                id=11,
                asset_id=2,
                provider_name="mde",
                tenant_or_environment="tenant-a",
                external_machine_id="machine-2",
                identity_version=3,
                state="ACTIVE",
                verification_status="VERIFIED",
                revoked_at=None,
            )
        )

        approved = await approve_response_action(1, db, self.approver)
        self.assertEqual("APPROVED", approved.status)
        self.assertEqual("approver@example.com", approved.approved_by)
        self.assertIsNotNone(approved.approved_at)
        approved_at = approved.approved_at

        with self.assertRaises(HTTPException) as error:
            await approve_response_action(1, db, self.approver)
        self.assertEqual(409, error.exception.status_code)
        self.assertEqual(approved_at, action.approved_at)

        rejected_action = ResponseAction(
            id=2,
            incident_id=42,
            action_type="REQUEST_IP_BLOCK",
            status="REQUESTED",
            requested_by="analyst@example.com",
            idempotency_key="key-2",
        )
        db.actions.append(rejected_action)
        rejected = await reject_response_action(
            2,
            ResponseActionReject(reason="Not approved by the incident owner"),
            db,
            self.approver,
        )
        self.assertEqual("REJECTED", rejected.status)
        self.assertEqual(
            "Not approved by the incident owner",
            rejected.error_message,
        )
        self.assertIsNone(rejected.approved_at)

    async def test_isolation_approval_rejects_unsafe_identity_states(self):
        for state, verification_status, provider_name in (
            ("ACTIVE", "VERIFIED", None),
            ("ACTIVE", "UNVERIFIED", "mde"),
            ("STALE", "VERIFIED", "mde"),
            ("REVOKED", "VERIFIED", "mde"),
        ):
            action = ResponseAction(
                id=10,
                incident_id=42,
                action_type="REQUEST_ISOLATION",
                status="REQUESTED",
                requested_by="analyst@example.com",
                target_asset_id=2,
                idempotency_key=f"unsafe-{state}-{verification_status}",
            )
            identities = []
            if provider_name is not None:
                identities.append(
                    SimpleNamespace(
                        id=20,
                        asset_id=2,
                        provider_name=provider_name,
                        tenant_or_environment="tenant-a",
                        external_machine_id="machine-2",
                        identity_version=1,
                        state=state,
                        verification_status=verification_status,
                        revoked_at=None,
                    )
                )
            db = FakeSession(
                active_incident(),
                self.asset,
                [action],
                identities=identities,
            )

            with self.assertRaises(HTTPException) as error:
                await approve_response_action(10, db, self.approver)

            self.assertEqual(409, error.exception.status_code)
            self.assertEqual("REQUESTED", action.status)

    async def test_isolation_approval_binds_exact_identity_snapshot(self):
        action = ResponseAction(
            id=11,
            incident_id=42,
            action_type="REQUEST_ISOLATION",
            status="REQUESTED",
            requested_by="analyst@example.com",
            target_asset_id=2,
            target_value="untrusted-target",
            idempotency_key="identity-snapshot",
        )
        identity = SimpleNamespace(
            id=21,
            asset_id=2,
            provider_name="mde",
            tenant_or_environment="tenant-a",
            external_machine_id="machine-verified",
            identity_version=7,
            state="ACTIVE",
            verification_status="VERIFIED",
            revoked_at=None,
        )
        db = FakeSession(
            active_incident(),
            self.asset,
            [action],
            identities=[identity],
        )

        approved = await approve_response_action(11, db, self.approver)

        self.assertEqual("APPROVED", approved.status)
        self.assertEqual("mde", approved.provider_name)
        self.assertEqual("tenant-a", approved.provider_tenant_or_environment)
        self.assertEqual("machine-verified", approved.external_machine_id)
        self.assertEqual(21, approved.identity_mapping_id)
        self.assertEqual(7, approved.identity_version)
        self.assertEqual("untrusted-target", approved.target_value)

    async def test_rejection_requires_reason(self):
        with self.assertRaises(ValidationError):
            ResponseActionReject(reason=" ")

    async def test_execute_endpoint_only_queues_approved_action(self):
        action = ResponseAction(
            id=1,
            incident_id=42,
            action_type="REQUEST_ISOLATION",
            status="APPROVED",
            requested_by="analyst@example.com",
            approved_by="admin@example.com",
            approved_at=datetime.utcnow(),
            idempotency_key="key-queue",
        )
        db = FakeSession(active_incident(), self.asset, [action])
        executor = SimpleNamespace(email="admin@example.com", role="admin")

        queued = await execute_response_action_route(1, db, executor)

        self.assertIs(action, queued)
        self.assertEqual("APPROVED", queued.status)
        self.assertEqual(1, len(db.audit_logs))
        self.assertIn("queued", db.audit_logs[0].action)

    async def test_invalid_action_type_and_idempotency_are_rejected(self):
        with self.assertRaises(ValidationError):
            ResponseActionCreate(
                action_type="DELETE_HOST",
                idempotency_key="key",
            )
        with self.assertRaises(ValidationError):
            ResponseActionCreate(
                action_type="ESCALATE",
                idempotency_key=" ",
            )

    async def test_get_endpoints_are_incident_scoped(self):
        action = ResponseAction(
            id=1,
            incident_id=42,
            action_type="ESCALATE",
            status="REQUESTED",
            requested_by="analyst@example.com",
            idempotency_key="key-1",
        )
        db = FakeSession(active_incident(), self.asset, [action])

        self.assertEqual(
            [action],
            list_response_actions(42, db, self.user),
        )
        self.assertIs(
            action,
            get_response_action(1, db, self.user),
        )

    async def test_persistence_failure_rolls_back_and_does_not_broadcast(self):
        db = FakeSession(active_incident(), self.asset, fail_commit=True)

        with self.assertRaises(HTTPException) as error:
            await create_response_action(
                42, self.action_data(), db, self.user
            )

        self.assertEqual(500, error.exception.status_code)
        self.assertEqual(1, db.rollback_count)
        self.broadcast.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
