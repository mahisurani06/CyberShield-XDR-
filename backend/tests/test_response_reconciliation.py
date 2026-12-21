import asyncio
import json
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.database.database import (
    Base,
    _ensure_postgresql_reconciliation_constraint,
    _ensure_postgresql_reconciliation_index,
    _ensure_sqlite_reconciliation_index,
    _drop_legacy_postgresql_reconciliation_action_index,
    _drop_legacy_sqlite_reconciliation_action_index,
    ensure_response_action_reconciliation_schema,
)
from app.models.asset import Asset
from app.models.audit_log import AuditLog
from app.models.incident import Incident
from app.models.response_action import ResponseAction
from app.models.response_action_execution import ResponseActionExecution
from app.models.response_action_reconciliation import (
    ResponseActionReconciliation,
)
from app.models.user import User
from app.schemas.response_reconciliation import (
    ReconciliationDecision,
    ResponseActionReconciliationCreate,
)
from app.services import response_reconciliation as reconciliation_service
from app.services.response_reconciliation import create_reconciliation_record
from app.services.response_execution import execute_response_action
from app.services.response_providers import (
    ProviderExecutionTimeout,
    ResponseProviderRegistry,
)


class _CatalogResult:
    def __init__(self, row=None, scalar_value=False, rows=None):
        self.row = row
        self.scalar_value = scalar_value
        self.rows = rows

    def mappings(self):
        return self

    def first(self):
        return self.row

    def all(self):
        if self.rows is not None:
            return self.rows
        return [] if self.row is None else [self.row]

    def scalar(self):
        return self.scalar_value


class _PostgresqlConstraintConnection:
    def __init__(self, constraint=None, created_constraint=None):
        self.constraint = constraint
        self.created_constraint = created_constraint
        self.executed_ddl = []

    def execute(self, statement, _parameters=None):
        statement_text = str(statement)
        if "FROM pg_constraint c" in statement_text:
            return _CatalogResult(row=self.constraint)
        if "FROM pg_class relation" in statement_text:
            return _CatalogResult(scalar_value=False)
        if statement_text.startswith("ALTER TABLE"):
            self.executed_ddl.append(statement_text)
            self.constraint = self.created_constraint
            return _CatalogResult()
        raise AssertionError(f"Unexpected catalog query: {statement_text}")


class _PostgresqlIndexConnection:
    def __init__(self, index=None, created_index=None):
        self.index = index
        self.created_index = created_index
        self.executed_ddl = []
        self.catalog_lookup_names = []

    def execute(self, statement, parameters=None):
        statement_text = str(statement)
        if "FROM pg_class index_relation" in statement_text:
            self.catalog_lookup_names.append(parameters["index_name"])
            return _CatalogResult(row=self.index)
        if statement_text.startswith(("CREATE INDEX", "CREATE UNIQUE INDEX")):
            self.executed_ddl.append(statement_text)
            self.index = self.created_index
            return _CatalogResult()
        raise AssertionError(f"Unexpected catalog query: {statement_text}")


class _PostgresqlLegacyIndexConnection:
    def __init__(
        self,
        *,
        owner=None,
        constraint=None,
        index=None,
    ):
        self.owner = owner
        self.constraint = constraint
        self.index = index
        self.executed_ddl = []

    def execute(self, statement, _parameters=None):
        statement_text = str(statement)
        if "FROM pg_constraint constraint_row" in statement_text:
            return _CatalogResult(rows=[] if self.owner is None else [self.owner])
        if "FROM pg_constraint c" in statement_text:
            return _CatalogResult(row=self.constraint)
        if "FROM pg_class index_relation" in statement_text:
            return _CatalogResult(row=self.index)
        if statement_text.startswith(("ALTER TABLE", "DROP INDEX")):
            self.executed_ddl.append(statement_text)
            return _CatalogResult()
        raise AssertionError(f"Unexpected catalog query: {statement_text}")


