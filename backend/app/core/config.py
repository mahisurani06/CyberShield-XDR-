import os
from urllib.parse import urlparse

from dotenv import load_dotenv


load_dotenv()


def _read_bool(name: str, default: bool) -> bool:
    raw_value = os.getenv(name)
    if raw_value is None:
        return default

    normalized = raw_value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be a boolean")


def _read_positive_int(name: str, default: int) -> int:
    raw_value = os.getenv(name, str(default))
    try:
        value = int(raw_value)
    except ValueError as error:
        raise ValueError(f"{name} must be an integer") from error

    if value <= 0:
        raise ValueError(f"{name} must be greater than zero")
    return value


def _read_enabled_providers() -> frozenset[str]:
    raw_value = os.getenv("RESPONSE_ENABLED_PROVIDERS", "mock")
    providers = frozenset(
        provider.strip().lower()
        for provider in raw_value.split(",")
        if provider.strip()
    )
    if not providers:
        raise ValueError("RESPONSE_ENABLED_PROVIDERS must include a provider")
    return providers


def _read_mde_api_base_url() -> str:
    value = os.getenv(
        "MDE_API_BASE_URL",
        "https://api.security.microsoft.com",
    ).strip().rstrip("/")
    parsed = urlparse(value)
    if (
        parsed.scheme != "https"
        or parsed.netloc != "api.security.microsoft.com"
        or parsed.path
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError(
            "MDE_API_BASE_URL must be https://api.security.microsoft.com"
        )
    return value


def _read_mde_isolation_type() -> str:
    value = os.getenv("MDE_ISOLATION_TYPE", "Full").strip()
    if value not in {"Full", "Selective"}:
        raise ValueError(
            "MDE_ISOLATION_TYPE must be Full or Selective"
        )
    return value


def _read_nonempty_text(name: str, default: str) -> str:
    value = os.getenv(name, default).strip()
    if not value:
        raise ValueError(f"{name} must not be empty")
    return value


def _read_allowed_origins() -> frozenset[str]:
    raw_value = os.getenv(
        "WEBSOCKET_ALLOWED_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173",
    )
    origins = frozenset(
        origin.strip().rstrip("/")
        for origin in raw_value.split(",")
        if origin.strip()
    )
    if not origins or "*" in origins:
        raise ValueError(
            "WEBSOCKET_ALLOWED_ORIGINS must contain explicit origins"
        )
    return origins


def _read_correlation_window_minutes() -> int:
    raw_value = os.getenv("CORRELATION_WINDOW_MINUTES", "15")

    try:
        value = int(raw_value)
    except ValueError as error:
        raise ValueError(
            "CORRELATION_WINDOW_MINUTES must be an integer"
        ) from error

    if value <= 0:
        raise ValueError(
            "CORRELATION_WINDOW_MINUTES must be greater than zero"
        )

    return value


CORRELATION_WINDOW_MINUTES = _read_correlation_window_minutes()
RESPONSE_EXECUTION_DRY_RUN_DEFAULT = _read_bool(
    "RESPONSE_EXECUTION_DRY_RUN_DEFAULT",
    True,
)
RESPONSE_PROVIDER_TIMEOUT_SECONDS = _read_positive_int(
    "RESPONSE_PROVIDER_TIMEOUT_SECONDS",
    30,
)
RESPONSE_ENABLED_PROVIDERS = _read_enabled_providers()
MDE_PROVIDER_ENABLED = _read_bool("MDE_PROVIDER_ENABLED", False)
MDE_API_BASE_URL = _read_mde_api_base_url()
MDE_REQUEST_TIMEOUT_SECONDS = _read_positive_int(
    "MDE_REQUEST_TIMEOUT_SECONDS",
    30,
)
MDE_ISOLATION_TYPE = _read_mde_isolation_type()
MDE_ISOLATION_COMMENT_TEMPLATE = _read_nonempty_text(
    "MDE_ISOLATION_COMMENT_TEMPLATE",
    "CyberShield-XDR isolation request",
)
WEBSOCKET_ALLOWED_ORIGINS = _read_allowed_origins()
RESPONSE_WORKER_ENABLED = _read_bool("RESPONSE_WORKER_ENABLED", False)
RESPONSE_WORKER_POLL_INTERVAL_SECONDS = _read_positive_int(
    "RESPONSE_WORKER_POLL_INTERVAL_SECONDS",
    2,
)
RESPONSE_WORKER_LEASE_SECONDS = _read_positive_int(
    "RESPONSE_WORKER_LEASE_SECONDS",
    60,
)
RESPONSE_WORKER_HEARTBEAT_INTERVAL_SECONDS = _read_positive_int(
    "RESPONSE_WORKER_HEARTBEAT_INTERVAL_SECONDS",
    20,
)
RESPONSE_WORKER_BATCH_SIZE = _read_positive_int(
    "RESPONSE_WORKER_BATCH_SIZE",
    1,
)
RESPONSE_MAX_ATTEMPTS = _read_positive_int("RESPONSE_MAX_ATTEMPTS", 3)
RESPONSE_RECOVERY_ENABLED = _read_bool("RESPONSE_RECOVERY_ENABLED", True)
