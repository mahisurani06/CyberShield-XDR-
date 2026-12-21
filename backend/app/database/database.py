from collections import Counter
import re
from uuid import uuid4

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker, declarative_base
from dotenv import load_dotenv
from urllib.parse import quote_plus
import os

# Load environment variables
load_dotenv()



DB_HOST = os.getenv("DB_HOST")
DB_PORT = os.getenv("DB_PORT")
DB_NAME = os.getenv("DB_NAME")
DB_USER = os.getenv("DB_USER")
DB_PASSWORD = quote_plus(os.getenv("DB_PASSWORD"))

DATABASE_URL = (
    f"postgresql://{DB_USER}:{DB_PASSWORD}"
    f"@{DB_HOST}:{DB_PORT}/{DB_NAME}"
)

engine = create_engine(DATABASE_URL)

SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine
)

Base = declarative_base()


def ensure_response_action_approval_timestamp(database_engine: Engine) -> None:
    """Add the nullable approval timestamp without replacing existing data."""
    with database_engine.begin() as connection:
        connection.execute(
            text(
                "ALTER TABLE response_actions "
                "ADD COLUMN IF NOT EXISTS approved_at TIMESTAMP"
            )
        )


def ensure_response_action_identity_snapshot(database_engine: Engine) -> None:
    """Add nullable identity snapshot columns without replacing existing data."""
    columns = (
        ("provider_name", "VARCHAR(64)"),
        ("provider_tenant_or_environment", "VARCHAR(255)"),
        ("external_machine_id", "VARCHAR(255)"),
        ("identity_mapping_id", "INTEGER"),
        ("identity_version", "INTEGER"),
    )
    with database_engine.begin() as connection:
        for name, definition in columns:
            connection.execute(
                text(
                    "ALTER TABLE response_actions "
                    f"ADD COLUMN IF NOT EXISTS {name} {definition}"
                )
            )
        connection.execute(
            text(
                "DO $$ BEGIN "
                "ALTER TABLE response_actions "
                "ADD CONSTRAINT fk_response_actions_identity_mapping "
                "FOREIGN KEY (identity_mapping_id) "
                "REFERENCES provider_identities(id); "
                "EXCEPTION WHEN duplicate_object THEN NULL; END $$;"
            )
        )


def _validate_response_action_reconciliation_history(connection) -> None:
    rows = connection.execute(
        text(
            "SELECT id, response_action_id, supersedes_reconciliation_id, "
            "submission_key FROM response_action_reconciliations "
            "ORDER BY id"
        )
    ).mappings().all()
    if not rows:
        return

    records_by_id = {row["id"]: row for row in rows}
    submission_keys = [row["submission_key"] for row in rows]
    duplicate_keys = {
        key for key, count in Counter(submission_keys).items() if count > 1
    }
    if duplicate_keys:
        raise RuntimeError(
            "Invalid response action reconciliation history: duplicate "
            "submission keys exist"
        )
    if any(key is None for key in submission_keys):
        raise RuntimeError(
            "Invalid response action reconciliation history: submission key "
            "backfill was incomplete"
        )

    roots_by_action: dict[int, list[int]] = {}
    children_by_predecessor: dict[int, list[int]] = {}
    for row in rows:
        record_id = row["id"]
        predecessor_id = row["supersedes_reconciliation_id"]
        action_id = row["response_action_id"]
        if predecessor_id is None:
            roots_by_action.setdefault(action_id, []).append(record_id)
            continue
        if predecessor_id == record_id:
            raise RuntimeError(
                "Invalid response action reconciliation history: record "
                f"{record_id} supersedes itself"
            )
        predecessor = records_by_id.get(predecessor_id)
        if predecessor is None:
            raise RuntimeError(
                "Invalid response action reconciliation history: record "
                f"{record_id} has missing predecessor {predecessor_id}"
            )
        if predecessor["response_action_id"] != action_id:
            raise RuntimeError(
                "Invalid response action reconciliation history: record "
                f"{record_id} has a cross-action predecessor {predecessor_id}"
            )
        children_by_predecessor.setdefault(predecessor_id, []).append(record_id)

    branching = [
        predecessor_id
        for predecessor_id, children in children_by_predecessor.items()
        if len(children) > 1
    ]
    if branching:
        raise RuntimeError(
            "Invalid response action reconciliation history: record "
            f"{branching[0]} has multiple successors"
        )

    for row in rows:
        predecessor_id = row["supersedes_reconciliation_id"]
        if predecessor_id is not None and predecessor_id > row["id"]:
            raise RuntimeError(
                "Invalid response action reconciliation history: record "
                f"{row['id']} points forward to {predecessor_id}"
            )

    actions = {row["response_action_id"] for row in rows}
    records_by_action: dict[int, set[int]] = {}
    for row in rows:
        records_by_action.setdefault(row["response_action_id"], set()).add(
            row["id"]
        )
    for action_id in actions:
        roots = roots_by_action.get(action_id, [])
        if len(roots) != 1:
            raise RuntimeError(
                "Invalid response action reconciliation history: action "
                f"{action_id} must have exactly one root; found {len(roots)}"
            )
        visited = set()
        current_id = roots[0]
        while True:
            if current_id in visited:
                raise RuntimeError(
                    "Invalid response action reconciliation history: cycle "
                    f"detected at record {current_id}"
                )
            visited.add(current_id)
            children = children_by_predecessor.get(current_id, [])
            if not children:
                break
            current_id = children[0]

        action_record_ids = records_by_action[action_id]
        if visited != action_record_ids:
            disconnected_id = min(action_record_ids - visited)
            raise RuntimeError(
                "Invalid response action reconciliation history: action "
                f"{action_id} is disconnected at record {disconnected_id}"
            )


