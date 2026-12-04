"""Bounded upload reading (F-011): never buffer more than the cap."""

from fastapi import Request, UploadFile

from pharmaos_api.errors import ApiError, ErrorCode

_CHUNK = 64 * 1024


async def read_capped(request: Request, file: UploadFile, max_bytes: int) -> bytes:
    """Reject early on an oversize Content-Length, then stream the body in chunks and
    stop as soon as the cap is exceeded (the old `await file.read()` loaded it all)."""
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > max_bytes + 64 * 1024:
        # multipart overhead allowance; the exact file size is still enforced below
        raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="File too large.")
    buf = bytearray()
    while True:
        chunk = await file.read(_CHUNK)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > max_bytes:
            raise ApiError(ErrorCode.VALIDATION_FAILED, 422, message="File too large.")
    return bytes(buf)
