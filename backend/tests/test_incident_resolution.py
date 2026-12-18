import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from pydantic import ValidationError

from app.models.incident import Incident
from app.routes.incidents import resolve_incident, update_incident
from app.schemas.incident import IncidentResolve
from app.security.roles import analyst_required, admin_required


class IncidentQuery:
    def __init__(self, incident):
        self.incident = incident

    def filter(self, *filters):
        return self

    def first(self):
        return self.incident


class IncidentSession:
    def __init__(self, incident, fail_commit=False):
        self.incident = incident
        self.fail_commit = fail_commit
        self.audit_logs = []
        self.commit_count = 0
        self.rollback_count = 0

    def query(self, model):
        return IncidentQuery(self.incident)

    def add(self, item):
        self.audit_logs.append(item)

    def commit(self):
        self.commit_count += 1
        if self.fail_commit:
            raise RuntimeError("audit persistence failed")

    def refresh(self, item):
        return None

    def rollback(self):
        self.rollback_count += 1


def make_incident(status="Open"):
    incident = Incident(
        title="Suspicious PowerShell Activity",
        description="PowerShell activity",
        severity="High",
        status=status,
        asset_id=2,
        assigned_to="SOC Analyst",
    )
    incident.id = 42
    incident.created_at = datetime(2026, 9, 28, 12, 0)
    return incident


class IncidentResolutionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.user = SimpleNamespace(
            email="analyst@example.com",
            role="analyst",
        )
        self.broadcast_patch = patch(
            "app.routes.incidents.manager.broadcast",
            new_callable=AsyncMock,
        )
        self.broadcast = self.broadcast_patch.start()

    def tearDown(self):
        self.broadcast_patch.stop()

    async def test_open_incident_resolves_and_records_metadata_and_audit(self):
        incident = make_incident()
        db = IncidentSession(incident)

        response = await resolve_incident(
            42,
            IncidentResolve(
                reason="Confirmed malicious activity was contained."
            ),
            db,
            self.user,
        )

        self.assertIs(response, incident)
        self.assertEqual("Resolved", incident.status)
        self.assertEqual("analyst@example.com", incident.resolved_by)
        self.assertEqual(
            "Confirmed malicious activity was contained.",
            incident.resolution_reason,
        )
        self.assertIsNotNone(incident.resolved_at)
        self.assertEqual(1, len(db.audit_logs))
        audit = db.audit_logs[0]
        self.assertEqual("Incident resolved", audit.action)
        self.assertEqual("incidents", audit.module)
        self.assertIn("incident_id=42", audit.details)
        self.assertIn("reason=Confirmed malicious activity was contained.", audit.details)
        self.assertIn("analyst@example.com", audit.user_email)
        self.broadcast.assert_awaited_once()

    async def test_whitespace_reason_is_rejected(self):
        db = IncidentSession(make_incident())

        with self.assertRaises(HTTPException) as error:
            await resolve_incident(
                42,
                IncidentResolve(reason="   "),
                db,
                self.user,
            )

        self.assertEqual(422, error.exception.status_code)
        self.assertEqual("Open", db.incident.status)

    def test_missing_reason_is_rejected_by_request_schema(self):
        with self.assertRaises(ValidationError):
            IncidentResolve()

    async def test_resolved_incident_is_rejected(self):
        db = IncidentSession(make_incident("Resolved"))

        with self.assertRaises(HTTPException) as error:
            await resolve_incident(
                42,
                IncidentResolve(reason="Already handled"),
                db,
                self.user,
            )

        self.assertEqual(409, error.exception.status_code)
        self.assertEqual(0, db.commit_count)

    async def test_unsupported_state_is_rejected(self):
        db = IncidentSession(make_incident("Closed"))

        with self.assertRaises(HTTPException) as error:
            await resolve_incident(
                42,
                IncidentResolve(reason="Closing the case"),
                db,
                self.user,
            )

        self.assertEqual(409, error.exception.status_code)
        self.assertEqual(0, db.commit_count)

    async def test_resolution_does_not_change_incident_identity_fields(self):
        incident = make_incident("In Progress")
        original = (
            incident.title,
            incident.description,
            incident.severity,
            incident.asset_id,
            incident.assigned_to,
        )

        await resolve_incident(
            42,
            IncidentResolve(reason="Investigation complete"),
            IncidentSession(incident),
            self.user,
        )

        self.assertEqual(
            original,
            (
                incident.title,
                incident.description,
                incident.severity,
                incident.asset_id,
                incident.assigned_to,
            ),
        )

    async def test_audit_failure_returns_error_and_does_not_broadcast(self):
        incident = make_incident()
        db = IncidentSession(incident, fail_commit=True)

        with self.assertRaises(HTTPException) as error:
            await resolve_incident(
                42,
                IncidentResolve(reason="Audit failure test"),
                db,
                self.user,
            )

        self.assertEqual(500, error.exception.status_code)
        self.assertEqual(1, db.rollback_count)
        self.broadcast.assert_not_awaited()

    async def test_generic_update_cannot_bypass_resolution(self):
        db = IncidentSession(make_incident())
        updated = SimpleNamespace(
            title=db.incident.title,
            description=db.incident.description,
            severity=db.incident.severity,
            status="Resolved",
            assigned_to=db.incident.assigned_to,
        )

        with self.assertRaises(HTTPException) as error:
            await update_incident(42, updated, db, self.user)

        self.assertEqual(400, error.exception.status_code)
        self.assertEqual("Open", db.incident.status)
        self.assertEqual(0, db.commit_count)

    async def test_non_resolution_update_remains_supported(self):
        db = IncidentSession(make_incident())
        updated = SimpleNamespace(
            title="Updated title",
            description="Updated description",
            severity="Critical",
            status="In Progress",
            assigned_to="Responder",
        )

        response = await update_incident(42, updated, db, self.user)

        self.assertIs(response, db.incident)
        self.assertEqual("Updated title", db.incident.title)
        self.assertEqual("In Progress", db.incident.status)
        self.assertEqual(1, db.commit_count)

    def test_analyst_and_admin_authorization_dependencies(self):
        analyst = SimpleNamespace(role="analyst")
        admin = SimpleNamespace(role="admin")

        self.assertIs(analyst, analyst_required(analyst))
        self.assertIs(admin, analyst_required(admin))
        self.assertIs(admin, admin_required(admin))

        with self.assertRaises(HTTPException):
            admin_required(analyst)

        with self.assertRaises(HTTPException):
            analyst_required(SimpleNamespace(role="viewer"))


if __name__ == "__main__":
    unittest.main()
