import inspect
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from app.models.alert import Alert
from app.models.incident import Incident
from app.services.detection_engine import create_alert


class DetectionQuery:
    def __init__(self, db, model):
        self.db = db
        self.model = model
        self.filters = ()

    def filter(self, *filters):
        self.filters = filters
        return self

    def first(self):
        for incident in self.db.incidents:
            if all(
                self.matches(incident, expression)
                for expression in self.filters
            ):
                return incident
        return None

    def all(self):
        if self.model is Alert:
            return [
                alert
                for alert in self.db.alerts
                if all(
                    self.matches(alert, expression)
                    for expression in self.filters
                )
            ]

        return [
            incident
            for incident in self.db.incidents
            if all(
                self.matches(incident, expression)
                for expression in self.filters
            )
        ]

    @staticmethod
    def matches(item, expression):
        key = expression.left.key
        value = expression.right.value
        if key == "title":
            return item.title == value
        if key == "status":
            return item.status != value
        if key == "asset_id":
            return item.asset_id == value
        if key == "created_at":
            return item.created_at >= value
        if key == "incident_id":
            return item.incident_id == value
        return True


class DetectionSession:
    def __init__(self, incidents=None):
        self.incidents = list(incidents or [])
        self.alerts = []

    def query(self, model):
        return DetectionQuery(self, model)

    def add(self, item):
        if isinstance(item, Incident):
            item.id = len(self.incidents) + 1
            self.incidents.append(item)
        elif isinstance(item, Alert):
            item.created_at = item.created_at or datetime.utcnow()
            item.id = len(self.alerts) + 1
            self.alerts.append(item)

    def commit(self):
        return None

    def refresh(self, item):
        return None


