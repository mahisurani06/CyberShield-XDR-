from sqlalchemy.orm import Session

from app.models.provider_identity import ProviderIdentity
from app.models.response_action import ResponseAction


ACTIVE_STATE = "ACTIVE"
VERIFIED_STATUS = "VERIFIED"
MDE_PROVIDER = "mde"
ISOLATION_ACTION = "REQUEST_ISOLATION"

SNAPSHOT_FIELDS = (
    "provider_name",
    "provider_tenant_or_environment",
    "external_machine_id",
    "identity_mapping_id",
    "identity_version",
)


class ProviderIdentityValidationError(ValueError):
    """Raised when a response action is not bound to a safe identity."""


def bind_approved_identity(
    db: Session,
    action: ResponseAction,
    *,
    incident_asset_id: int | None,
) -> ProviderIdentity:
    if action.action_type != ISOLATION_ACTION:
        raise ProviderIdentityValidationError(
            "Provider identity binding is only supported for isolation actions"
        )
    if incident_asset_id is None or action.target_asset_id != incident_asset_id:
        raise ProviderIdentityValidationError(
            "Isolation target asset does not match incident asset"
        )

    identity = db.query(ProviderIdentity).filter(
        ProviderIdentity.asset_id == incident_asset_id,
        ProviderIdentity.provider_name == MDE_PROVIDER,
    ).first()
    if identity is None:
        raise ProviderIdentityValidationError(
            "No MDE provider identity exists for the incident asset"
        )

    action.provider_name = identity.provider_name
    action.provider_tenant_or_environment = identity.tenant_or_environment
    action.external_machine_id = identity.external_machine_id
    action.identity_mapping_id = identity.id
    action.identity_version = identity.identity_version
    validate_provider_identity(
        db,
        action,
        incident_asset_id=incident_asset_id,
    )
    return identity


def validate_provider_identity(
    db: Session,
    action: ResponseAction,
    *,
    incident_asset_id: int | None = None,
) -> ProviderIdentity:
    values = {field: getattr(action, field) for field in SNAPSHOT_FIELDS}
    if any(value is None or value == "" for value in values.values()):
        raise ProviderIdentityValidationError(
            "Response action identity snapshot is incomplete"
        )

    if (
        incident_asset_id is not None
        and action.target_asset_id is not None
        and incident_asset_id != action.target_asset_id
    ):
        raise ProviderIdentityValidationError(
            "Response action target asset does not match incident asset"
        )

    expected_asset_id = action.target_asset_id
    if expected_asset_id is None:
        expected_asset_id = incident_asset_id

    identity = db.query(ProviderIdentity).filter(
        ProviderIdentity.id == action.identity_mapping_id
    ).first()
    if identity is None:
        raise ProviderIdentityValidationError(
            "Provider identity mapping was not found"
        )

    checks = (
        (expected_asset_id is not None, "asset"),
        (identity.asset_id == expected_asset_id, "asset"),
        (identity.provider_name == action.provider_name, "provider"),
        (
            identity.tenant_or_environment
            == action.provider_tenant_or_environment,
            "tenant",
        ),
        (
            identity.external_machine_id == action.external_machine_id,
            "external machine",
        ),
        (
            identity.identity_version == action.identity_version,
            "identity version",
        ),
    )
    for matches, label in checks:
        if not matches:
            raise ProviderIdentityValidationError(
                f"Provider identity {label} does not match response action"
            )

    if identity.state != ACTIVE_STATE:
        raise ProviderIdentityValidationError(
            "Provider identity is not active"
        )
    if identity.verification_status != VERIFIED_STATUS:
        raise ProviderIdentityValidationError(
            "Provider identity is not verified"
        )
    if identity.revoked_at is not None:
        raise ProviderIdentityValidationError(
            "Provider identity is revoked"
        )
    return identity


def validate_identity_snapshot_immutable(
    original: ResponseAction,
    current: ResponseAction,
) -> None:
    if original.status == "APPROVED":
        for field in SNAPSHOT_FIELDS:
            if getattr(original, field) != getattr(current, field):
                raise ProviderIdentityValidationError(
                    "Approved response action identity snapshot is immutable"
                )
