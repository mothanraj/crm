"""Project List: converted leads as projects, admin-only mutations,
employee view of own projects only, streamed image/audio files."""
import asyncio
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api import projects
from app.db.base import Base
from app.models import (
    Lead, LeadDocument, LeadStatus, LeadStatusHistory, Role, User,
)
from app.utils.storage import LocalStorage


class FakeUpload:
    def __init__(self, filename, data, content_type=""):
        self.filename = filename
        self.content_type = content_type
        self._data = data
        self._pos = 0

    async def read(self, size=-1):
        if self._pos >= len(self._data):
            return b""
        if size is None or size < 0:
            size = len(self._data) - self._pos
        chunk = self._data[self._pos:self._pos + size]
        self._pos += len(chunk)
        return chunk


@pytest.fixture()
def env(tmp_path, monkeypatch):
    engine = create_engine("sqlite://")
    tables = [
        Role.__table__, User.__table__, LeadStatus.__table__, Lead.__table__,
        LeadStatusHistory.__table__, LeadDocument.__table__,
    ]
    # Lead has FKs to lead_sources/products; create those tables too.
    from app.models import LeadSource, Product
    tables += [LeadSource.__table__, Product.__table__]
    Base.metadata.create_all(engine, tables=tables)
    db = sessionmaker(bind=engine)()

    admin_role = Role(name="ADMIN")
    emp_role = Role(name="EMPLOYEE")
    db.add_all([admin_role, emp_role])
    db.flush()
    admin = User(name="Admin", email="admin@test.local", password_hash="x", role_id=admin_role.id)
    emp1 = User(name="Emp One", email="e1@test.local", password_hash="x", role_id=emp_role.id)
    emp2 = User(name="Emp Two", email="e2@test.local", password_hash="x", role_id=emp_role.id)
    db.add_all([admin, emp1, emp2])
    db.flush()

    st_converted = LeadStatus(name="Converted")
    st_follow = LeadStatus(name="In Followup")
    db.add_all([st_converted, st_follow])
    db.flush()

    def lead(enq, status, emp, project_status="ONGOING", active=True, city="", location="", quotation_value=None):
        row = Lead(
            enquiry_number=enq, customer_name=f"Customer {enq}",
            contact_number="9999999999", status_id=status.id,
            primary_employee_id=emp.id if emp else None,
            project_status=project_status, is_active=active,
            city=city, location=location, quotation_value=quotation_value,
        )
        db.add(row)
        db.flush()
        return row

    conv_emp1_completed = lead("ENQ-C1", st_converted, emp1, "COMPLETED", quotation_value=150000)
    conv_emp2 = lead("ENQ-C2", st_converted, emp2, city="Chennai", location="12, Main Road, Trichy")
    conv_unassigned = lead("ENQ-C3", st_converted, None)
    follow_emp1 = lead("ENQ-F1", st_follow, emp1)
    conv_inactive = lead("ENQ-C4", st_converted, emp1, active=False)
    db.add(LeadStatusHistory(lead_id=conv_emp1_completed.id, new_status_id=st_converted.id))
    db.commit()

    storage_root = tmp_path / "storage"
    monkeypatch.setattr(projects, "get_storage", lambda: LocalStorage(str(storage_root)))
    monkeypatch.setattr(projects.settings, "STORAGE_DIR", str(storage_root), raising=False)
    monkeypatch.setattr(projects.settings, "PROJECT_MAX_UPLOAD_MB", 100, raising=False)

    yield {
        "db": db, "admin": admin, "emp1": emp1, "emp2": emp2,
        "conv_emp1_completed": conv_emp1_completed, "conv_emp2": conv_emp2,
        "conv_unassigned": conv_unassigned, "follow_emp1": follow_emp1,
        "conv_inactive": conv_inactive, "storage_root": storage_root,
        "tmp_path": tmp_path,
    }
    db.close()


def _ids(result):
    return {row["id"] for row in result["items"]}


def test_list_shows_only_active_converted_leads(env):
    db = env["db"]
    result = projects.list_projects(db=db, u=env["admin"])
    assert result["total"] == 3
    assert _ids(result) == {
        str(env["conv_emp1_completed"].id), str(env["conv_emp2"].id), str(env["conv_unassigned"].id),
    }
    assert result["summary"] == {
        "total": 3, "ongoing": 2, "completed": 1,
        "total_value": 150000, "ongoing_value": 0, "completed_value": 150000,
    }
    by_id = {row["id"]: row for row in result["items"]}
    assert by_id[str(env["conv_emp1_completed"].id)]["project_status"] == "COMPLETED"
    # New projects default to ONGOING.
    assert by_id[str(env["conv_emp2"].id)]["project_status"] == "ONGOING"
    assert by_id[str(env["conv_emp2"].id)]["primary_employee_name"] == "Emp Two"


