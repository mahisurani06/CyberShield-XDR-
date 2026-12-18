import unittest

from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.database.database import Base
from app.models.asset import Asset
from app.models.incident import Incident
from app.models.provider_identity import ProviderIdentity
from app.models.response_action import ResponseAction
from app.services.provider_identity import (
    ProviderIdentityValidationError,
    validate_identity_snapshot_immutable,
    validate_provider_identity,
)


class ProviderIdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(cls.engine)
        cls.session_factory = sessionmaker(bind=cls.engine)

    def setUp(self):
        self.db = self.session_factory()
        self.asset = Asset(
            hostname="endpoint-1",
            ip_address="192.0.2.10",
            operating_system="Linux",
            asset_type="Endpoint",
            owner="security",
        )
        self.db.add(self.asset)
        self.db.flush()
        self.identity = ProviderIdentity(
            asset_id=self.asset.id,
            provider_name="mde",
            tenant_or_environment="tenant-a",
            external_machine_id="machine-1",
            identity_type="MDE_MACHINE",
            state="ACTIVE",
            verification_status="VERIFIED",
            created_by="analyst",
            updated_by="analyst",
            identity_version=1,
        )
        self.db.add(self.identity)
        self.db.flush()

    def tearDown(self):
        self.db.rollback()
        self.db.close()

    def _action(self, **overrides):
        values = {
            "incident_id": 1,
            "action_type": "REQUEST_ISOLATION",
            "status": "APPROVED",
            "requested_by": "analyst",
            "target_asset_id": self.asset.id,
            "target_value": "legacy-value",
            "idempotency_key": "key-1",
            "provider_name": "mde",
            "provider_tenant_or_environment": "tenant-a",
            "external_machine_id": "machine-1",
            "identity_mapping_id": self.identity.id,
            "identity_version": 1,
        }
        values.update(overrides)
        return ResponseAction(**values)

    def test_provider_identity_has_required_mapping_fields(self):
        self.assertEqual(self.asset.id, self.identity.asset_id)
        self.assertEqual("mde", self.identity.provider_name)
        self.assertEqual("tenant-a", self.identity.tenant_or_environment)
        self.assertEqual("machine-1", self.identity.external_machine_id)

    def test_external_identity_key_is_unique(self):
        duplicate = ProviderIdentity(
            asset_id=self.asset.id,
            provider_name="mde",
            tenant_or_environment="tenant-a",
            external_machine_id="machine-1",
            identity_type="MDE_MACHINE",
            created_by="analyst",
            updated_by="analyst",
        )
        self.db.add(duplicate)
        with self.assertRaises(IntegrityError):
            self.db.flush()
        self.db.rollback()

    def test_active_mde_identity_is_unique_per_asset_and_tenant(self):
        second = ProviderIdentity(
            asset_id=self.asset.id,
            provider_name="mde",
            tenant_or_environment="tenant-a",
            external_machine_id="machine-2",
            identity_type="MDE_MACHINE",
            created_by="analyst",
            updated_by="analyst",
        )
        self.db.add(second)
        with self.assertRaises(IntegrityError):
            self.db.flush()
        self.db.rollback()

    def test_historical_identity_is_allowed(self):
        historical = ProviderIdentity(
            asset_id=self.asset.id,
            provider_name="mde",
            tenant_or_environment="tenant-a",
            external_machine_id="machine-2",
            identity_type="MDE_MACHINE",
            state="STALE",
            created_by="analyst",
            updated_by="analyst",
        )
        self.db.add(historical)
        self.db.flush()
        self.assertIsNotNone(historical.id)

    def test_validation_requires_active_verified_matching_identity(self):
        action = self._action()
        self.db.add(action)
        self.db.flush()
        self.assertIs(
            self.identity,
            validate_provider_identity(
                self.db,
                action,
                incident_asset_id=self.asset.id,
            ),
        )

        self.identity.state = "STALE"
        with self.assertRaises(ProviderIdentityValidationError):
            validate_provider_identity(self.db, action)

    def test_validation_rejects_snapshot_mismatch_and_incomplete_snapshot(self):
        action = self._action(external_machine_id="machine-other")
        self.db.add(action)
        self.db.flush()
        with self.assertRaises(ProviderIdentityValidationError):
            validate_provider_identity(self.db, action)

        action.external_machine_id = None
        with self.assertRaises(ProviderIdentityValidationError):
            validate_provider_identity(self.db, action)

    def test_validation_rejects_incident_target_mismatch(self):
        action = self._action(target_asset_id=self.asset.id + 1)
        self.db.add(action)
        self.db.flush()
        with self.assertRaises(ProviderIdentityValidationError):
            validate_provider_identity(
                self.db,
                action,
                incident_asset_id=self.asset.id,
            )

    def test_approved_snapshot_is_immutable(self):
        original = self._action()
        current = self._action(external_machine_id="machine-2")
        with self.assertRaises(ProviderIdentityValidationError):
            validate_identity_snapshot_immutable(original, current)

    def test_target_value_remains_non_authoritative(self):
        action = self._action(target_value="arbitrary-untrusted-value")
        self.db.add(action)
        self.db.flush()
        identity = validate_provider_identity(self.db, action)
        self.assertEqual("machine-1", identity.external_machine_id)
        self.assertEqual("arbitrary-untrusted-value", action.target_value)


if __name__ == "__main__":
    unittest.main()
