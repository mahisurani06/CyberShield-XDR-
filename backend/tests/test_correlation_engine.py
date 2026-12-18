import inspect
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from app.models.asset import Asset
from app.models.incident import Incident
from app.models.security_log import SecurityLog
from app.services.correlation_engine import correlate_failed_logins


class FakeQuery:
    def __init__(self, db, model):
        self.db = db
        self.model = model
        self.filters = ()

    def filter(self, *filters):
        self.filters = filters
        return self

    def count(self):
        if self.model is not SecurityLog:
            return 0

        count = 0
        for log in self.db.logs:
            if all(self._matches_log_filter(log, expression) for expression in self.filters):
                count += 1
        return count

    def first(self):
        if self.model is Asset:
            return self.db.assets.get(self.db.current_ip)

        if self.model is Incident:
            for incident in self.db.incidents:
                if all(
                    self._matches_incident_filter(incident, expression)
                    for expression in self.filters
                ):
                    return incident
            return None

        return None

    @staticmethod
    def _matches_log_filter(log, expression):
        key = expression.left.key
        if key == "ip_address":
            return log.ip_address == expression.right.value
        if key == "message":
            return "failed login" in log.message.lower()
        if key == "timestamp":
            return log.timestamp >= expression.right.value
        return True

    @staticmethod
    def _matches_incident_filter(incident, expression):
        key = expression.left.key
        value = expression.right.value
        if key == "title":
            return incident.title == value
        if key == "status":
            return incident.status != value
        if key == "asset_id":
            return incident.asset_id == value
        if key == "created_at":
            return incident.created_at >= value
        return True


class FakeSession:
    def __init__(self, assets, logs=None, incidents=None):
        self.assets = assets
        self.logs = list(logs or [])
        self.incidents = list(incidents or [])
        self.current_ip = None
        self.alerts = []

    def query(self, model):
        return FakeQuery(self, model)

    def add(self, item):
        if isinstance(item, Incident):
            item.id = len(self.incidents) + 1
            self.incidents.append(item)
        else:
            self.alerts.append(item)

    def commit(self):
        return None

    def refresh(self, item):
        return None


def failed_login_logs(ip_address, timestamps):
    return [
        SimpleNamespace(
            ip_address=ip_address,
            message="failed login",
            timestamp=timestamp,
        )
        for timestamp in timestamps
    ]


class CorrelationEngineTests(unittest.TestCase):
    def setUp(self):
        def run_without_broadcast(coroutine):
            if inspect.iscoroutine(coroutine):
                coroutine.close()

        self.patches = [
            patch(
                "app.services.correlation_engine.get_playbook",
                return_value=None,
            ),
            patch(
                "app.services.correlation_engine.get_mitre_mapping",
                return_value=None,
            ),
            patch(
                "app.services.correlation_engine.lookup_ip",
                return_value=None,
            ),
            patch("asyncio.run", side_effect=run_without_broadcast),
        ]
        for mocked in self.patches:
            mocked.start()

    def tearDown(self):
        for mocked in reversed(self.patches):
            mocked.stop()

    def correlate(self, db, ip_address):
        db.current_ip = ip_address
        correlate_failed_logins(db, ip_address)

    def make_db(self, asset, incident=None, timestamps=None):
        now = datetime.now(timezone.utc)
        logs = failed_login_logs(
            asset.ip_address,
            timestamps if timestamps is not None else [now] * 5,
        )
        return FakeSession(
            {asset.ip_address: asset},
            logs=logs,
            incidents=[incident] if incident else [],
        )

    def make_incident(self, asset, created_at, status="Open"):
        incident = Incident(
            title="Brute Force Attack",
            description="Attack",
            severity="High",
            status=status,
            asset_id=asset.id,
            assigned_to="SOC Analyst",
        )
        incident.created_at = created_at
        incident.id = 10
        return incident

    def test_inside_window_reuses_unresolved_incident(self):
        asset = SimpleNamespace(id=1, ip_address="192.168.1.10")
        incident = self.make_incident(
            asset,
            datetime.utcnow() - timedelta(minutes=5),
        )
        db = self.make_db(asset, incident=incident)

        self.correlate(db, asset.ip_address)

        self.assertEqual([incident], db.incidents)
        self.assertEqual(incident.id, db.alerts[0].incident_id)

    def test_outside_window_creates_new_incident(self):
        asset = SimpleNamespace(id=1, ip_address="192.168.1.10")
        incident = self.make_incident(
            asset,
            datetime.utcnow() - timedelta(minutes=16),
        )
        db = self.make_db(asset, incident=incident)

        self.correlate(db, asset.ip_address)

        self.assertEqual(2, len(db.incidents))
        self.assertNotEqual(incident.id, db.alerts[0].incident_id)

    def test_resolved_incident_is_not_reused(self):
        asset = SimpleNamespace(id=1, ip_address="192.168.1.10")
        incident = self.make_incident(
            asset,
            datetime.utcnow() - timedelta(minutes=5),
            status="Resolved",
        )
        db = self.make_db(asset, incident=incident)

        self.correlate(db, asset.ip_address)

        self.assertEqual(2, len(db.incidents))
        self.assertNotEqual(incident.id, db.alerts[0].incident_id)

    def test_different_assets_use_separate_incidents(self):
        asset_a = SimpleNamespace(id=1, ip_address="192.168.1.10")
        asset_b = SimpleNamespace(id=2, ip_address="192.168.1.20")
        db = self.make_db(asset_a)

        self.correlate(db, asset_a.ip_address)
        db.assets[asset_b.ip_address] = asset_b
        db.logs.extend(failed_login_logs(asset_b.ip_address, [datetime.now(timezone.utc)] * 5))
        self.correlate(db, asset_b.ip_address)

        self.assertEqual(2, len(db.incidents))
        self.assertNotEqual(db.alerts[0].incident_id, db.alerts[1].incident_id)

    def test_old_failed_logins_do_not_trigger_correlation(self):
        asset = SimpleNamespace(id=1, ip_address="192.168.1.10")
        old = datetime.now(timezone.utc) - timedelta(minutes=16)
        db = self.make_db(asset, timestamps=[old] * 5)

        self.correlate(db, asset.ip_address)

        self.assertEqual([], db.incidents)
        self.assertEqual([], db.alerts)

    def test_recent_failed_logins_trigger_correlation(self):
        asset = SimpleNamespace(id=1, ip_address="192.168.1.10")
        recent = datetime.now(timezone.utc) - timedelta(minutes=5)
        db = self.make_db(asset, timestamps=[recent] * 5)

        self.correlate(db, asset.ip_address)

        self.assertEqual(1, len(db.incidents))

    def test_cutoff_boundary_is_inclusive(self):
        asset = SimpleNamespace(id=1, ip_address="192.168.1.10")
        boundary = datetime.now(timezone.utc) - timedelta(minutes=15)
        db = self.make_db(asset, timestamps=[boundary] * 5)

        with patch(
            "app.services.correlation_engine.datetime"
        ) as mocked_datetime:
            mocked_datetime.now.return_value = boundary + timedelta(minutes=15)
            self.correlate(db, asset.ip_address)

        self.assertEqual(1, len(db.incidents))


if __name__ == "__main__":
    unittest.main()