def test_list_employee_sees_all_projects(env):
    db = env["db"]
    # Employees see the same full converted list as admins (view-only).
    mine = projects.list_projects(db=db, u=env["emp1"])
    assert _ids(mine) == {
        str(env["conv_emp1_completed"].id), str(env["conv_emp2"].id), str(env["conv_unassigned"].id),
    }
    assert mine["summary"] == {
        "total": 3, "ongoing": 2, "completed": 1,
        "total_value": 150000, "ongoing_value": 0, "completed_value": 150000,
    }

    completed = projects.list_projects(db=db, u=env["admin"], project_status="COMPLETED")
    assert _ids(completed) == {str(env["conv_emp1_completed"].id)}
    # Summary ignores the status filter but respects scope/search.
    assert completed["summary"]["completed"] == 1

    with pytest.raises(projects.HTTPException) as err:
        projects.list_projects(db=db, u=env["admin"], project_status="DONE")
    assert err.value.status_code == 400


def test_search_matches_detail_address_and_city(env):
    db = env["db"]
    target = str(env["conv_emp2"].id)

    # Detail address lives in `location`; the Location column shows `city`.
    # Both must be searchable, and the payload must carry both fields.
    by_address = projects.list_projects(db=db, u=env["admin"], search="Main Road")
    assert _ids(by_address) == {target}
    item = by_address["items"][0]
    assert item["location"] == "12, Main Road, Trichy"
    assert item["city"] == "Chennai"

    by_city = projects.list_projects(db=db, u=env["admin"], search="Chennai")
    assert _ids(by_city) == {target}

    # Employees see all projects, so location search is not scoped to them.
    other_emp = projects.list_projects(db=db, u=env["emp1"], search="Main Road")
    assert _ids(other_emp) == {target}


def test_project_status_change_admin_only(env):
    db = env["db"]
    lead = env["conv_emp2"]
    out = projects.set_project_status(
        lead.id, projects.ProjectStatusIn(project_status="completed"), db, env["admin"],
    )
    assert out == {"id": str(lead.id), "project_status": "COMPLETED"}
    assert db.get(Lead, lead.id).project_status == "COMPLETED"

    with pytest.raises(projects.HTTPException) as err:
        projects.set_project_status(
            lead.id, projects.ProjectStatusIn(project_status="ONGOING"), db, env["emp2"],
        )
    assert err.value.status_code == 403

    with pytest.raises(projects.HTTPException) as err:
        projects.set_project_status(
            lead.id, projects.ProjectStatusIn(project_status="DONE"), db, env["admin"],
        )
    assert err.value.status_code == 400

    # A non-converted lead is not a project.
    with pytest.raises(projects.HTTPException) as err:
        projects.set_project_status(
            env["follow_emp1"].id, projects.ProjectStatusIn(project_status="COMPLETED"), db, env["admin"],
        )
    assert err.value.status_code == 404


def test_contact_person_save_and_search(env):
    db = env["db"]
    lead = env["conv_emp2"]

    # One free-text field: any combination of name/phone/email, one per line.
    text = "Ravi Kumar\n9876543210\nravi@example.com"
    out = projects.set_contact_person(
        lead.id, projects.ContactPersonIn(contact_person=text), db, env["admin"],
    )
    assert out["contact_person"] == text

    listed = projects.list_projects(db=db, u=env["admin"], search="Ravi Kumar")
    assert str(lead.id) in _ids(listed)
    assert listed["items"][0]["contact_person"] == text

    # Name + phone only (no email) is equally fine; saving replaces the text.
    projects.set_contact_person(
        lead.id, projects.ContactPersonIn(contact_person="Ravi Kumar, 9123456780"), db, env["admin"],
    )
    assert db.get(Lead, lead.id).contact_person == "Ravi Kumar, 9123456780"

    # Clearing with "" works.
    projects.set_contact_person(
        lead.id, projects.ContactPersonIn(contact_person=""), db, env["admin"],
    )
    assert db.get(Lead, lead.id).contact_person == ""


