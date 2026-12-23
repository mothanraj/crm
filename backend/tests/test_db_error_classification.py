"""get_db error classification: connection failures -> 503, others propagate.

Regression: a missing table (migration not yet run) raised ProgrammingError,
which is a DBAPIError — converting every DBAPIError to 503 made it look like
"database down" and hid the real cause.
"""
import pytest
from fastapi import HTTPException
from sqlalchemy.exc import OperationalError, ProgrammingError

from app.db import session as session_module


class _FakeSession:
    def rollback(self):
        pass

    def close(self):
        pass


def _drive_to_yield(monkeypatch):
    monkeypatch.setattr(session_module, "SessionLocal", lambda: _FakeSession())
    gen = session_module.get_db()
    assert gen.send(None) is not None  # yields the fake session
    return gen


def test_operational_error_becomes_503(monkeypatch):
    gen = _drive_to_yield(monkeypatch)
    with pytest.raises(HTTPException) as excinfo:
        gen.throw(OperationalError("SELECT 1", {}, Exception("connection refused")))
    assert excinfo.value.status_code == 503


def test_programming_error_propagates(monkeypatch):
    gen = _drive_to_yield(monkeypatch)
    err = ProgrammingError("SELECT 1 FROM quotation_templates", {}, Exception('relation "quotation_templates" does not exist'))
    with pytest.raises(ProgrammingError):
        gen.throw(err)


def test_session_create_operational_error_becomes_503(monkeypatch):
    def boom():
        raise OperationalError("SELECT 1", {}, Exception("timeout"))

    monkeypatch.setattr(session_module, "SessionLocal", boom)
    gen = session_module.get_db()
    with pytest.raises(HTTPException) as excinfo:
        next(gen)
    assert excinfo.value.status_code == 503