def _postgresql_constraint_row(connection, constraint_name: str):
    return (
        connection.execute(
            text(
                "SELECT c.contype AS constraint_type, "
                "c.convalidated AS is_validated, "
                "c.condeferrable AS is_deferrable, "
                "c.confmatchtype AS match_type, "
                "c.confdeltype AS delete_action, "
                "c.confupdtype AS update_action, "
                "ARRAY(SELECT a.attname "
                "FROM unnest(c.conkey) WITH ORDINALITY "
                "AS key_column(attnum, ordinal) "
                "JOIN pg_attribute a ON a.attrelid = c.conrelid "
                "AND a.attnum = key_column.attnum "
                "ORDER BY key_column.ordinal) AS constraint_columns, "
                "(c.contype = 'f' AND c.confrelid = c.conrelid) "
                "AS references_same_table, "
                "ARRAY(SELECT a.attname "
                "FROM unnest(c.confkey) WITH ORDINALITY "
                "AS referenced_column(attnum, ordinal) "
                "JOIN pg_attribute a ON a.attrelid = c.confrelid "
                "AND a.attnum = referenced_column.attnum "
                "ORDER BY referenced_column.ordinal) "
                "AS referenced_columns, "
                "pg_get_expr(c.conbin, c.conrelid) AS check_expression "
                "FROM pg_constraint c "
                "WHERE c.conrelid = to_regclass(:table_name) "
                "AND c.conname = :constraint_name"
            ),
            {
                "table_name": "response_action_reconciliations",
                "constraint_name": constraint_name,
            },
        )
        .mappings()
        .first()
    )


