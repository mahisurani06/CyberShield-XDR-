from sqlalchemy import create_engine, text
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


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()