"""The Android client and the server agree on the eleven mobile routes.

Cheap guard against drift: the client's request paths are read out of
`apps/mobile/src/api/client.ts` and compared with the routes the app actually
serves. A renamed route on either side fails here instead of on a phone.
"""

import pathlib

from fastapi.routing import APIRoute

from pharmaos_api.main import create_app

CLIENT = pathlib.Path(__file__).resolve().parents[2] / "mobile" / "src" / "api" / "client.ts"


def _walk(routes):  # type: ignore[no-untyped-def]
    for r in routes:
        if isinstance(r, APIRoute):
            yield r
        elif hasattr(r, "original_router"):
            yield from _walk(r.original_router.routes)


def test_client_paths_match_server_routes() -> None:
    """Every served mobile route is called by the client, by its static prefix."""
    app = create_app(license_scheduler=False)
    server = sorted(
        r.path
        for r in _walk(app.routes)
        if r.path.startswith("/api/v1/mobile") and getattr(r, "auth_mode", None) == "mobile_access"
    )
    source = CLIENT.read_text(encoding="utf-8")
    assert len(server) == 11, server
    missing = [path for path in server if path.split("{")[0] not in source]
    assert missing == [], {"client_missing": missing}