def _parse_sql_expression(expression: str):
    token_pattern = re.compile(
        r'\s*(?:(?P<quoted>"(?:[^"]|"")*")|'
        r"(?P<word>[A-Za-z_][A-Za-z_0-9$]*)|"
        r"(?P<operator><=|>=|<>|!=|=|<|>)|"
        r"(?P<parenthesis>[()]))"
    )
    tokens = []
    position = 0
    while position < len(expression):
        if not expression[position:].strip():
            break
        match = token_pattern.match(expression, position)
        if match is None:
            return None
        if match.group("quoted") is not None:
            quoted_identifier = match.group("quoted")[1:-1]
            tokens.append(
                ("identifier", quoted_identifier.replace('""', '"'))
            )
        elif match.group("word") is not None:
            word = match.group("word").lower()
            if word in {"and", "is", "not", "null", "or"}:
                tokens.append((word, word))
            else:
                tokens.append(("identifier", word))
        elif match.group("operator") is not None:
            operator = match.group("operator")
            tokens.append(("operator", operator))
        else:
            parenthesis = match.group("parenthesis")
            tokens.append((parenthesis, parenthesis))
        position = match.end()

    token_index = 0

    def peek(token_type: str) -> bool:
        return (
            token_index < len(tokens)
            and tokens[token_index][0] == token_type
        )

    def consume(token_type: str):
        nonlocal token_index
        if not peek(token_type):
            raise ValueError("Unexpected PostgreSQL expression token")
        token = tokens[token_index]
        token_index += 1
        return token[1]

    def parse_primary():
        if peek("("):
            consume("(")
            value = parse_or()
            consume(")")
            return value
        if peek("identifier"):
            return ("identifier", consume("identifier"))
        if peek("null"):
            consume("null")
            return ("null",)
        raise ValueError("Unexpected PostgreSQL expression operand")

    def parse_comparison():
        left = parse_primary()
        if peek("is"):
            consume("is")
            negated = peek("not")
            if negated:
                consume("not")
            consume("null")
            return ("is_not_null" if negated else "is_null", left)
        if peek("operator"):
            operator = consume("operator")
            return ("comparison", operator, left, parse_primary())
        return left

    def parse_and():
        value = parse_comparison()
        while peek("and"):
            consume("and")
            value = ("and", value, parse_comparison())
        return value

    def parse_or():
        value = parse_and()
        while peek("or"):
            consume("or")
            value = ("or", value, parse_and())
        return value

    try:
        parsed = parse_or()
    except ValueError:
        return None
    return parsed if token_index == len(tokens) else None


def _postgresql_constraint_matches(
    constraint,
    *,
    constraint_type: str,
    columns: tuple[str, ...],
    referenced_columns: tuple[str, ...] | None = None,
    check_expression: str | None = None,
    delete_action: str | None = None,
    update_action: str | None = None,
) -> bool:
    if constraint is None or constraint["constraint_type"] != constraint_type:
        return False
    if not constraint["is_validated"] or constraint["is_deferrable"]:
        return False
    if constraint_type == "f" and constraint["match_type"] != "s":
        return False
    if delete_action is not None and constraint["delete_action"] != delete_action:
        return False
    if update_action is not None and constraint["update_action"] != update_action:
        return False

    actual_columns = tuple(constraint["constraint_columns"] or ())
    if constraint_type == "c":
        if set(actual_columns) != set(columns):
            return False
    elif actual_columns != columns:
        return False

    if referenced_columns is not None:
        if constraint["references_same_table"] is not True:
            return False
        if tuple(constraint["referenced_columns"] or ()) != referenced_columns:
            return False

    if check_expression is not None:
        actual_expression = constraint["check_expression"]
        actual_tree = (
            _parse_sql_expression(actual_expression)
            if actual_expression is not None
            else None
        )
        expected_tree = _parse_sql_expression(check_expression)
        if (
            actual_tree is None
            or expected_tree is None
            or actual_tree != expected_tree
        ):
            return False

    return True


def _sqlite_index_row(connection, index_name: str):
    row = (
        connection.execute(
            text(
                "SELECT tbl_name, sql FROM sqlite_master "
                "WHERE type = 'index' AND name = :index_name"
            ),
            {"index_name": index_name},
        )
        .mappings()
        .first()
    )
    if row is None:
        return None

    table_name = "response_action_reconciliations"
    if row["tbl_name"] != table_name:
        return {
            "targets_table": False,
            "is_unique": None,
            "key_columns": (),
            "is_partial": None,
            "predicate": None,
            "origin": None,
        }

    index_name_literal = "'" + index_name.replace("'", "''") + "'"
    index_entries = connection.exec_driver_sql(
        "PRAGMA index_list('response_action_reconciliations')"
    ).mappings().all()
    index_entry = next(
        (entry for entry in index_entries if entry["name"] == index_name),
        None,
    )
    if index_entry is None:
        return {
            "targets_table": True,
            "is_unique": None,
            "key_columns": (),
            "is_partial": None,
            "predicate": None,
            "origin": None,
        }

    key_entries = connection.exec_driver_sql(
        f"PRAGMA index_xinfo({index_name_literal})"
    ).mappings().all()
    key_columns = tuple(
        (entry["cid"], entry["name"])
        for entry in key_entries
        if entry["key"] == 1
    )
    where_match = re.search(
        r"\bWHERE\b(.*)\Z",
        row["sql"] or "",
        flags=re.IGNORECASE | re.DOTALL,
    )
    predicate = (
        where_match.group(1).strip().rstrip(";").strip()
        if where_match is not None
        else None
    )
    return {
        "targets_table": True,
        "is_unique": bool(index_entry["unique"]),
        "key_columns": key_columns,
        "is_partial": bool(index_entry["partial"]),
        "predicate": predicate,
        "origin": index_entry["origin"],
    }