class DetectionEngineTests(unittest.TestCase):
    def setUp(self):
        def run_without_broadcast(coroutine):
            if inspect.iscoroutine(coroutine):
                coroutine.close()

        self.patches = [
            patch(
                "app.services.detection_engine.get_mitre_mapping",
                return_value=None,
            ),
            patch(
                "app.services.detection_engine.extract_iocs",
                return_value=[],
            ),
            patch(
                "app.services.detection_engine.lookup_ioc",
                return_value=None,
            ),
            patch("asyncio.run", side_effect=run_without_broadcast),
        ]
        for mocked in self.patches:
            mocked.start()

    def tearDown(self):
        for mocked in reversed(self.patches):
            mocked.stop()

    def make_incident(self, asset_id, created_at, status="Open"):
        incident = Incident(
            title="Suspicious PowerShell Activity",
            description="Activity",
            severity="High",
            status=status,
            asset_id=asset_id,
            assigned_to="SOC Analyst",
        )
        incident.created_at = created_at
        incident.id = 10
        return incident

    def make_alert(self, incident_id, asset_id, rule_id, title=None,
                   technique="T1059.001", created_at=None):
        alert = Alert(
            title=title or "Suspicious PowerShell Activity",
            description="Activity",
            severity="High",
            status="New",
            asset_id=asset_id,
            incident_id=incident_id,
            rule_id=rule_id,
            detection_category="Execution",
            mitre_technique_id=technique,
        )
        alert.created_at = created_at or datetime.utcnow()
        alert.id = 20
        return alert

    def create(self, db, asset_id=2, rule_id="DET-001",
               title="Suspicious PowerShell Activity"):
        create_alert(
            db,
            title,
            "powershell encoded command",
            "High",
            asset_id,
            rule_id,
            "Command and Scripting Interpreter",
        )

    def test_inside_window_reuses_same_asset_incident(self):
        incident = self.make_incident(
            2,
            datetime.utcnow() - timedelta(minutes=5),
        )
        db = DetectionSession([incident])
        db.alerts.append(
            self.make_alert(incident.id, 2, "DET-001")
        )

        self.create(db)

        self.assertEqual(1, len(db.incidents))
        self.assertEqual(incident.id, db.alerts[-1].incident_id)

    def test_outside_window_creates_new_incident(self):
        incident = self.make_incident(
            2,
            datetime.utcnow() - timedelta(minutes=16),
        )
        db = DetectionSession([incident])
        db.alerts.append(
            self.make_alert(
                incident.id,
                2,
                "DET-001",
                created_at=datetime.utcnow() - timedelta(minutes=16)
            )
        )

        self.create(db)

        self.assertEqual(2, len(db.incidents))
        self.assertEqual(db.incidents[1].id, db.alerts[-1].incident_id)

    def test_different_asset_creates_separate_incident(self):
        incident = self.make_incident(
            1,
            datetime.utcnow() - timedelta(minutes=5),
        )
        db = DetectionSession([incident])
        db.alerts.append(
            self.make_alert(incident.id, 1, "DET-001")
        )

        self.create(db, asset_id=2)

        self.assertEqual(2, len(db.incidents))
        self.assertEqual(2, db.incidents[1].asset_id)
        self.assertEqual(db.incidents[1].id, db.alerts[-1].incident_id)

    def test_resolved_incident_is_not_reused(self):
        incident = self.make_incident(
            2,
            datetime.utcnow() - timedelta(minutes=5),
            status="Resolved",
        )
        db = DetectionSession([incident])
        db.alerts.append(
            self.make_alert(incident.id, 2, "DET-001")
        )

        self.create(db)

        self.assertEqual(2, len(db.incidents))
        self.assertEqual(db.incidents[1].id, db.alerts[-1].incident_id)

    def test_different_rule_does_not_reuse_incident(self):
        incident = self.make_incident(
            2,
            datetime.utcnow() - timedelta(minutes=5),
        )
        db = DetectionSession([incident])
        db.alerts.append(
            self.make_alert(incident.id, 2, "DET-001")
        )

        self.create(db, rule_id="DET-005")

        self.assertEqual(2, len(db.incidents))
        self.assertEqual(db.incidents[1].id, db.alerts[-1].incident_id)

    def test_same_rule_reuses_incident_with_same_technique(self):
        incident = self.make_incident(
            2,
            datetime.utcnow() - timedelta(minutes=5),
        )
        db = DetectionSession([incident])
        db.alerts.append(
            self.make_alert(incident.id, 2, "DET-001")
        )

        self.create(db)

        self.assertEqual(1, len(db.incidents))
        self.assertEqual(incident.id, db.alerts[-1].incident_id)

    def test_same_rule_reuses_without_mitre_technique(self):
        incident = self.make_incident(
            2,
            datetime.utcnow() - timedelta(minutes=5),
        )
        db = DetectionSession([incident])
        db.alerts.append(
            self.make_alert(incident.id, 2, "DET-001", technique=None)
        )

        self.create(db)

        self.assertEqual(1, len(db.incidents))
        self.assertEqual(incident.id, db.alerts[-1].incident_id)

    def test_same_technique_different_rule_does_not_reuse(self):
        incident = self.make_incident(
            2,
            datetime.utcnow() - timedelta(minutes=5),
        )
        db = DetectionSession([incident])
        db.alerts.append(
            self.make_alert(incident.id, 2, "DET-001")
        )

        self.create(db, rule_id="DET-005")

        self.assertEqual(2, len(db.incidents))

    def test_same_category_different_rule_does_not_reuse(self):
        incident = self.make_incident(
            2,
            datetime.utcnow() - timedelta(minutes=5),
        )
        db = DetectionSession([incident])
        db.alerts.append(
            self.make_alert(incident.id, 2, "DET-001")
        )

        self.create(db, rule_id="DET-005")

        self.assertEqual(2, len(db.incidents))

    def test_same_severity_different_rule_does_not_reuse(self):
        incident = self.make_incident(
            2,
            datetime.utcnow() - timedelta(minutes=5),
        )
        db = DetectionSession([incident])
        db.alerts.append(
            self.make_alert(incident.id, 2, "DET-001")
        )

        self.create(db, rule_id="DET-005")

        self.assertEqual(2, len(db.incidents))

    def test_missing_new_rule_uses_legacy_title_fallback(self):
        incident = self.make_incident(
            2,
            datetime.utcnow() - timedelta(minutes=5),
        )
        db = DetectionSession([incident])
        db.alerts.append(
            self.make_alert(incident.id, 2, None)
        )

        self.create(db, rule_id=None)

        self.assertEqual(1, len(db.incidents))
        self.assertEqual(incident.id, db.alerts[-1].incident_id)

    def test_missing_new_rule_does_not_match_non_null_rule_as_evidence(self):
        incident = self.make_incident(
            2,
            datetime.utcnow() - timedelta(minutes=5),
        )
        db = DetectionSession([incident])
        db.alerts.append(
            self.make_alert(incident.id, 2, "DET-001")
        )

        self.create(db, rule_id=None)

        self.assertEqual(1, len(db.incidents))
        self.assertEqual(incident.id, db.alerts[-1].incident_id)

    def test_multiple_alerts_can_point_to_same_incident(self):
        incident = self.make_incident(
            2,
            datetime.utcnow() - timedelta(minutes=5),
        )
        db = DetectionSession([incident])
        db.alerts.append(
            self.make_alert(incident.id, 2, "DET-001")
        )

        self.create(db)
        self.create(db)

        self.assertEqual(1, len(db.incidents))
        self.assertEqual(3, len(db.alerts))
        self.assertTrue(
            all(alert.incident_id == incident.id for alert in db.alerts)
        )


if __name__ == "__main__":
    unittest.main()