class ResponseReconciliationTests(unittest.TestCase):
    _test_number = 0
    POSTGRES_CONSTRAINT_CASES = (
        {
            "constraint_name": "uq_response_action_reconciliations_id_action",
            "create_statement": (
                "ALTER TABLE response_action_reconciliations "
                "ADD CONSTRAINT uq_response_action_reconciliations_id_action "
                "UNIQUE (id, response_action_id)"
            ),
            "constraint_type": "u",
            "columns": ("id", "response_action_id"),
            "row": {
                "constraint_type": "u",
                "is_validated": True,
                "is_deferrable": False,
                "match_type": "s",
                "delete_action": "a",
                "update_action": "a",
                "constraint_columns": ["id", "response_action_id"],
                "references_same_table": False,
                "referenced_columns": [],
                "check_expression": None,
            },
        },
        {
            "constraint_name": (
                "fk_response_action_reconciliations_supersedes_same_action"
            ),
            "create_statement": (
                "ALTER TABLE response_action_reconciliations "
                "ADD CONSTRAINT "
                "fk_response_action_reconciliations_supersedes_same_action "
                "FOREIGN KEY (supersedes_reconciliation_id, "
                "response_action_id) "
                "REFERENCES response_action_reconciliations "
                "(id, response_action_id)"
            ),
            "constraint_type": "f",
            "columns": ("supersedes_reconciliation_id", "response_action_id"),
            "referenced_columns": ("id", "response_action_id"),
            "delete_action": "a",
            "update_action": "a",
            "row": {
                "constraint_type": "f",
                "is_validated": True,
                "is_deferrable": False,
                "match_type": "s",
                "delete_action": "a",
                "update_action": "a",
                "constraint_columns": [
                    "supersedes_reconciliation_id",
                    "response_action_id",
                ],
                "references_same_table": True,
                "referenced_columns": ["id", "response_action_id"],
                "check_expression": None,
            },
        },
        {
            "constraint_name": (
                "ck_response_action_reconciliations_predecessor_older"
            ),
            "create_statement": (
                "ALTER TABLE response_action_reconciliations "
                "ADD CONSTRAINT "
                "ck_response_action_reconciliations_predecessor_older "
                "CHECK (supersedes_reconciliation_id IS NULL OR "
                "supersedes_reconciliation_id < id)"
            ),
            "constraint_type": "c",
            "columns": ("supersedes_reconciliation_id", "id"),
            "check_expression": (
                "supersedes_reconciliation_id IS NULL OR "
                "supersedes_reconciliation_id < id"
            ),
            "row": {
                "constraint_type": "c",
                "is_validated": True,
                "is_deferrable": False,
                "match_type": "s",
                "delete_action": "a",
                "update_action": "a",
                "constraint_columns": ["id", "supersedes_reconciliation_id"],
                "references_same_table": False,
                "referenced_columns": [],
                "check_expression": (
                    "((supersedes_reconciliation_id IS NULL) OR "
                    "(supersedes_reconciliation_id < id))"
                ),
            },
        },
    )
    POSTGRES_INDEX_CASES = (
        {
            "index_name": (
                "uq_response_action_reconciliations_submission_key"
            ),
            "create_statement": (
                "CREATE UNIQUE INDEX "
                "uq_response_action_reconciliations_submission_key "
                "ON response_action_reconciliations (submission_key)"
            ),
            "columns": ("submission_key",),
            "predicate": None,
            "row": {
                "relation_kind": "i",
                "access_method": "btree",
                "targets_table": True,
                "is_unique": True,
                "is_valid": True,
                "is_ready": True,
                "is_live": True,
                "included_column_count": 0,
                "has_expressions": False,
                "key_columns": ["submission_key"],
                "predicate": None,
            },
            "incorrect_statement": (
                "CREATE INDEX "
                "uq_response_action_reconciliations_submission_key "
                "ON response_action_reconciliations (submission_key)"
            ),
        },
        {
            "index_name": "uq_response_action_reconciliations_root",
            "create_statement": (
                "CREATE UNIQUE INDEX "
                "uq_response_action_reconciliations_root "
                "ON response_action_reconciliations (response_action_id) "
                "WHERE supersedes_reconciliation_id IS NULL"
            ),
            "columns": ("response_action_id",),
            "predicate": "supersedes_reconciliation_id IS NULL",
            "row": {
                "relation_kind": "i",
                "access_method": "btree",
                "targets_table": True,
                "is_unique": True,
                "is_valid": True,
                "is_ready": True,
                "is_live": True,
                "included_column_count": 0,
                "has_expressions": False,
                "key_columns": ["response_action_id"],
                "predicate": (
                    "(supersedes_reconciliation_id IS NULL)"
                ),
            },
            "incorrect_statement": (
                "CREATE UNIQUE INDEX "
                "uq_response_action_reconciliations_root "
                "ON response_action_reconciliations "
                "(response_action_id, submission_key) "
                "WHERE supersedes_reconciliation_id IS NULL"
            ),
        },
        {
            "index_name": "uq_response_action_reconciliations_supersedes",
            "create_statement": (
                "CREATE UNIQUE INDEX "
                "uq_response_action_reconciliations_supersedes "
                "ON response_action_reconciliations "
                "(supersedes_reconciliation_id) "
                "WHERE supersedes_reconciliation_id IS NOT NULL"
            ),
            "columns": ("supersedes_reconciliation_id",),
            "predicate": "supersedes_reconciliation_id IS NOT NULL",
            "row": {
                "relation_kind": "i",
                "access_method": "btree",
                "targets_table": True,
                "is_unique": True,
                "is_valid": True,
                "is_ready": True,
                "is_live": True,
                "included_column_count": 0,
                "has_expressions": False,
                "key_columns": ["supersedes_reconciliation_id"],
                "predicate": (
                    "(supersedes_reconciliation_id IS NOT NULL)"
                ),
            },
            "incorrect_statement": (
                "CREATE UNIQUE INDEX "
                "uq_response_action_reconciliations_supersedes "
                "ON response_action_reconciliations "
                "(supersedes_reconciliation_id) "
                "WHERE supersedes_reconciliation_id IS NULL"
            ),
        },
    )
    POSTGRES_ORDINARY_INDEX_CASES = (
        {
            "index_name": (
                "ix_response_action_reconciliations_response_action_id"
            ),
            "create_statement": (
                "CREATE INDEX "
                "ix_response_action_reconciliations_response_action_id "
                "ON response_action_reconciliations (response_action_id)"
            ),
            "columns": ("response_action_id",),
            "predicate": None,
            "unique": False,
            "row": {
                "relation_kind": "i",
                "access_method": "btree",
                "targets_table": True,
                "is_unique": False,
                "is_valid": True,
                "is_ready": True,
                "is_live": True,
                "included_column_count": 0,
                "has_expressions": False,
                "key_columns": ["response_action_id"],
                "predicate": None,
            },
        },
        {
            "index_name": (
                "ix_response_action_reconciliations_response_action_execution_id"
            ),
            "create_statement": (
                "CREATE INDEX "
                "ix_response_action_reconciliations_response_action_execution_id "
                "ON response_action_reconciliations "
                "(response_action_execution_id)"
            ),
            "columns": ("response_action_execution_id",),
            "predicate": None,
            "unique": False,
            "row": {
                "relation_kind": "i",
                "access_method": "btree",
                "targets_table": True,
                "is_unique": False,
                "is_valid": True,
                "is_ready": True,
                "is_live": True,
                "included_column_count": 0,
                "has_expressions": False,
                "key_columns": ["response_action_execution_id"],
                "predicate": None,
            },
        },
        {
            "index_name": (
                "ix_response_action_reconciliations_administrator_id"
            ),
            "create_statement": (
                "CREATE INDEX "
                "ix_response_action_reconciliations_administrator_id "
                "ON response_action_reconciliations (administrator_id)"
            ),
            "columns": ("administrator_id",),
            "predicate": None,
            "unique": False,
            "row": {
                "relation_kind": "i",
                "access_method": "btree",
                "targets_table": True,
                "is_unique": False,
                "is_valid": True,
                "is_ready": True,
                "is_live": True,
                "included_column_count": 0,
                "has_expressions": False,
                "key_columns": ["administrator_id"],
                "predicate": None,
            },
        },
    )
    SQLITE_INDEX_CASES = POSTGRES_INDEX_CASES

    @classmethod
    def setUpClass(cls):
        cls.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(cls.engine)
        cls.session_factory = sessionmaker(bind=cls.engine)

    def setUp(self):
        type(self)._test_number += 1
        self.test_number = type(self)._test_number
        self.db = self.session_factory()
        asset = Asset(
            hostname="endpoint-1",
            ip_address=f"192.0.2.{self.test_number}",
            operating_system="Linux",
            asset_type="Endpoint",
            owner="security",
        )
        self.db.add(asset)
        self.db.flush()
        incident = Incident(
            title="Test incident",
            description="Test incident description",
            severity="High",
            status="Open",
            asset_id=asset.id,
            assigned_to=f"analyst-{self.test_number}@example.com",
        )
        self.db.add(incident)
        self.db.flush()
        self.action = ResponseAction(
            incident_id=incident.id,
            action_type="REQUEST_ISOLATION",
            status="RUNNING",
            requested_by=f"analyst-{self.test_number}@example.com",
            target_asset_id=asset.id,
            idempotency_key=f"reconciliation-test-{self.test_number}",
            started_at=datetime.utcnow(),
            result='{"outcome_known": false}',
            error_message="Action outcome unknown",
        )
        self.administrator = User(
            full_name="Security Administrator",
            email=f"admin-{self.test_number}@example.com",
            password="test-password-hash",
            role="admin",
        )
        self.db.add_all([self.action, self.administrator])
        self.db.flush()
        now = datetime.utcnow()
        self.execution_attempt = ResponseActionExecution(
            response_action_id=self.action.id,
            attempt_number=1,
            execution_attempt_id=f"execution-{self.test_number}",
            worker_id=f"worker-{self.test_number}",
            status="UNCERTAIN",
            claimed_at=now - timedelta(minutes=2),
            lease_expires_at=now - timedelta(minutes=1),
            last_heartbeat_at=now - timedelta(minutes=1),
            started_at=now - timedelta(minutes=2),
            completed_at=None,
            outcome_known=False,
            retryable=False,
            result='{"outcome_known": false}',
            error_code="TIMEOUT",
            error_message="Provider outcome unknown",
        )
        self.db.add(self.execution_attempt)
        self.db.flush()
        self.db.commit()

    def tearDown(self):
        self.db.rollback()
        self.db.close()

    def request(self, decision=ReconciliationDecision.UNRESOLVED, **overrides):
        values = {
            "decision": decision,
            "submission_key": uuid4(),
            "reason": "Reviewed the provider-side audit record",
            "evidence_type": "PROVIDER_AUDIT",
            "evidence_reference": "provider-event-123",
            "evidence_details": "The provider event was reviewed.",
        }
        values.update(overrides)
        return ResponseActionReconciliationCreate(**values)

    def _ensure_postgresql_constraint(self, connection, constraint_case):
        options = {
            key: value
            for key, value in constraint_case.items()
            if key not in {"row"}
        }
        _ensure_postgresql_reconciliation_constraint(
            connection,
            **options,
        )

    def test_postgresql_migration_accepts_matching_constraints(self):
        for constraint_case in self.POSTGRES_CONSTRAINT_CASES:
            with self.subTest(constraint=constraint_case["constraint_name"]):
                connection = _PostgresqlConstraintConnection(
                    constraint=constraint_case["row"],
                )
                self._ensure_postgresql_constraint(
                    connection,
                    constraint_case,
                )
                self.assertEqual([], connection.executed_ddl)

    def test_postgresql_migration_rejects_incorrect_same_name_constraints(self):
        for constraint_case in self.POSTGRES_CONSTRAINT_CASES:
            invalid_definitions = []
            incorrect_type = dict(constraint_case["row"])
            incorrect_type["constraint_type"] = "x"
            invalid_definitions.append(("type", incorrect_type))

            incorrect_deferrability = dict(constraint_case["row"])
            incorrect_deferrability["is_deferrable"] = True
            invalid_definitions.append(
                ("deferrability", incorrect_deferrability)
            )

            incorrect_columns = dict(constraint_case["row"])
            incorrect_columns["constraint_columns"] = ["unexpected_column"]
            invalid_definitions.append(("columns", incorrect_columns))

            if constraint_case["constraint_type"] == "f":
                incorrect_match_type = dict(constraint_case["row"])
                incorrect_match_type["match_type"] = "f"
                invalid_definitions.append(
                    ("match type", incorrect_match_type)
                )
                incorrect_delete_action = dict(constraint_case["row"])
                incorrect_delete_action["delete_action"] = "c"
                invalid_definitions.append(
                    ("delete action", incorrect_delete_action)
                )
                incorrect_update_action = dict(constraint_case["row"])
                incorrect_update_action["update_action"] = "r"
                invalid_definitions.append(
                    ("update action", incorrect_update_action)
                )
                incorrect_reference = dict(constraint_case["row"])
                incorrect_reference["referenced_columns"] = ["unexpected_column"]
                invalid_definitions.append(
                    ("referenced columns", incorrect_reference)
                )
                incorrect_target = dict(constraint_case["row"])
                incorrect_target["references_same_table"] = False
                invalid_definitions.append(
                    ("referenced table", incorrect_target)
                )

            if constraint_case["constraint_type"] == "c":
                incorrect_expressions = (
                    "true",
                    "supersedes_reconciliation_id IS NULL AND "
                    "supersedes_reconciliation_id < id",
                    "supersedes_reconciliation_id IS NULL OR "
                    "(supersedes_reconciliation_id < id AND id > 0)",
                    "(supersedes_reconciliation_id IS NULL OR "
                    "supersedes_reconciliation_id < id) AND id > 0",
                    "supersedes_reconciliation_id IS NULL OR "
                    "supersedes_reconciliation_id <= id",
                )
                for expression in incorrect_expressions:
                    incorrect_check = dict(constraint_case["row"])
                    incorrect_check["check_expression"] = expression
                    invalid_definitions.append(
                        ("check expression", incorrect_check)
                    )

            for definition_name, incorrect in invalid_definitions:
                with self.subTest(
                    constraint=constraint_case["constraint_name"],
                    mismatch=definition_name,
                ):
                    connection = _PostgresqlConstraintConnection(
                        constraint=incorrect,
                    )
                    with self.assertRaisesRegex(
                        RuntimeError,
                        "has an incorrect definition",
                    ):
                        self._ensure_postgresql_constraint(
                            connection,
                            constraint_case,
                        )
                    self.assertEqual([], connection.executed_ddl)

    def test_postgresql_migration_creates_missing_constraints_idempotently(self):
        for constraint_case in self.POSTGRES_CONSTRAINT_CASES:
            with self.subTest(constraint=constraint_case["constraint_name"]):
                connection = _PostgresqlConstraintConnection(
                    created_constraint=constraint_case["row"],
                )
                self._ensure_postgresql_constraint(
                    connection,
                    constraint_case,
                )
                self._ensure_postgresql_constraint(
                    connection,
                    constraint_case,
                )
                self.assertEqual(1, len(connection.executed_ddl))

    def test_postgresql_index_migration_accepts_matching_definitions(self):
        for index_case in self.POSTGRES_INDEX_CASES:
            with self.subTest(index=index_case["index_name"]):
                connection = _PostgresqlIndexConnection(
                    index=index_case["row"],
                )
                self._ensure_postgresql_index(connection, index_case)
                self.assertEqual([], connection.executed_ddl)

    def test_postgresql_index_migration_rejects_incorrect_same_name_indexes(self):
        for index_case in self.POSTGRES_INDEX_CASES:
            invalid_definitions = (
                ("target table", "targets_table", False),
                ("uniqueness", "is_unique", False),
                ("access method", "access_method", "hash"),
                ("validity", "is_valid", False),
                ("readiness", "is_ready", False),
                ("liveness", "is_live", False),
                ("included columns", "included_column_count", 1),
                ("expression key", "has_expressions", True),
                ("key columns", "key_columns", ["unexpected_column"]),
            )
            for mismatch, key, value in invalid_definitions:
                with self.subTest(index=index_case["index_name"], mismatch=mismatch):
                    incorrect = dict(index_case["row"])
                    incorrect[key] = value
                    connection = _PostgresqlIndexConnection(index=incorrect)
                    with self.assertRaisesRegex(
                        RuntimeError,
                        "has an incorrect definition",
                    ):
                        self._ensure_postgresql_index(connection, index_case)
                    self.assertEqual([], connection.executed_ddl)

            if index_case["predicate"] is None:
                incorrect_predicates = (
                    "supersedes_reconciliation_id IS NULL",
                )
            elif "root" in index_case["index_name"]:
                incorrect_predicates = (
                    "supersedes_reconciliation_id IS NOT NULL",
                    "supersedes_reconciliation_id IS NULL OR "
                    "response_action_id > 0",
                )
            else:
                incorrect_predicates = (
                    "supersedes_reconciliation_id IS NULL",
                    "supersedes_reconciliation_id IS NOT NULL AND "
                    "response_action_id > 0",
                )
            for predicate in incorrect_predicates:
                with self.subTest(
                    index=index_case["index_name"],
                    mismatch="predicate",
                    predicate=predicate,
                ):
                    incorrect = dict(index_case["row"])
                    incorrect["predicate"] = predicate
                    connection = _PostgresqlIndexConnection(index=incorrect)
                    with self.assertRaisesRegex(
                        RuntimeError,
                        "has an incorrect definition",
                    ):
                        self._ensure_postgresql_index(connection, index_case)
                    self.assertEqual([], connection.executed_ddl)

    def test_postgresql_index_migration_creates_missing_indexes_idempotently(self):
        for index_case in self.POSTGRES_INDEX_CASES:
            with self.subTest(index=index_case["index_name"]):
                connection = _PostgresqlIndexConnection(
                    created_index=index_case["row"],
                )
                self._ensure_postgresql_index(connection, index_case)
                self._ensure_postgresql_index(connection, index_case)
                self.assertEqual(1, len(connection.executed_ddl))

    def test_postgresql_ordinary_indexes_accept_matching_definitions(self):
        for index_case in self.POSTGRES_ORDINARY_INDEX_CASES:
            with self.subTest(index=index_case["index_name"]):
                connection = _PostgresqlIndexConnection(
                    index=index_case["row"],
                )
                self._ensure_postgresql_index(connection, index_case)
                self.assertEqual([], connection.executed_ddl)

    def test_postgresql_ordinary_indexes_reject_incorrect_definitions(self):
        invalid_definitions = (
            ("target table", "targets_table", False),
            ("uniqueness", "is_unique", True),
            ("validity", "is_valid", False),
            ("access method", "access_method", "hash"),
            ("key columns", "key_columns", ["unexpected_column"]),
        )
        for index_case in self.POSTGRES_ORDINARY_INDEX_CASES:
            for mismatch, key, value in invalid_definitions:
                with self.subTest(
                    index=index_case["index_name"],
                    mismatch=mismatch,
                ):
                    incorrect = dict(index_case["row"])
                    incorrect[key] = value
                    connection = _PostgresqlIndexConnection(index=incorrect)
                    with self.assertRaisesRegex(
                        RuntimeError,
                        "has an incorrect definition",
                    ):
                        self._ensure_postgresql_index(connection, index_case)
                    self.assertEqual([], connection.executed_ddl)

    def test_postgresql_ordinary_indexes_create_missing_once(self):
        for index_case in self.POSTGRES_ORDINARY_INDEX_CASES:
            with self.subTest(index=index_case["index_name"]):
                connection = _PostgresqlIndexConnection(
                    created_index=index_case["row"],
                )
                self._ensure_postgresql_index(connection, index_case)
                self._ensure_postgresql_index(connection, index_case)
                self.assertEqual(1, len(connection.executed_ddl))
                expected_statement = (
                    f"CREATE INDEX {index_case['index_name']} "
                    "ON response_action_reconciliations "
                    f"({', '.join(index_case['columns'])})"
                )
                self.assertEqual(
                    expected_statement,
                    index_case["create_statement"],
                )
                self.assertEqual([expected_statement], connection.executed_ddl)
                self.assertEqual(
                    [index_case["index_name"]] * 3,
                    connection.catalog_lookup_names,
                )
                self.assertFalse(index_case["row"]["is_unique"])
                self.assertEqual(
                    list(index_case["columns"]),
                    index_case["row"]["key_columns"],
                )

    def test_sqlite_index_migration_accepts_matching_definitions(self):
        for index_case in self.SQLITE_INDEX_CASES:
            with self.subTest(index=index_case["index_name"]):
                engine = self._sqlite_index_test_engine()
                try:
                    with engine.begin() as connection:
                        connection.execute(text(index_case["create_statement"]))
                        self._ensure_sqlite_index(connection, index_case)
                finally:
                    engine.dispose()

    def test_sqlite_index_migration_rejects_incorrect_same_name_indexes(self):
        for index_case in self.SQLITE_INDEX_CASES:
            with self.subTest(index=index_case["index_name"]):
                engine = self._sqlite_index_test_engine()
                try:
                    with engine.begin() as connection:
                        connection.execute(
                            text(index_case["incorrect_statement"])
                        )
                        with self.assertRaisesRegex(
                            RuntimeError,
                            "SQLite reconciliation index .*incorrect definition",
                        ):
                            self._ensure_sqlite_index(connection, index_case)
                finally:
                    engine.dispose()

    def test_sqlite_index_migration_creates_missing_indexes(self):
        for index_case in self.SQLITE_INDEX_CASES:
            with self.subTest(index=index_case["index_name"]):
                engine = self._sqlite_index_test_engine()
                try:
                    with engine.begin() as connection:
                        self._ensure_sqlite_index(connection, index_case)
                        self._ensure_sqlite_index(connection, index_case)
                finally:
                    engine.dispose()

    def _sqlite_index_test_engine(self):
        engine = create_engine("sqlite:///:memory:")
        with engine.begin() as connection:
            connection.execute(
                text(
                    "CREATE TABLE response_action_reconciliations ("
                    "id INTEGER, response_action_id INTEGER, "
                    "submission_key TEXT, "
                    "supersedes_reconciliation_id INTEGER)"
                )
            )
        return engine

    def _ensure_sqlite_index(self, connection, index_case):
        options = {
            key: value
            for key, value in index_case.items()
            if key not in {"row", "incorrect_statement"}
        }
        _ensure_sqlite_reconciliation_index(connection, **options)

    def _ensure_postgresql_index(self, connection, index_case):
        options = {
            key: value
            for key, value in index_case.items()
            if key not in {"row", "incorrect_statement"}
        }
        _ensure_postgresql_reconciliation_index(connection, **options)

    def test_decision_validation_accepts_only_supported_decisions(self):
        for decision in (
            "CONFIRMED_SUCCEEDED",
            "CONFIRMED_NO_EFFECT",
            "UNRESOLVED",
        ):
            with self.subTest(decision=decision):
                request = self.request(decision=decision)
                self.assertEqual(decision, request.decision.value)

        with self.assertRaises(ValidationError):
            self.request(decision="FAILED")

    def test_reason_must_contain_non_whitespace_text(self):
        with self.assertRaises(ValidationError):
            self.request(reason="   ")

    def test_evidence_requires_type_and_reference_or_details(self):
        with self.assertRaises(ValidationError):
            self.request(evidence_type=" ")
        with self.assertRaises(ValidationError):
            self.request(
                evidence_reference=" ",
                evidence_details=" ",
            )
        with self.assertRaises(ValidationError):
            self.request(evidence_reference="x" * 1001)

    def test_creation_links_action_attempt_and_administrator(self):
        original_result = self.execution_attempt.result
        original_error = self.execution_attempt.error_message
        original_started_at = self.execution_attempt.started_at
        original_completed_at = self.execution_attempt.completed_at
        original_action_result = self.action.result
        original_action_error = self.action.error_message
        original_action_started_at = self.action.started_at

        request = self.request(
            decision=ReconciliationDecision.CONFIRMED_SUCCEEDED
        )
        record = create_reconciliation_record(
            self.db,
            self.action,
            self.administrator,
            request,
            execution_attempt=self.execution_attempt,
        )
        self.db.flush()

        self.assertIsInstance(record, ResponseActionReconciliation)
        self.assertIs(record.response_action, self.action)
        self.assertIs(record.execution_attempt, self.execution_attempt)
        self.assertIs(record.administrator, self.administrator)
        self.assertEqual(self.action.id, record.response_action_id)
        self.assertEqual(
            self.execution_attempt.id,
            record.response_action_execution_id,
        )
        self.assertEqual(
            self.execution_attempt.execution_attempt_id,
            record.execution_attempt_id,
        )
        self.assertEqual(1, record.attempt_number)
        self.assertEqual(self.administrator.id, record.administrator_id)
        self.assertEqual(
            self.administrator.email,
            record.administrator_email,
        )
        self.assertEqual("Security Administrator", record.administrator_full_name)
        self.assertEqual("admin", record.administrator_role)
        self.assertEqual("CONFIRMED_SUCCEEDED", record.decision)
        self.assertEqual(
            str(request.submission_key),
            record.submission_key,
        )
        self.assertIsNone(record.supersedes_reconciliation_id)
        self.assertEqual("RUNNING", record.prior_action_status)
        self.assertEqual("UNCERTAIN", record.prior_execution_status)
        self.assertFalse(record.prior_outcome_known)
        self.assertFalse(record.prior_retryable)
        self.assertIsNotNone(record.reconciled_at)
        self.assertIsNone(record.execution_attempt.completed_at)
        self.assertNotEqual(
            record.reconciled_at,
            record.execution_attempt.completed_at,
        )
        self.assertEqual(original_result, self.execution_attempt.result)
        self.assertEqual(original_error, self.execution_attempt.error_message)
        self.assertEqual(original_started_at, self.execution_attempt.started_at)
        self.assertEqual(original_completed_at, self.execution_attempt.completed_at)
        self.assertEqual("UNCERTAIN", self.execution_attempt.status)
        self.assertFalse(self.execution_attempt.outcome_known)
        self.assertEqual("RUNNING", self.action.status)
        self.assertEqual(original_action_result, self.action.result)
        self.assertEqual(original_action_error, self.action.error_message)
        self.assertEqual(original_action_started_at, self.action.started_at)
        self.assertEqual(
            1,
            self.db.query(ResponseActionReconciliation).filter(
                ResponseActionReconciliation.response_action_id
                == self.action.id
            ).count(),
        )
        audit = self.db.query(AuditLog).filter(
            AuditLog.user_email == self.administrator.email
        ).one()
        self.assertEqual(self.administrator.email, audit.user_email)
        self.assertEqual(
            "Response action reconciliation recorded",
            audit.action,
        )

    def test_database_rejects_cross_action_predecessor_reference(self):
        engine = create_engine("sqlite:///:memory:")

        def enable_foreign_keys(connection, _record):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        event.listen(engine, "connect", enable_foreign_keys)
        Base.metadata.create_all(engine)
        db = sessionmaker(bind=engine)()
        try:
            asset = Asset(
                hostname="cross-action-endpoint",
                ip_address="192.0.2.240",
                operating_system="Linux",
                asset_type="Endpoint",
                owner="security",
            )
            db.add(asset)
            db.flush()
            incident = Incident(
                title="Cross-action test",
                description="Cross-action test",
                severity="High",
                status="Open",
                asset_id=asset.id,
                assigned_to="analyst@example.com",
            )
            db.add(incident)
            db.flush()
            action_a = ResponseAction(
                incident_id=incident.id,
                action_type="REQUEST_ISOLATION",
                status="RUNNING",
                requested_by="analyst@example.com",
                idempotency_key="cross-action-a",
            )
            action_b = ResponseAction(
                incident_id=incident.id,
                action_type="REQUEST_ISOLATION",
                status="RUNNING",
                requested_by="analyst@example.com",
                idempotency_key="cross-action-b",
            )
            administrator = User(
                full_name="Security Administrator",
                email="cross-action-admin@example.com",
                password="test-password-hash",
                role="admin",
            )
            db.add_all([action_a, action_b, administrator])
            db.flush()

            root = ResponseActionReconciliation(
                response_action_id=action_a.id,
                administrator_id=administrator.id,
                administrator_email=administrator.email,
                administrator_full_name=administrator.full_name,
                administrator_role=administrator.role,
                decision="UNRESOLVED",
                submission_key=str(uuid4()),
                reason="Reviewed provider evidence",
                evidence_type="PROVIDER_AUDIT",
                prior_action_status="RUNNING",
            )
            db.add(root)
            db.flush()

            cross_action_child = ResponseActionReconciliation(
                response_action_id=action_b.id,
                supersedes_reconciliation_id=root.id,
                administrator_id=administrator.id,
                administrator_email=administrator.email,
                administrator_full_name=administrator.full_name,
                administrator_role=administrator.role,
                decision="UNRESOLVED",
                submission_key=str(uuid4()),
                reason="Reviewed additional provider evidence",
                evidence_type="PROVIDER_AUDIT",
                prior_action_status="RUNNING",
            )
            db.add(cross_action_child)
            with self.assertRaises(IntegrityError):
                db.flush()
        finally:
            db.rollback()
            db.close()
            engine.dispose()

    def test_creation_supports_action_without_execution_row(self):
        self.db.delete(self.execution_attempt)
        self.action.result = (
            '{"outcome_known": false, "retryable": false, '
            '"completed_at": null}'
        )
        self.db.flush()

        record = create_reconciliation_record(
            self.db,
            self.action,
            self.administrator,
            self.request(),
        )
        self.db.flush()

        self.assertIs(record.response_action, self.action)
        self.assertIsNone(record.execution_attempt)
        self.assertIsNone(record.response_action_execution_id)
        self.assertIsNone(record.execution_attempt_id)
        self.assertIsNone(record.prior_execution_status)

    def test_creation_rejects_non_administrator_and_mismatched_attempt(self):
        analyst = User(
            full_name="Analyst",
            email=f"non-admin-{self.test_number}@example.com",
            password="test-password-hash",
            role="analyst",
        )
        self.db.add(analyst)
        self.db.flush()

        with self.assertRaises(ValueError):
            create_reconciliation_record(
                self.db,
                self.action,
                analyst,
                self.request(),
                execution_attempt=self.execution_attempt,
            )

    def test_new_attempt_after_action_lock_blocks_reconciliation(self):
        original_lock_action = reconciliation_service._lock_action
        original_lock_attempts = (
            reconciliation_service._lock_execution_attempts
        )
        lock_order = []
        inserted_attempt = ResponseActionExecution(
            response_action_id=self.action.id,
            attempt_number=2,
            execution_attempt_id=f"racing-{self.test_number}",
            worker_id=f"racing-worker-{self.test_number}",
            status="CLAIMED",
            claimed_at=datetime.utcnow(),
            lease_expires_at=datetime.utcnow() + timedelta(minutes=1),
            last_heartbeat_at=datetime.utcnow(),
            outcome_known=False,
            retryable=False,
        )

        def lock_then_insert(db, action_id):
            lock_order.append("action")
            action = original_lock_action(db, action_id)
            db.add(inserted_attempt)
            db.flush()
            return action

        def lock_attempts(db, action_id):
            lock_order.append("attempts")
            return original_lock_attempts(db, action_id)

        with patch(
            "app.services.response_reconciliation._lock_action",
            side_effect=lock_then_insert,
        ), patch(
            "app.services.response_reconciliation._lock_execution_attempts",
            side_effect=lock_attempts,
        ):
            with self.assertRaisesRegex(
                ValueError,
                "Another unresolved execution attempt",
            ):
                create_reconciliation_record(
                    self.db,
                    self.action,
                    self.administrator,
                    self.request(),
                    execution_attempt=self.execution_attempt,
                )

        self.assertEqual(["action", "attempts"], lock_order)
        self.assertEqual(
            0,
            self.db.query(ResponseActionReconciliation).filter(
                ResponseActionReconciliation.response_action_id
                == self.action.id
            ).count(),
        )
        self.assertEqual(
            0,
            self.db.query(AuditLog).filter(
                AuditLog.user_email == self.administrator.email
            ).count(),
        )

        other_action = ResponseAction(
            incident_id=self.action.incident_id,
            action_type="REQUEST_ISOLATION",
            status="RUNNING",
            requested_by=f"analyst-{self.test_number}@example.com",
            idempotency_key=f"other-action-{self.test_number}",
        )
        self.db.add(other_action)
        self.db.flush()

        with self.assertRaises(ValueError):
            create_reconciliation_record(
                self.db,
                other_action,
                self.administrator,
                self.request(),
                execution_attempt=self.execution_attempt,
            )

    def test_active_worker_lease_prevents_reconciliation(self):
        self.execution_attempt.status = "RUNNING"
        self.execution_attempt.lease_expires_at = (
            datetime.utcnow() + timedelta(minutes=1)
        )
        self.db.flush()

        with self.assertRaisesRegex(
            ValueError,
            "active worker lease",
        ):
            create_reconciliation_record(
                self.db,
                self.action,
                self.administrator,
                self.request(),
                execution_attempt=self.execution_attempt,
            )

        self.execution_attempt.status = "UNCERTAIN"
        sibling = ResponseActionExecution(
            response_action_id=self.action.id,
            attempt_number=2,
            execution_attempt_id=f"active-sibling-{self.test_number}",
            worker_id=f"active-worker-{self.test_number}",
            status="RUNNING",
            claimed_at=datetime.utcnow(),
            lease_expires_at=datetime.utcnow() + timedelta(minutes=1),
            last_heartbeat_at=datetime.utcnow(),
            outcome_known=False,
            retryable=False,
        )
        self.db.add(sibling)
        self.db.flush()

        with self.assertRaisesRegex(
            ValueError,
            "Another unresolved execution attempt",
        ):
            create_reconciliation_record(
                self.db,
                self.action,
                self.administrator,
                self.request(),
                execution_attempt=self.execution_attempt,
            )

        self.assertEqual(
            0,
            self.db.query(ResponseActionReconciliation).filter(
                ResponseActionReconciliation.response_action_id
                == self.action.id
            ).count(),
        )
        self.assertEqual(
            0,
            self.db.query(AuditLog).filter(
                AuditLog.user_email == self.administrator.email
            ).count(),
        )

    def test_expired_running_lease_is_atomically_marked_uncertain(self):
        self.execution_attempt.status = "RUNNING"
        self.execution_attempt.lease_expires_at = (
            datetime.utcnow() - timedelta(seconds=1)
        )
        original_result = self.execution_attempt.result
        original_error = self.execution_attempt.error_message
        original_outcome_known = self.execution_attempt.outcome_known
        original_retryable = self.execution_attempt.retryable
        original_started_at = self.execution_attempt.started_at
        original_completed_at = self.execution_attempt.completed_at
        self.db.flush()

        record = create_reconciliation_record(
            self.db,
            self.action,
            self.administrator,
            self.request(),
            execution_attempt=self.execution_attempt,
        )

        self.assertEqual("UNCERTAIN", self.execution_attempt.status)
        self.assertEqual("RUNNING", record.prior_execution_status)
        self.assertEqual(original_result, self.execution_attempt.result)
        self.assertEqual(original_error, self.execution_attempt.error_message)
        self.assertEqual(
            original_outcome_known,
            self.execution_attempt.outcome_known,
        )
        self.assertEqual(original_retryable, self.execution_attempt.retryable)
        self.assertEqual(original_started_at, self.execution_attempt.started_at)
        self.assertEqual(
            original_completed_at,
            self.execution_attempt.completed_at,
        )
        self.assertIsNone(record.execution_attempt.completed_at)
        self.assertEqual("RUNNING", self.action.status)

    def test_expired_attempt_completed_at_race_rejects_without_history_or_audit(self):
        self.execution_attempt.status = "RUNNING"
        self.execution_attempt.lease_expires_at = (
            datetime.utcnow() - timedelta(seconds=1)
        )
        self.db.flush()
        original_execute = self.db.execute
        injected_completion = False

        def complete_before_conditional_update(statement, *args, **kwargs):
            nonlocal injected_completion
            if (
                not injected_completion
                and getattr(statement, "is_update", False)
                and statement.table.name == "response_action_executions"
            ):
                injected_completion = True
                original_execute(
                    text(
                        "UPDATE response_action_executions "
                        "SET completed_at = :completed_at WHERE id = :id"
                    ),
                    {
                        "completed_at": datetime.utcnow(),
                        "id": self.execution_attempt.id,
                    },
                )
            return original_execute(statement, *args, **kwargs)

        with patch.object(
            self.db,
            "execute",
            side_effect=complete_before_conditional_update,
        ):
            with self.assertRaisesRegex(
                ValueError,
                "changed before it could be reconciled",
            ):
                create_reconciliation_record(
                    self.db,
                    self.action,
                    self.administrator,
                    self.request(),
                    execution_attempt=self.execution_attempt,
                )

        self.assertTrue(injected_completion)
        self.assertEqual(
            0,
            self.db.query(ResponseActionReconciliation).filter(
                ResponseActionReconciliation.response_action_id
                == self.action.id
            ).count(),
        )
        self.assertEqual(
            0,
            self.db.query(AuditLog).filter(
                AuditLog.user_email == self.administrator.email
            ).count(),
        )
        self.db.rollback()

    def test_expired_claimed_attempt_cannot_be_reconciled(self):
        self.execution_attempt.status = "CLAIMED"
        self.execution_attempt.lease_expires_at = (
            datetime.utcnow() - timedelta(seconds=1)
        )
        self.db.flush()

        with self.assertRaisesRegex(ValueError, "Claimed attempts"):
            create_reconciliation_record(
                self.db,
                self.action,
                self.administrator,
                self.request(),
                execution_attempt=self.execution_attempt,
            )

        self.assertEqual("CLAIMED", self.execution_attempt.status)
        self.assertEqual(
            0,
            self.db.query(ResponseActionReconciliation).filter(
                ResponseActionReconciliation.response_action_id
                == self.action.id
            ).count(),
        )

    def test_terminal_action_cannot_be_reconciled(self):
        self.action.status = "SUCCEEDED"
        self.action.completed_at = datetime.utcnow()
        self.db.flush()

        with self.assertRaisesRegex(ValueError, "unresolved running"):
            create_reconciliation_record(
                self.db,
                self.action,
                self.administrator,
                self.request(),
                execution_attempt=self.execution_attempt,
            )

        self.assertEqual(
            0,
            self.db.query(ResponseActionReconciliation).filter(
                ResponseActionReconciliation.response_action_id
                == self.action.id
            ).count(),
        )

    def test_completed_attempt_cannot_be_reconciled_as_uncertain(self):
        self.execution_attempt.completed_at = datetime.utcnow()
        self.db.flush()

        with self.assertRaisesRegex(ValueError, "Completed execution attempts"):
            create_reconciliation_record(
                self.db,
                self.action,
                self.administrator,
                self.request(),
                execution_attempt=self.execution_attempt,
            )

        self.assertEqual("UNCERTAIN", self.execution_attempt.status)
        self.assertEqual(
            0,
            self.db.query(ResponseActionReconciliation).filter(
                ResponseActionReconciliation.response_action_id
                == self.action.id
            ).count(),
        )

    def test_same_submission_is_idempotent_and_key_reuse_is_rejected(self):
        request = self.request()
        record = create_reconciliation_record(
            self.db,
            self.action,
            self.administrator,
            request,
            execution_attempt=self.execution_attempt,
        )

        retry = create_reconciliation_record(
            self.db,
            self.action,
            self.administrator,
            request,
            execution_attempt=self.execution_attempt,
        )
        self.assertEqual(record.id, retry.id)

        with self.assertRaisesRegex(ValueError, "different request"):
            create_reconciliation_record(
                self.db,
                self.action,
                self.administrator,
                self.request(
                    decision=ReconciliationDecision.CONFIRMED_SUCCEEDED,
                    submission_key=request.submission_key,
                ),
                execution_attempt=self.execution_attempt,
            )

        self.assertEqual(
            1,
            self.db.query(ResponseActionReconciliation).filter(
                ResponseActionReconciliation.response_action_id
                == self.action.id
            ).count(),
        )
        self.assertEqual(
            1,
            self.db.query(AuditLog).filter(
                AuditLog.user_email == self.administrator.email
            ).count(),
        )

    def test_unresolved_record_can_be_followed_by_a_new_append_only_review(self):
        first = create_reconciliation_record(
            self.db,
            self.action,
            self.administrator,
            self.request(),
            execution_attempt=self.execution_attempt,
        )
        second = create_reconciliation_record(
            self.db,
            self.action,
            self.administrator,
            self.request(expected_previous_reconciliation_id=first.id),
            execution_attempt=self.execution_attempt,
        )
        third = create_reconciliation_record(
            self.db,
            self.action,
            self.administrator,
            self.request(
                decision=ReconciliationDecision.CONFIRMED_NO_EFFECT,
                expected_previous_reconciliation_id=second.id,
            ),
            execution_attempt=self.execution_attempt,
        )

        self.assertEqual(first.id, second.supersedes_reconciliation_id)
        self.assertEqual(second.id, third.supersedes_reconciliation_id)
        self.assertEqual("UNRESOLVED", first.decision)
        self.assertEqual("UNRESOLVED", second.decision)
        self.assertEqual("CONFIRMED_NO_EFFECT", third.decision)
        self.assertEqual(
            [first.id, second.id, third.id],
            [
                record.id
                for record in self.db.query(ResponseActionReconciliation)
                .filter(
                    ResponseActionReconciliation.response_action_id
                    == self.action.id
                )
                .order_by(ResponseActionReconciliation.id)
            ],
        )

    def test_stale_followup_submission_is_rejected(self):
        first = create_reconciliation_record(
            self.db,
            self.action,
            self.administrator,
            self.request(),
            execution_attempt=self.execution_attempt,
        )
        create_reconciliation_record(
            self.db,
            self.action,
            self.administrator,
            self.request(
                expected_previous_reconciliation_id=first.id,
            ),
            execution_attempt=self.execution_attempt,
        )

        with self.assertRaisesRegex(ValueError, "history changed"):
            create_reconciliation_record(
                self.db,
                self.action,
                self.administrator,
                self.request(
                    expected_previous_reconciliation_id=first.id,
                ),
                execution_attempt=self.execution_attempt,
            )

    def test_confirmed_record_cannot_be_superseded(self):
        first = create_reconciliation_record(
            self.db,
            self.action,
            self.administrator,
            self.request(
                decision=ReconciliationDecision.CONFIRMED_SUCCEEDED,
            ),
            execution_attempt=self.execution_attempt,
        )

        with self.assertRaisesRegex(ValueError, "cannot be superseded"):
            create_reconciliation_record(
                self.db,
                self.action,
                self.administrator,
                self.request(
                    expected_previous_reconciliation_id=first.id,
                ),
                execution_attempt=self.execution_attempt,
            )

    def test_new_reconciliation_rejects_malformed_existing_chain(self):
        record = create_reconciliation_record(
            self.db,
            self.action,
            self.administrator,
            self.request(),
            execution_attempt=self.execution_attempt,
        )
        self.db.commit()
        self.db.execute(text("PRAGMA ignore_check_constraints = ON"))
        self.db.execute(
            text(
                "UPDATE response_action_reconciliations "
                "SET supersedes_reconciliation_id = id WHERE id = :id"
            ),
            {"id": record.id},
        )
        self.db.commit()

        with self.assertRaisesRegex(ValueError, "self-reference"):
            create_reconciliation_record(
                self.db,
                self.action,
                self.administrator,
                self.request(),
                execution_attempt=self.execution_attempt,
            )

        self.db.rollback()
        self.assertEqual(
            1,
            self.db.query(ResponseActionReconciliation).filter(
                ResponseActionReconciliation.response_action_id
                == self.action.id
            ).count(),
        )

    def test_forward_predecessor_is_rejected_before_history_traversal(self):
        root = create_reconciliation_record(
            self.db,
            self.action,
            self.administrator,
            self.request(),
            execution_attempt=self.execution_attempt,
        )
        successor = create_reconciliation_record(
            self.db,
            self.action,
            self.administrator,
            self.request(expected_previous_reconciliation_id=root.id),
            execution_attempt=self.execution_attempt,
        )
        self.db.commit()
        self.db.execute(text("PRAGMA ignore_check_constraints = ON"))
        self.db.execute(
            text(
                "UPDATE response_action_reconciliations "
                "SET supersedes_reconciliation_id = :successor_id "
                "WHERE id = :root_id"
            ),
            {"successor_id": successor.id, "root_id": root.id},
        )
        self.db.commit()

        with self.assertRaisesRegex(
            ValueError,
            f"record {root.id} points forward to {successor.id}",
        ):
            reconciliation_service._lock_and_validate_reconciliation_history(
                self.db,
                self.action.id,
            )

        self.db.rollback()

    def test_direct_execution_serialization_is_accepted_as_uncertain(self):
        self.db.delete(self.execution_attempt)
        self.action.status = "APPROVED"
        self.action.approved_by = self.administrator.email
        self.action.approved_at = datetime.utcnow()
        self.db.flush()

        class TimeoutProvider:
            provider_name = "mock"
            provider_type = "mock"

            def __init__(self):
                self.calls = 0

            def supports(self, action_type):
                return action_type == "REQUEST_ISOLATION"

            def execute(self, request):
                self.calls += 1
                raise ProviderExecutionTimeout()

        provider = TimeoutProvider()
        registry = ResponseProviderRegistry()
        registry.register(provider)
        with patch(
            "app.services.response_execution.RESPONSE_ENABLED_PROVIDERS",
            frozenset({"mock"}),
        ), patch(
            "app.services.response_execution.MDE_PROVIDER_ENABLED",
            False,
        ), patch(
            "app.services.response_execution.RESPONSE_EXECUTION_DRY_RUN_DEFAULT",
            True,
        ):
            executed_action = asyncio.run(
                execute_response_action(
                    self.action.id,
                    db=self.db,
                    current_user=self.administrator,
                    registry=registry,
                )
            )

        serialized = json.loads(executed_action.result)
        self.assertIs(serialized["outcome_known"], False)
        self.assertIs(serialized["retryable"], False)
        self.assertIsNone(serialized["completed_at"])
        self.assertEqual("mock", serialized["provider_name"])
        self.assertEqual("mock", serialized["provider_type"])
        self.assertTrue(serialized["dry_run"])
        self.assertIsNone(executed_action.completed_at)
        with self.assertRaises(HTTPException):
            asyncio.run(
                execute_response_action(
                    self.action.id,
                    db=self.db,
                    current_user=self.administrator,
                    registry=registry,
                )
            )
        self.assertEqual(1, provider.calls)
        record = create_reconciliation_record(
            self.db,
            executed_action,
            self.administrator,
            self.request(),
        )
        self.assertEqual(executed_action.id, record.response_action_id)

    def test_rollback_reverts_lease_transition_record_and_audit(self):
        self.execution_attempt.status = "RUNNING"
        self.execution_attempt.lease_expires_at = (
            datetime.utcnow() - timedelta(seconds=1)
        )
        self.db.flush()
        self.db.commit()

        create_reconciliation_record(
            self.db,
            self.action,
            self.administrator,
            self.request(),
            execution_attempt=self.execution_attempt,
        )
        self.assertEqual("UNCERTAIN", self.execution_attempt.status)
        self.assertEqual(
            1,
            self.db.query(ResponseActionReconciliation).filter(
                ResponseActionReconciliation.response_action_id
                == self.action.id
            ).count(),
        )
        self.assertEqual(
            1,
            self.db.query(AuditLog).filter(
                AuditLog.user_email == self.administrator.email
            ).count(),
        )

        self.db.rollback()
        verification_db = self.session_factory()
        try:
            persisted_attempt = verification_db.get(
                ResponseActionExecution,
                self.execution_attempt.id,
            )
            self.assertEqual("RUNNING", persisted_attempt.status)
            self.assertEqual(
                0,
                verification_db.query(ResponseActionReconciliation).filter(
                    ResponseActionReconciliation.response_action_id
                    == self.action.id
                ).count(),
            )
            self.assertEqual(
                0,
                verification_db.query(AuditLog).filter(
                    AuditLog.user_email == self.administrator.email
                ).count(),
            )
        finally:
            verification_db.close()

    def test_caller_rollback_reverts_reconciliation_failure_after_transition(self):
        self.execution_attempt.status = "RUNNING"
        self.execution_attempt.lease_expires_at = (
            datetime.utcnow() - timedelta(seconds=1)
        )
        self.db.commit()

        with patch(
            "app.services.response_reconciliation.create_audit_log",
            side_effect=RuntimeError("simulated audit failure"),
        ):
            with self.assertRaisesRegex(RuntimeError, "simulated audit failure"):
                create_reconciliation_record(
                    self.db,
                    self.action,
                    self.administrator,
                    self.request(),
                    execution_attempt=self.execution_attempt,
                )

        self.db.rollback()
        verification_db = self.session_factory()
        try:
            persisted_attempt = verification_db.get(
                ResponseActionExecution,
                self.execution_attempt.id,
            )
            self.assertEqual("RUNNING", persisted_attempt.status)
            self.assertEqual(
                0,
                verification_db.query(ResponseActionReconciliation).filter(
                    ResponseActionReconciliation.response_action_id
                    == self.action.id
                ).count(),
            )
            self.assertEqual(
                0,
                verification_db.query(AuditLog).filter(
                    AuditLog.user_email == self.administrator.email
                ).count(),
            )
        finally:
            verification_db.close()

    def test_history_record_cannot_be_updated_or_deleted_through_orm(self):
        record = create_reconciliation_record(
            self.db,
            self.action,
            self.administrator,
            self.request(),
            execution_attempt=self.execution_attempt,
        )
        self.db.flush()
        self.db.commit()

        record.reason = "Attempted modification"
        with self.assertRaisesRegex(ValueError, "append-only"):
            self.db.flush()
        self.db.rollback()

        record = self.db.query(ResponseActionReconciliation).filter(
            ResponseActionReconciliation.response_action_id
            == self.action.id
        ).one()
        self.db.delete(record)
        with self.assertRaisesRegex(ValueError, "append-only"):
            self.db.flush()

    def test_schema_initializer_migrates_existing_rows_idempotently(self):
        engine = create_engine("sqlite:///:memory:")
        try:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        "CREATE TABLE response_action_reconciliations "
                        "(id INTEGER PRIMARY KEY, response_action_id INTEGER "
                        "NOT NULL, response_action_execution_id INTEGER, "
                        "administrator_id INTEGER NOT NULL DEFAULT 1)"
                    )
                )
                connection.execute(
                    text(
                        "CREATE UNIQUE INDEX "
                        "uq_response_action_reconciliations_action "
                        "ON response_action_reconciliations "
                        "(response_action_id)"
                    )
                )
                connection.execute(
                    text(
                        "INSERT INTO response_action_reconciliations "
                        "(id, response_action_id) VALUES (1, 25)"
                    )
                )

            ensure_response_action_reconciliation_schema(engine)
            ensure_response_action_reconciliation_schema(engine)

            indexes = inspect(engine).get_indexes(
                "response_action_reconciliations"
            )
            index_names = {index["name"] for index in indexes}
            self.assertNotIn(
                "uq_response_action_reconciliations_action",
                index_names,
            )
            self.assertTrue(
                {
                    "uq_response_action_reconciliations_root",
                    "uq_response_action_reconciliations_supersedes",
                    "uq_response_action_reconciliations_submission_key",
                }.issubset(index_names)
            )
            with engine.connect() as connection:
                row = connection.execute(
                    text(
                        "SELECT submission_key, supersedes_reconciliation_id "
                        "FROM response_action_reconciliations WHERE id = 1"
                    )
                ).one()
            self.assertTrue(row.submission_key)
            self.assertIsNone(row.supersedes_reconciliation_id)
        finally:
            engine.dispose()

    def test_schema_initializer_creates_ordinary_indexes_idempotently(self):
        engine = create_engine("sqlite:///:memory:")
        ordinary_indexes = {
            "ix_response_action_reconciliations_response_action_id": (
                "response_action_id"
            ),
            "ix_response_action_reconciliations_response_action_execution_id": (
                "response_action_execution_id"
            ),
            "ix_response_action_reconciliations_administrator_id": (
                "administrator_id"
            ),
        }
        try:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        "CREATE TABLE response_action_reconciliations ("
                        "id INTEGER PRIMARY KEY, "
                        "response_action_id INTEGER NOT NULL, "
                        "response_action_execution_id INTEGER, "
                        "administrator_id INTEGER NOT NULL DEFAULT 1, "
                        "submission_key VARCHAR(36), "
                        "supersedes_reconciliation_id INTEGER)"
                    )
                )

            ensure_response_action_reconciliation_schema(engine)
            ensure_response_action_reconciliation_schema(engine)

            indexes = {
                index["name"]: index
                for index in inspect(engine).get_indexes(
                    "response_action_reconciliations"
                )
            }
            for index_name, column_name in ordinary_indexes.items():
                with self.subTest(index=index_name):
                    self.assertIn(index_name, indexes)
                    self.assertFalse(indexes[index_name]["unique"])
                    self.assertEqual(
                        [column_name],
                        indexes[index_name]["column_names"],
                    )
            self.assertNotIn(
                "ix_response_action_reconciliations_id",
                indexes,
            )
        finally:
            engine.dispose()

    def test_schema_initializer_rejects_incorrect_ordinary_indexes(self):
        ordinary_indexes = (
            (
                "ix_response_action_reconciliations_response_action_id",
                "administrator_id",
            ),
            (
                "ix_response_action_reconciliations_response_action_execution_id",
                "administrator_id",
            ),
            (
                "ix_response_action_reconciliations_administrator_id",
                "response_action_id",
            ),
        )
        for index_name, wrong_column in ordinary_indexes:
            with self.subTest(index=index_name):
                engine = create_engine("sqlite:///:memory:")
                try:
                    with engine.begin() as connection:
                        connection.execute(
                            text(
                                "CREATE TABLE response_action_reconciliations ("
                                "id INTEGER PRIMARY KEY, "
                                "response_action_id INTEGER NOT NULL, "
                                "response_action_execution_id INTEGER, "
                                "administrator_id INTEGER NOT NULL DEFAULT 1, "
                                "submission_key VARCHAR(36), "
                                "supersedes_reconciliation_id INTEGER)"
                            )
                        )
                        connection.execute(
                            text(
                                f"CREATE INDEX {index_name} "
                                "ON response_action_reconciliations "
                                f"({wrong_column})"
                            )
                        )

                    with self.assertRaisesRegex(
                        RuntimeError,
                        f"SQLite reconciliation index .*{index_name}.*"
                        "incorrect definition",
                    ):
                        ensure_response_action_reconciliation_schema(engine)
                finally:
                    engine.dispose()

    def test_legacy_sqlite_action_index_must_have_expected_definition(self):
        engine = create_engine("sqlite:///:memory:")
        try:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        "CREATE TABLE response_action_reconciliations ("
                        "id INTEGER PRIMARY KEY, "
                        "response_action_id INTEGER NOT NULL, "
                        "response_action_execution_id INTEGER, "
                        "administrator_id INTEGER NOT NULL DEFAULT 1, "
                        "submission_key VARCHAR(36), "
                        "supersedes_reconciliation_id INTEGER)"
                    )
                )
                connection.execute(
                    text(
                        "CREATE UNIQUE INDEX "
                        "uq_response_action_reconciliations_action "
                        "ON response_action_reconciliations (administrator_id)"
                    )
                )

            with self.assertRaisesRegex(
                RuntimeError,
                "Legacy SQLite reconciliation action index.*unexpected "
                "definition",
            ):
                ensure_response_action_reconciliation_schema(engine)
        finally:
            engine.dispose()

    def test_postgresql_legacy_standalone_index_is_verified_before_drop(self):
        connection = _PostgresqlLegacyIndexConnection(
            index={
                "relation_kind": "i",
                "access_method": "btree",
                "targets_table": True,
                "is_unique": True,
                "is_valid": True,
                "is_ready": True,
                "is_live": True,
                "included_column_count": 0,
                "has_expressions": False,
                "key_columns": ["response_action_id"],
                "predicate": None,
            }
        )

        _drop_legacy_postgresql_reconciliation_action_index(connection)

        self.assertEqual(
            ["DROP INDEX IF EXISTS uq_response_action_reconciliations_action"],
            connection.executed_ddl,
        )

    def test_postgresql_legacy_constraint_owned_index_is_verified_before_drop(self):
        legacy_name = "uq_response_action_reconciliations_action"
        connection = _PostgresqlLegacyIndexConnection(
            owner={
                "constraint_name": legacy_name,
                "constraint_type": "u",
            },
            constraint={
                "constraint_type": "u",
                "is_validated": True,
                "is_deferrable": False,
                "constraint_columns": ["response_action_id"],
                "references_same_table": False,
                "referenced_columns": [],
                "check_expression": None,
            },
            index={
                "relation_kind": "i",
                "access_method": "btree",
                "targets_table": True,
                "is_unique": True,
                "is_valid": True,
                "is_ready": True,
                "is_live": True,
                "included_column_count": 0,
                "has_expressions": False,
                "key_columns": ["response_action_id"],
                "predicate": None,
            },
        )

        _drop_legacy_postgresql_reconciliation_action_index(connection)

        self.assertEqual(
            [
                "ALTER TABLE response_action_reconciliations "
                "DROP CONSTRAINT uq_response_action_reconciliations_action"
            ],
            connection.executed_ddl,
        )

    def test_postgresql_legacy_action_index_rejects_unexpected_definitions(self):
        cases = (
            (
                _PostgresqlLegacyIndexConnection(
                    owner={
                        "constraint_name": (
                            "uq_response_action_reconciliations_action"
                        ),
                        "constraint_type": "u",
                    },
                    constraint={
                        "constraint_type": "u",
                        "is_validated": True,
                        "is_deferrable": False,
                        "constraint_columns": ["administrator_id"],
                        "references_same_table": False,
                        "referenced_columns": [],
                        "check_expression": None,
                    },
                    index={
                        "relation_kind": "i",
                        "access_method": "btree",
                        "targets_table": True,
                        "is_unique": True,
                        "is_valid": True,
                        "is_ready": True,
                        "is_live": True,
                        "included_column_count": 0,
                        "has_expressions": False,
                        "key_columns": ["administrator_id"],
                        "predicate": None,
                    },
                ),
                "unexpected or incorrectly defined constraint",
            ),
            (
                _PostgresqlLegacyIndexConnection(
                    index={
                        "relation_kind": "i",
                        "access_method": "btree",
                        "targets_table": True,
                        "is_unique": True,
                        "is_valid": True,
                        "is_ready": True,
                        "is_live": True,
                        "included_column_count": 0,
                        "has_expressions": False,
                        "key_columns": ["administrator_id"],
                        "predicate": None,
                    }
                ),
                "unexpected definition",
            ),
        )
        for connection, expected_message in cases:
            with self.subTest(expected=expected_message):
                with self.assertRaisesRegex(RuntimeError, expected_message):
                    _drop_legacy_postgresql_reconciliation_action_index(
                        connection
                    )
                self.assertEqual([], connection.executed_ddl)

    def test_schema_initializer_accepts_and_preserves_a_valid_chain(self):
        engine = create_engine("sqlite:///:memory:")
        try:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        "CREATE TABLE response_action_reconciliations ("
                        "id INTEGER PRIMARY KEY, "
                        "response_action_id INTEGER NOT NULL, "
                        "response_action_execution_id INTEGER, "
                        "administrator_id INTEGER NOT NULL DEFAULT 1, "
                        "submission_key VARCHAR(36), "
                        "supersedes_reconciliation_id INTEGER)"
                    )
                )
                connection.execute(
                    text(
                        "INSERT INTO response_action_reconciliations "
                        "(id, response_action_id, submission_key, "
                        "supersedes_reconciliation_id) VALUES "
                        "(1, 25, 'key-1', NULL), "
                        "(2, 25, 'key-2', 1)"
                    )
                )

            ensure_response_action_reconciliation_schema(engine)
            with engine.connect() as connection:
                rows = connection.execute(
                    text(
                        "SELECT id, response_action_id, submission_key, "
                        "supersedes_reconciliation_id "
                        "FROM response_action_reconciliations ORDER BY id"
                    )
                ).all()
            self.assertEqual(
                [(1, 25, "key-1", None), (2, 25, "key-2", 1)],
                [tuple(row) for row in rows],
            )
        finally:
            engine.dispose()

    def test_schema_initializer_rejects_malformed_history_before_indexing(self):
        cases = (
            (
                "cross-action",
                [(1, 25, "key-1", None), (2, 26, "key-2", 1)],
                "cross-action predecessor",
            ),
            ("self-reference", [(1, 25, "key-1", 1)], "supersedes itself"),
            (
                "forward-link",
                [(1, 25, "key-1", 2), (2, 25, "key-2", None)],
                "points forward",
            ),
            (
                "cycle",
                [(1, 25, "key-1", 2), (2, 25, "key-2", 1)],
                "points forward",
            ),
            (
                "missing-predecessor",
                [(1, 25, "key-1", 90)],
                "missing predecessor",
            ),
            (
                "duplicate-roots",
                [(1, 25, "key-1", None), (2, 25, "key-2", None)],
                "exactly one root",
            ),
            (
                "branching",
                [
                    (1, 25, "key-1", None),
                    (2, 25, "key-2", 1),
                    (3, 25, "key-3", 1),
                ],
                "multiple successors",
            ),
            (
                "duplicate-submission-key",
                [(1, 25, "duplicate", None), (2, 26, "duplicate", None)],
                "duplicate submission keys",
            ),
        )
        for case_name, rows, expected_message in cases:
            with self.subTest(case=case_name):
                engine = create_engine("sqlite:///:memory:")
                try:
                    with engine.begin() as connection:
                        connection.execute(
                            text(
                                "CREATE TABLE response_action_reconciliations ("
                                "id INTEGER PRIMARY KEY, "
                                "response_action_id INTEGER NOT NULL, "
                                "response_action_execution_id INTEGER, "
                                "administrator_id INTEGER NOT NULL DEFAULT 1, "
                                "submission_key VARCHAR(36), "
                                "supersedes_reconciliation_id INTEGER)"
                            )
                        )
                        for row in rows:
                            connection.execute(
                                text(
                                    "INSERT INTO response_action_reconciliations "
                                    "(id, response_action_id, submission_key, "
                                    "supersedes_reconciliation_id) "
                                    "VALUES (:id, :action_id, :key, :predecessor)"
                                ),
                                {
                                    "id": row[0],
                                    "action_id": row[1],
                                    "key": row[2],
                                    "predecessor": row[3],
                                },
                            )

                    with self.assertRaisesRegex(
                        RuntimeError,
                        expected_message,
                    ):
                        ensure_response_action_reconciliation_schema(engine)

                    indexes = inspect(engine).get_indexes(
                        "response_action_reconciliations"
                    )
                    self.assertNotIn(
                        "uq_response_action_reconciliations_root",
                        {index["name"] for index in indexes},
                    )
                finally:
                    engine.dispose()


if __name__ == "__main__":
    unittest.main()