def _sqlite_index_matches(
    index,
    *,
    columns: tuple[str, ...],
    predicate: str | None,
    unique: bool = True,
) -> bool:
    if (
        index is None
        or index["targets_table"] is not True
        or index["is_unique"] is not unique
        or any(cid < 0 or name is None for cid, name in index["key_columns"])
        or tuple(name for _cid, name in index["key_columns"]) != columns
        or index["is_partial"] is not (predicate is not None)
    ):
        return False

    actual_predicate = index["predicate"]
    if predicate is None:
        return actual_predicate is None
    actual_tree = (
        _parse_sql_expression(actual_predicate)
        if actual_predicate is not None
        else None
    )
    expected_tree = _parse_sql_expression(predicate)
    return (
        actual_tree is not None
        and expected_tree is not None
        and actual_tree == expected_tree
    )


def _ensure_sqlite_reconciliation_index(
    connection,
    *,
    index_name: str,
    create_statement: str,
    columns: tuple[str, ...],
    predicate: str | None = None,
    unique: bool = True,
) -> None:
    definition = _sqlite_index_row(connection, index_name)
    if definition is None:
        connection.execute(text(create_statement))
        definition = _sqlite_index_row(connection, index_name)

    if not _sqlite_index_matches(
        definition,
        columns=columns,
        predicate=predicate,
        unique=unique,
    ):
        actual = (
            "missing"
            if definition is None
            else (
                f"targets_table={definition['targets_table']!r}, "
                f"unique={definition['is_unique']!r}, "
                f"key_columns={definition['key_columns']!r}, "
                f"partial={definition['is_partial']!r}, "
                f"predicate={definition['predicate']!r}"
            )
        )
        raise RuntimeError(
            "SQLite reconciliation index "
            f"{index_name!r} has an incorrect definition ({actual})"
        )


def _postgresql_index_name_exists(connection, relation_name: str) -> bool:
    return bool(
        connection.execute(
            text(
                "SELECT EXISTS ("
                "SELECT 1 FROM pg_class relation "
                "WHERE relation.relname = :relation_name "
                "AND relation.relkind IN ('i', 'I') "
                "AND relation.relnamespace = ("
                "SELECT target.relnamespace FROM pg_class target "
                "WHERE target.oid = "
                "to_regclass('response_action_reconciliations')"
                "))"
            ),
            {"relation_name": relation_name},
        ).scalar()
    )


def _ensure_postgresql_reconciliation_constraint(
    connection,
    *,
    constraint_name: str,
    create_statement: str,
    constraint_type: str,
    columns: tuple[str, ...],
    referenced_columns: tuple[str, ...] | None = None,
    check_expression: str | None = None,
    delete_action: str | None = None,
    update_action: str | None = None,
) -> None:
    definition = _postgresql_constraint_row(connection, constraint_name)
    if definition is None:
        if constraint_type == "u" and _postgresql_index_name_exists(
            connection,
            constraint_name,
        ):
            raise RuntimeError(
                "PostgreSQL reconciliation constraint "
                f"{constraint_name!r} is missing, but an index with that "
                "name already exists"
            )
        connection.execute(text(create_statement))
        definition = _postgresql_constraint_row(connection, constraint_name)

    if not _postgresql_constraint_matches(
        definition,
        constraint_type=constraint_type,
        columns=columns,
        referenced_columns=referenced_columns,
        check_expression=check_expression,
        delete_action=delete_action,
        update_action=update_action,
    ):
        actual = (
            "missing"
            if definition is None
            else (
                f"type={definition['constraint_type']!r}, "
                f"columns={tuple(definition['constraint_columns'] or ())!r}, "
                f"validated={definition['is_validated']!r}, "
                f"deferrable={definition['is_deferrable']!r}, "
                f"match_type={definition['match_type']!r}, "
                f"references_same_table="
                f"{definition['references_same_table']!r}, "
                f"referenced_columns="
                f"{tuple(definition['referenced_columns'] or ())!r}, "
                f"delete_action={definition['delete_action']!r}, "
                f"update_action={definition['update_action']!r}, "
                f"check_expression={definition['check_expression']!r}, "
            )
        )
        raise RuntimeError(
            "PostgreSQL reconciliation constraint "
            f"{constraint_name!r} has an incorrect definition "
            f"({actual})"
        )