def test_contact_person_admin_only_and_validation(env):
    db = env["db"]
    lead = env["conv_emp1_completed"]  # assigned to emp1

    with pytest.raises(projects.HTTPException) as err:
        projects.set_contact_person(
            lead.id, projects.ContactPersonIn(contact_person="X"), db, env["emp1"],
        )
    assert err.value.status_code == 403

    with pytest.raises(projects.HTTPException) as err:
        projects.set_contact_person(
            lead.id, projects.ContactPersonIn(contact_person="x" * 501), db, env["admin"],
        )
    assert err.value.status_code == 400

    # Rejected saves leave the stored value unchanged.
    assert db.get(Lead, lead.id).contact_person == ""

    # Non-converted leads are not projects.
    with pytest.raises(projects.HTTPException) as err:
        projects.set_contact_person(
            env["follow_emp1"].id,
            projects.ContactPersonIn(contact_person="X"),
            db, env["admin"],
        )
    assert err.value.status_code == 404


def test_upload_image_and_audio_admin_only(env):
    db = env["db"]
    lead = env["conv_emp1_completed"]

    out = asyncio.run(projects.upload_project_file(
        lead.id, FakeUpload("site photo.JPG", b"\xff\xd8fake-jpeg", "image/jpeg"), db, env["admin"],
    ))
    assert out["kind"] == "image" and out["size_bytes"] == len(b"\xff\xd8fake-jpeg")
    assert Path(db.get(LeadDocument, UUID(out["id"])).stored_path).is_file()

    out2 = asyncio.run(projects.upload_project_file(
        lead.id, FakeUpload("call-recording.m4a", b"fake-audio", "audio/mp4"), db, env["admin"],
    ))
    assert out2["kind"] == "audio" and out2["media_type"] == "audio/mp4"

    listed = projects.list_project_files(lead.id, db, env["admin"])
    assert sorted(f["name"] for f in listed["files"]) == ["call-recording.m4a", "site photo.JPG"]

    # Employees are view-only, even for their own project.
    with pytest.raises(projects.HTTPException) as err:
        asyncio.run(projects.upload_project_file(
            lead.id, FakeUpload("note.mp3", b"x", "audio/mpeg"), db, env["emp1"],
        ))
    assert err.value.status_code == 403


def test_upload_rejects_bad_type_and_oversize(env, monkeypatch):
    db = env["db"]
    lead = env["conv_emp1_completed"]

    with pytest.raises(projects.HTTPException) as err:
        asyncio.run(projects.upload_project_file(
            lead.id, FakeUpload("evil.exe", b"MZ", "application/octet-stream"), db, env["admin"],
        ))
    assert err.value.status_code == 400

    with pytest.raises(projects.HTTPException) as err:
        asyncio.run(projects.upload_project_file(
            lead.id, FakeUpload("page.html", b"<script>x</script>", "text/html"), db, env["admin"],
        ))
    assert err.value.status_code == 400

    monkeypatch.setattr(projects.settings, "PROJECT_MAX_UPLOAD_MB", 1, raising=False)
    big = b"x" * (1024 * 1024 + 1)
    with pytest.raises(projects.HTTPException) as err:
        asyncio.run(projects.upload_project_file(
            lead.id, FakeUpload("long.mp3", big, "audio/mpeg"), db, env["admin"],
        ))
    assert err.value.status_code == 413
    # Partial file cleaned up, no DB row left behind.
    assert db.query(LeadDocument).count() == 0
    leftovers = list((env["storage_root"] / "projects").rglob("*")) if (env["storage_root"] / "projects").exists() else []
    assert [p for p in leftovers if p.is_file()] == []


def test_content_access_scoping_and_delete(env):
    db = env["db"]
    lead = env["conv_emp1_completed"]
    uploaded = asyncio.run(projects.upload_project_file(
        lead.id, FakeUpload("photo.png", b"\x89PNG", "image/png"), db, env["admin"],
    ))
    doc_id = UUID(uploaded["id"])

    # Any employee may preview any project's files (view-only), as may admin.
    resp = projects.get_project_file_content(lead.id, doc_id, "", db, env["emp1"])
    assert resp.media_type == "image/png"
    assert Path(resp.path).name.endswith(".png")
    projects.get_project_file_content(lead.id, doc_id, "1", db, env["admin"])
    other = projects.get_project_file_content(lead.id, doc_id, "", db, env["emp2"])
    assert other.media_type == "image/png"

    # Employee cannot delete; admin delete removes row and file.
    with pytest.raises(projects.HTTPException) as err:
        projects.delete_project_file(lead.id, doc_id, db, env["emp1"])
    assert err.value.status_code == 403

    stored = Path(resp.path)
    out = projects.delete_project_file(lead.id, doc_id, db, env["admin"])
    assert out["deleted"] is True
    assert db.get(LeadDocument, doc_id) is None
    assert not stored.exists()
