"""Regression tests for production-hardening fixes."""
import asyncio
import io

from starlette.datastructures import UploadFile
from starlette.requests import Request

from app.core.http_middleware import Limit, _WindowLimiter
from app.main import unhandled_error
from app.services.email_service import _h
from app.services.ttl_cache import TTLCache, invalidate_all, register
from app.utils.uploads import read_bounded


def test_rate_limiter_enforces_window():
    limiter = _WindowLimiter()
    limit = Limit(2, 60.0)
    assert limiter.check("ip|/api/auth/login", limit)[0] is True
    assert limiter.check("ip|/api/auth/login", limit)[0] is True
    allowed, retry_after = limiter.check("ip|/api/auth/login", limit)
    assert allowed is False
    assert retry_after >= 1


def test_unhandled_error_does_not_leak_exception_text():
    scope = {"type": "http", "method": "GET", "path": "/x", "headers": [],
             "query_string": b"", "state": {"request_id": "req123"}}
    response = asyncio.run(unhandled_error(Request(scope), RuntimeError("SECRET_SQL_DETAIL")))
    assert response.status_code == 500
    assert b"SECRET_SQL_DETAIL" not in response.body
    assert b"req123" in response.body


def test_email_html_escapes_lead_data():
    assert _h("<script>alert(1)</script>") == "&lt;script&gt;alert(1)&lt;/script&gt;"
    assert _h(None) == ""


def test_read_bounded_rejects_oversized_upload():
    upload = UploadFile(file=io.BytesIO(b"x" * 2048), filename="big.xlsx")
    try:
        asyncio.run(read_bounded(upload, 1024, "Workbook"))
        raise AssertionError("oversized upload was accepted")
    except Exception as exc:
        assert getattr(exc, "status_code", None) == 413


def test_ttl_cache_jitter_and_invalidation():
    cache = register(TTLCache(ttl_seconds=60, maxsize=8, jitter=0.2))
    cache.set("key", "value")
    expires_at = cache._data["key"][0]
    assert cache.get("key") == "value"
    import time
    now = time.monotonic()
    assert 48 <= expires_at - now <= 72
    invalidate_all()
    assert cache.get("key") is None