def _postgresql_index_row(connection, index_name: str):
    return (
        connection.execute(
            text(
                "SELECT index_relation.relkind AS relation_kind, "
                "access_method.amname AS access_method, "
                "(index_data.indrelid = target_table.oid) AS targets_table, "
                "index_data.indisunique AS is_unique, "
                "index_data.indisvalid AS is_valid, "
                "index_data.indisready AS is_ready, "
                "index_data.indislive AS is_live, "
                "(index_data.indnatts - index_data.indnkeyatts) "
                "AS included_column_count, "
                "(index_data.indexprs IS NOT NULL) AS has_expressions, "
                "ARRAY(SELECT attribute.attname "
                "FROM unnest(index_data.indkey::smallint[]) "
                "WITH ORDINALITY AS index_key(attnum, ordinal) "
                "JOIN pg_attribute attribute "
                "ON attribute.attrelid = index_data.indrelid "
                "AND attribute.attnum = index_key.attnum "
                "WHERE index_key.ordinal <= index_data.indnkeyatts "
                "ORDER BY index_key.ordinal) AS key_columns, "
                "pg_get_expr(index_data.indpred, index_data.indrelid) "
                "AS predicate "
                "FROM pg_class index_relation "
                "JOIN pg_namespace index_namespace "
                "ON index_namespace.oid = index_relation.relnamespace "
                "JOIN pg_class target_table "
                "ON target_table.oid = "
                "to_regclass('response_action_reconciliations') "
                "LEFT JOIN pg_am access_method "
                "ON access_method.oid = index_relation.relam "
                "LEFT JOIN pg_index index_data "
                "ON index_data.indexrelid = index_relation.oid "
                "WHERE index_relation.relname = :index_name "
                "AND index_namespace.oid = target_table.relnamespace"
            ),
            {"index_name": index_name},
        )
        .mappings()
        .first()
    )


def _postgresql_index_matches(
    index,
    *,
    columns: tuple[str, ...],
    predicate: str | None,
    unique: bool = True,
) -> bool:
    if (
        index is None
        or index["relation_kind"] != "i"
        or index["access_method"] != "btree"
        or index["targets_table"] is not True
        or index["is_unique"] is not unique
        or index["is_valid"] is not True
        or index["is_ready"] is not True
        or index["is_live"] is not True
        or index["included_column_count"] != 0
        or index["has_expressions"] is not False
        or tuple(index["key_columns"] or ()) != columns
    ):
        return False

    actual_predicate = index["predicate"]
    if predicate is None:
        return actual_predicate is None
    actual_tree = (
        _parse_sql_expression(actual_predicate)
        if actual_predicate is not None
        else None
    )
    expected_tree = _parse_sql_expression(predicate)
    return (
        actual_tree is not None
        and expected_tree is not None
        and actual_tree == expected_tree
    )


def _ensure_postgresql_reconciliation_index(
    connection,
    *,
    index_name: str,
    create_statement: str,
    columns: tuple[str, ...],
    predicate: str | None = None,
    unique: bool = True,
) -> None:
    definition = _postgresql_index_row(connection, index_name)
    if definition is None:
        connection.execute(text(create_statement))
        definition = _postgresql_index_row(connection, index_name)

    if not _postgresql_index_matches(
        definition,
        columns=columns,
        predicate=predicate,
        unique=unique,
    ):
        actual = (
            "missing"
            if definition is None
            else (
                f"relation_kind={definition['relation_kind']!r}, "
                f"access_method={definition['access_method']!r}, "
                f"targets_table={definition['targets_table']!r}, "
                f"unique={definition['is_unique']!r}, "
                f"valid={definition['is_valid']!r}, "
                f"ready={definition['is_ready']!r}, "
                f"live={definition['is_live']!r}, "
                f"included_columns="
                f"{definition['included_column_count']!r}, "
                f"has_expressions={definition['has_expressions']!r}, "
                f"key_columns={tuple(definition['key_columns'] or ())!r}, "
                f"predicate={definition['predicate']!r}"
            )
        )
        raise RuntimeError(
            "PostgreSQL reconciliation index "
            f"{index_name!r} has an incorrect definition ({actual})"
        )


