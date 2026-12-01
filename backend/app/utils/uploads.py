"""Bounded multipart reads so large uploads cannot exhaust process memory."""
from __future__ import annotations

from fastapi import HTTPException
from starlette.datastructures import UploadFile

CHUNK = 1024 * 1024


async def read_bounded(file: UploadFile, max_bytes: int, label: str = "File") -> bytes:
    """Reject oversized uploads before buffering them, and cap the buffer.

    Starlette exposes ``size`` on parsed uploads; when it is unavailable we
    still stop reading once ``max_bytes`` is exceeded.
    """
    declared = getattr(file, "size", None)
    if isinstance(declared, int) and declared > max_bytes:
        raise HTTPException(413, f"{label} too large (max {max_bytes // (1024 * 1024)} MB)")
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(CHUNK)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(413, f"{label} too large (max {max_bytes // (1024 * 1024)} MB)")
        chunks.append(chunk)
    return b"".join(chunks)
