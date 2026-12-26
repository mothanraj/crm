"""Local-filesystem storage; S3-compatible backend can implement the same interface."""
import os
import re
import uuid
from abc import ABC, abstractmethod

from app.core.config import settings

ALLOWED_EXTS = {".jpg", ".jpeg", ".png", ".pdf", ".xlsx"}

# Project List media: images + audio (plus the document types above, retained
# for project files too). Deliberately no .svg/.html/.exe: project files are
# previewed inline, so anything that can carry script must stay out.
PROJECT_ALLOWED_EXTS = ALLOWED_EXTS | {
    ".webp", ".gif",                                   # images
    ".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac",   # audio
}


def _safe_ext(filename: str) -> str:
    base = re.sub(r"[^A-Za-z0-9_.\-]", "_", os.path.basename(filename or "unnamed"))
    stem, dot, ext = base.rpartition(".")
    return f".{ext.lower()}" if dot and stem else ""


def _safe_lead_dir(root: str, lead_id: str, prefix: str = "") -> str:
    safe_lead = re.sub(r"[^A-Za-z0-9\-]", "_", str(lead_id or "unknown"))
    d = os.path.join(root, prefix, safe_lead) if prefix else os.path.join(root, safe_lead)
    os.makedirs(d, exist_ok=True)
    return d


class StorageBackend(ABC):
    @abstractmethod
    def save(self, lead_id: str, filename: str, data: bytes) -> str: ...


class LocalStorage(StorageBackend):
    def __init__(self, root: str = settings.STORAGE_DIR):
        self.root = root
        os.makedirs(root, exist_ok=True)

    def save(self, lead_id: str, filename: str, data: bytes) -> str:
        # Lead id comes from a UUID path param, but never trust path parts.
        d = _safe_lead_dir(self.root, lead_id)
        ext = _safe_ext(filename)
        if ext not in ALLOWED_EXTS:
            raise ValueError(f"File type not allowed. Use: {', '.join(sorted(ALLOWED_EXTS))}")
        # UUID prefix prevents overwrites and collision guessing.
        path = os.path.join(d, f"{uuid.uuid4().hex}{ext}")
        with open(path, "wb") as f:
            f.write(data)
        return path

    async def save_stream(self, lead_id: str, filename: str, source, max_bytes: int) -> tuple[str, int]:
        """Stream an UploadFile-like object (async ``read(n)``) to disk.

        Used for Project List media so large audio files are never buffered in
        memory. Raises ValueError for a disallowed extension or when the
        running total exceeds ``max_bytes`` (the partial file is removed).
        Returns ``(stored_path, size_bytes)``.
        """
        ext = _safe_ext(filename)
        if ext not in PROJECT_ALLOWED_EXTS:
            raise ValueError(
                f"File type not allowed. Use images or audio: {', '.join(sorted(PROJECT_ALLOWED_EXTS))}"
            )
        d = _safe_lead_dir(self.root, lead_id, prefix="projects")
        path = os.path.join(d, f"{uuid.uuid4().hex}{ext}")
        total = 0
        try:
            with open(path, "wb") as f:
                while True:
                    chunk = await source.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise ValueError(
                            f"File too large (max {max_bytes // (1024 * 1024)} MB)"
                        )
                    f.write(chunk)
        except BaseException:
            try:
                os.unlink(path)
            except OSError:
                pass
            raise
        return path, total


def get_storage() -> LocalStorage:
    return LocalStorage()