def _postgresql_legacy_index_constraint_owners(connection, index_name: str):
    return (
        connection.execute(
            text(
                "SELECT constraint_row.conname AS constraint_name, "
                "constraint_row.contype AS constraint_type "
                "FROM pg_constraint constraint_row "
                "JOIN pg_class index_relation "
                "ON index_relation.oid = constraint_row.conindid "
                "JOIN pg_class target_table "
                "ON target_table.oid = "
                "to_regclass('response_action_reconciliations') "
                "WHERE constraint_row.conrelid = target_table.oid "
                "AND index_relation.relname = :index_name "
                "AND index_relation.relnamespace = target_table.relnamespace"
            ),
            {"index_name": index_name},
        )
        .mappings()
        .all()
    )


def _drop_legacy_postgresql_reconciliation_action_index(connection) -> None:
    legacy_name = "uq_response_action_reconciliations_action"
    owners = _postgresql_legacy_index_constraint_owners(
        connection,
        legacy_name,
    )
    if len(owners) > 1:
        raise RuntimeError(
            "Legacy reconciliation action index has multiple owning "
            "constraints"
        )

    if owners:
        owner = owners[0]
        if (
            owner["constraint_name"] != legacy_name
            or owner["constraint_type"] != "u"
            or not _postgresql_constraint_matches(
                _postgresql_constraint_row(connection, legacy_name),
                constraint_type="u",
                columns=("response_action_id",),
            )
            or not _postgresql_index_matches(
                _postgresql_index_row(connection, legacy_name),
                columns=("response_action_id",),
                predicate=None,
                unique=True,
            )
        ):
            raise RuntimeError(
                "Legacy reconciliation action index is owned by an "
                "unexpected or incorrectly defined constraint"
            )
        connection.execute(
            text(
                "ALTER TABLE response_action_reconciliations "
                "DROP CONSTRAINT uq_response_action_reconciliations_action"
            )
        )
        return

    index = _postgresql_index_row(connection, legacy_name)
    if index is None:
        return
    if not _postgresql_index_matches(
        index,
        columns=("response_action_id",),
        predicate=None,
        unique=True,
    ):
        raise RuntimeError(
            "Legacy reconciliation action index exists with an unexpected "
            "definition; refusing to drop it"
        )
    connection.execute(
        text("DROP INDEX IF EXISTS uq_response_action_reconciliations_action")
    )


def _drop_legacy_sqlite_reconciliation_action_index(connection) -> None:
    legacy_name = "uq_response_action_reconciliations_action"
    index = _sqlite_index_row(connection, legacy_name)
    if index is None:
        return
    if index["origin"] != "c":
        raise RuntimeError(
            "Legacy SQLite reconciliation action index is not a standalone "
            "index; refusing to drop it"
        )
    if not _sqlite_index_matches(
        index,
        columns=("response_action_id",),
        predicate=None,
        unique=True,
    ):
        raise RuntimeError(
            "Legacy SQLite reconciliation action index exists with an "
            "unexpected definition; refusing to drop it"
        )
    connection.execute(
        text("DROP INDEX IF EXISTS uq_response_action_reconciliations_action")
    )


