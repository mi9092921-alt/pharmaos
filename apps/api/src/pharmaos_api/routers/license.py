"""License endpoints: status / activate / revocation (P4 §6).

These endpoints are in the unauthenticated, unlicensed allowlist so a freshly
installed device can inspect its state, complete initial activation, and accept a
signed revocation notice. None of them can be abused by the device owner: status
is a read, activate needs a file only the issuer key can sign, and a revocation
notice needs the same key and only ever REMOVES capability.
"""

from typing import Any

from fastapi import APIRouter, Request

from pharmaos_api.config import ConfigError
from pharmaos_api.db import get_session_factory
from pharmaos_api.errors import ApiError, ErrorCode, success_envelope
from pharmaos_api.licensing import runtime
from pharmaos_api.licensing.activation import activate_license
from pharmaos_api.licensing.errors import LICENSE_HTTP_STATUS, LicensingError
from pharmaos_api.licensing.external_stores import default_providers
from pharmaos_api.licensing.hwid import compute_hwid
from pharmaos_api.licensing.revocation import (
    parse_revocation_notice,
    record_revocation,
)
from pharmaos_api.licensing.state import evaluate_license
from pharmaos_api.licensing.vendor_key import vendor_accepted_kids, vendor_public_key
from pharmaos_api.security.keystore import KeystoreUnavailableError

router = APIRouter(prefix="/api/v1/license", tags=["license"])


def _lic_error_to_api(exc: LicensingError) -> ApiError:
    status_code = LICENSE_HTTP_STATUS.get(exc.code, 400)
    details = {"reason": exc.reason} if exc.reason is not None else None
    msg = str(exc)
    message = None if msg.startswith("Licensing error:") else msg
    return ApiError(exc.code, status_code, message=message, details=details)


@router.get("/status")
async def license_status() -> dict[str, Any]:
    """Inspect current device license status (P4 §6)."""
    state = runtime.get_state()
    if state is None:
        raise ApiError(ErrorCode.LICENSE_STATE_ERROR, 503)
    return success_envelope(runtime.public_view(state))


@router.post("/activate")
async def license_activate(request: Request) -> dict[str, Any]:
    """Activate or update license using a raw .license container (P4 §6)."""
    body = await request.body()
    if not body:
        raise ApiError(ErrorCode.LICENSE_INVALID_SIGNATURE, 400)

    try:
        public_key = vendor_public_key()
    except Exception as exc:
        raise ApiError(ErrorCode.LICENSE_STATE_ERROR, 503) from exc

    try:
        result = await activate_license(
            get_session_factory(),
            license_file=body,
            public_key=public_key,
            accepted_kids=vendor_accepted_kids(),
            external_providers=default_providers(),
            hwid=compute_hwid(),
        )
    except LicensingError as exc:
        raise _lic_error_to_api(exc) from exc
    except (ConfigError, KeystoreUnavailableError) as exc:
        # Do not turn a missing device secret into an opaque ASGI 500. The
        # license file cannot repair the DB keystore by itself.
        raise ApiError(
            ErrorCode.LICENSE_KEYSTORE_UNAVAILABLE,
            503,
        ) from exc

    return success_envelope(runtime.public_view(result.runtime))


@router.post("/revocation")
async def license_revocation(request: Request) -> dict[str, Any]:
    """Apply a vendor-signed revocation notice for this device's licence.

    The offline answer to a refund: the owner signs a small notice with the
    issuer key and sends it like a licence file. The device records it, then
    re-evaluates, so the status flips to `revoked` (read-only) immediately
    instead of at the next boot. Re-importing the same notice is a no-op, and a
    NEW licence id is unaffected — that is the way back.
    """
    body = await request.body()
    if not body:
        raise ApiError(ErrorCode.LICENSE_INVALID_SIGNATURE, 400)

    try:
        public_key = vendor_public_key()
        notice = parse_revocation_notice(
            body, public_key=public_key, accepted_kids=vendor_accepted_kids()
        )
        session_factory = get_session_factory()
        await record_revocation(session_factory, notice, machine_hwid=compute_hwid())
        outcome = await evaluate_license(
            session_factory,
            public_key=public_key,
            external_providers=default_providers(),
            hwid=compute_hwid(),
        )
    except LicensingError as exc:
        raise _lic_error_to_api(exc) from exc
    except (ConfigError, KeystoreUnavailableError) as exc:
        raise ApiError(ErrorCode.LICENSE_KEYSTORE_UNAVAILABLE, 503) from exc

    return success_envelope(runtime.public_view(outcome.runtime))