def ensure_response_action_reconciliation_schema(
    database_engine: Engine,
) -> None:
    """Migrate and validate reconciliation history before adding indexes.

    PostgreSQL receives the composite same-action foreign key after history
    validation. Existing SQLite tables cannot gain that constraint through
    ALTER TABLE; SQLite history validation remains in place for them, while
    newly created tables receive the model constraint.
    """
    dialect = database_engine.dialect.name
    if dialect not in {"postgresql", "sqlite"}:
        raise RuntimeError(
            "Reconciliation schema initialization supports PostgreSQL "
            "and SQLite only"
        )

    with database_engine.begin() as connection:
        if dialect == "postgresql":
            connection.execute(
                text(
                    "ALTER TABLE response_action_reconciliations "
                    "ADD COLUMN IF NOT EXISTS submission_key VARCHAR(36)"
                )
            )
            connection.execute(
                text(
                    "ALTER TABLE response_action_reconciliations "
                    "ADD COLUMN IF NOT EXISTS "
                    "supersedes_reconciliation_id INTEGER"
                )
            )
        else:
            columns = {
                column["name"]
                for column in inspect(connection).get_columns(
                    "response_action_reconciliations"
                )
            }
            if "submission_key" not in columns:
                connection.execute(
                    text(
                        "ALTER TABLE response_action_reconciliations "
                        "ADD COLUMN submission_key VARCHAR(36)"
                    )
                )
            if "supersedes_reconciliation_id" not in columns:
                connection.execute(
                    text(
                        "ALTER TABLE response_action_reconciliations "
                        "ADD COLUMN supersedes_reconciliation_id INTEGER"
                    )
                )

        if dialect == "postgresql":
            # Block reconciliation writes through constraint installation;
            # SHARE ROW EXCLUSIVE remains compatible with ordinary reads.
            connection.execute(
                text(
                    "LOCK TABLE response_action_reconciliations "
                    "IN SHARE ROW EXCLUSIVE MODE"
                )
            )

        select_missing_keys = (
            "SELECT id FROM response_action_reconciliations "
            "WHERE submission_key IS NULL"
        )
        if dialect == "postgresql":
            select_missing_keys += " FOR UPDATE"
        missing_keys = connection.execute(
            text(select_missing_keys)
        ).scalars().all()
        for reconciliation_id in missing_keys:
            connection.execute(
                text(
                    "UPDATE response_action_reconciliations "
                    "SET submission_key = :submission_key "
                    "WHERE id = :reconciliation_id "
                    "AND submission_key IS NULL"
                ),
                {
                    "submission_key": str(uuid4()),
                    "reconciliation_id": reconciliation_id,
                },
            )

        if dialect == "postgresql":
            connection.execute(
                text(
                    "ALTER TABLE response_action_reconciliations "
                    "ALTER COLUMN submission_key SET NOT NULL"
                )
            )
        _validate_response_action_reconciliation_history(connection)

        if dialect == "postgresql":
            _ensure_postgresql_reconciliation_constraint(
                connection,
                constraint_name=(
                    "uq_response_action_reconciliations_id_action"
                ),
                create_statement=(
                    "ALTER TABLE response_action_reconciliations "
                    "ADD CONSTRAINT "
                    "uq_response_action_reconciliations_id_action "
                    "UNIQUE (id, response_action_id)"
                ),
                constraint_type="u",
                columns=("id", "response_action_id"),
            )
            _ensure_postgresql_reconciliation_constraint(
                connection,
                constraint_name=(
                    "fk_response_action_reconciliations_supersedes_same_action"
                ),
                create_statement=(
                    "ALTER TABLE response_action_reconciliations "
                    "ADD CONSTRAINT "
                    "fk_response_action_reconciliations_supersedes_same_action "
                    "FOREIGN KEY (supersedes_reconciliation_id, "
                    "response_action_id) "
                    "REFERENCES response_action_reconciliations "
                    "(id, response_action_id)"
                ),
                constraint_type="f",
                columns=("supersedes_reconciliation_id", "response_action_id"),
                referenced_columns=("id", "response_action_id"),
                delete_action="a",
                update_action="a",
            )
            _ensure_postgresql_reconciliation_constraint(
                connection,
                constraint_name=(
                    "ck_response_action_reconciliations_predecessor_older"
                ),
                create_statement=(
                    "ALTER TABLE response_action_reconciliations "
                    "ADD CONSTRAINT "
                    "ck_response_action_reconciliations_predecessor_older "
                    "CHECK (supersedes_reconciliation_id IS NULL OR "
                    "supersedes_reconciliation_id < id)"
                ),
                constraint_type="c",
                columns=("supersedes_reconciliation_id", "id"),
                check_expression=(
                    "supersedes_reconciliation_id IS NULL OR "
                    "supersedes_reconciliation_id < id"
                ),
            )

        if dialect == "postgresql":
            _drop_legacy_postgresql_reconciliation_action_index(connection)
            for index_name, column_name in (
                (
                    "ix_response_action_reconciliations_response_action_id",
                    "response_action_id",
                ),
                (
                    "ix_response_action_reconciliations_response_action_execution_id",
                    "response_action_execution_id",
                ),
                (
                    "ix_response_action_reconciliations_administrator_id",
                    "administrator_id",
                ),
            ):
                _ensure_postgresql_reconciliation_index(
                    connection,
                    index_name=index_name,
                    create_statement=(
                        f"CREATE INDEX {index_name} "
                        "ON response_action_reconciliations "
                        f"({column_name})"
                    ),
                    columns=(column_name,),
                    unique=False,
                )
            _ensure_postgresql_reconciliation_index(
                connection,
                index_name=(
                    "uq_response_action_reconciliations_submission_key"
                ),
                create_statement=(
                    "CREATE UNIQUE INDEX "
                    "uq_response_action_reconciliations_submission_key "
                    "ON response_action_reconciliations (submission_key)"
                ),
                columns=("submission_key",),
            )
            _ensure_postgresql_reconciliation_index(
                connection,
                index_name="uq_response_action_reconciliations_root",
                create_statement=(
                    "CREATE UNIQUE INDEX "
                    "uq_response_action_reconciliations_root "
                    "ON response_action_reconciliations (response_action_id) "
                    "WHERE supersedes_reconciliation_id IS NULL"
                ),
                columns=("response_action_id",),
                predicate="supersedes_reconciliation_id IS NULL",
            )
            _ensure_postgresql_reconciliation_index(
                connection,
                index_name=(
                    "uq_response_action_reconciliations_supersedes"
                ),
                create_statement=(
                    "CREATE UNIQUE INDEX "
                    "uq_response_action_reconciliations_supersedes "
                    "ON response_action_reconciliations "
                    "(supersedes_reconciliation_id) "
                    "WHERE supersedes_reconciliation_id IS NOT NULL"
                ),
                columns=("supersedes_reconciliation_id",),
                predicate="supersedes_reconciliation_id IS NOT NULL",
            )
        else:
            _drop_legacy_sqlite_reconciliation_action_index(connection)
            for index_name, column_name in (
                (
                    "ix_response_action_reconciliations_response_action_id",
                    "response_action_id",
                ),
                (
                    "ix_response_action_reconciliations_response_action_execution_id",
                    "response_action_execution_id",
                ),
                (
                    "ix_response_action_reconciliations_administrator_id",
                    "administrator_id",
                ),
            ):
                _ensure_sqlite_reconciliation_index(
                    connection,
                    index_name=index_name,
                    create_statement=(
                        f"CREATE INDEX IF NOT EXISTS {index_name} "
                        "ON response_action_reconciliations "
                        f"({column_name})"
                    ),
                    columns=(column_name,),
                    unique=False,
                )
            _ensure_sqlite_reconciliation_index(
                connection,
                index_name=(
                    "uq_response_action_reconciliations_submission_key"
                ),
                create_statement=(
                    "CREATE UNIQUE INDEX IF NOT EXISTS "
                    "uq_response_action_reconciliations_submission_key "
                    "ON response_action_reconciliations (submission_key)"
                ),
                columns=("submission_key",),
            )
            _ensure_sqlite_reconciliation_index(
                connection,
                index_name="uq_response_action_reconciliations_root",
                create_statement=(
                    "CREATE UNIQUE INDEX IF NOT EXISTS "
                    "uq_response_action_reconciliations_root "
                    "ON response_action_reconciliations (response_action_id) "
                    "WHERE supersedes_reconciliation_id IS NULL"
                ),
                columns=("response_action_id",),
                predicate="supersedes_reconciliation_id IS NULL",
            )
            _ensure_sqlite_reconciliation_index(
                connection,
                index_name="uq_response_action_reconciliations_supersedes",
                create_statement=(
                    "CREATE UNIQUE INDEX IF NOT EXISTS "
                    "uq_response_action_reconciliations_supersedes "
                    "ON response_action_reconciliations "
                    "(supersedes_reconciliation_id) "
                    "WHERE supersedes_reconciliation_id IS NOT NULL"
                ),
                columns=("supersedes_reconciliation_id",),
                predicate="supersedes_reconciliation_id IS NOT NULL",
            )


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()