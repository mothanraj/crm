"""Project List: converted leads as projects, admin-only mutations,
employee view of own projects only, streamed image/audio files."""
import asyncio
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api import projects
from app.db.base import Base
from app.models import (
    EnquirySequence, Lead, LeadActivity, LeadAssignment, LeadDocument, LeadReassignmentRequest, LeadSource,
    LeadStatus, LeadStatusHistory, Notification, Product, ProductAlias, Quotation,
    Role, SiteVisit, User,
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
        LeadStatusHistory.__table__, LeadActivity.__table__, LeadAssignment.__table__,
        LeadDocument.__table__, LeadReassignmentRequest.__table__, Quotation.__table__,
        SiteVisit.__table__, Notification.__table__,
        LeadSource.__table__, Product.__table__, ProductAlias.__table__,
        EnquirySequence.__table__,
    ]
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
    db.add(Product(name="Two Post Stack Parking", price_per_car=500000, is_active=True))
    db.add(LeadSource(name="Direct Call", is_active=True))
    db.flush()

    def lead(enq, status, emp, project_status="ONGOING", active=True, city="", location="", quotation_value=None):
        row = Lead(
            enquiry_number=enq, customer_name=f"Customer {enq}",
            contact_number="9999999999", contact_number_norm="9999999999", status_id=status.id,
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
        "under_amc": 0, "not_under_amc": 0,
        "total_value": 150000, "ongoing_value": 0, "completed_value": 150000,
        "under_amc_value": 0, "not_under_amc_value": 0,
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
        "under_amc": 0, "not_under_amc": 0,
        "total_value": 150000, "ongoing_value": 0, "completed_value": 150000,
        "under_amc_value": 0, "not_under_amc_value": 0,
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


def test_project_status_amc_values(env):
    db = env["db"]

    # UNDER_AMC / NOT_UNDER_AMC are valid on create and status change.
    out = projects.create_project(
        _project_body(project_status="UNDER_AMC", contact_number="9123456780"), db, env["admin"],
    )
    assert out["project_status"] == "UNDER_AMC"

    listed = projects.list_projects(db=db, u=env["admin"], project_status="UNDER_AMC")
    assert out["id"] in _ids(listed)
    assert listed["summary"]["under_amc"] == 1
    assert listed["summary"]["under_amc_value"] == 2500000

    lead = env["conv_emp2"]
    out2 = projects.set_project_status(
        lead.id, projects.ProjectStatusIn(project_status="NOT_UNDER_AMC"), db, env["admin"],
    )
    assert out2 == {"id": str(lead.id), "project_status": "NOT_UNDER_AMC"}

    listed2 = projects.list_projects(db=db, u=env["admin"], project_status="NOT_UNDER_AMC")
    assert str(lead.id) in _ids(listed2)

    # Unknown statuses are still rejected.
    with pytest.raises(projects.HTTPException) as err:
        projects.set_project_status(
            lead.id, projects.ProjectStatusIn(project_status="AMC"), db, env["admin"],
        )
    assert err.value.status_code == 400
    with pytest.raises(projects.HTTPException) as err:
        projects.list_projects(db=db, u=env["admin"], project_status="AMC")
    assert err.value.status_code == 400


def test_project_configurations(env):
    db = env["db"]
    lead = env["conv_emp2"]
    cfg = "3x3 Ground -6,-5,-4,-3,-2,-1,+1,+2,+3"

    # Add via the API; duplicates are ignored.
    out = projects.add_project_configuration(
        lead.id, projects.ProjectConfigurationIn(configuration=cfg), db, env["admin"],
    )
    assert out["configurations"] == [cfg]

    out = projects.add_project_configuration(
        lead.id, projects.ProjectConfigurationIn(configuration=cfg), db, env["admin"],
    )
    assert out["configurations"] == [cfg]

    # A second, different configuration is appended.
    cfg2 = "2x2 Base -1,+1"
    out = projects.add_project_configuration(
        lead.id, projects.ProjectConfigurationIn(configuration=cfg2), db, env["admin"],
    )
    assert out["configurations"] == [cfg, cfg2]

    # The list is exposed on the project dict.
    listed = projects.list_projects(db=db, u=env["admin"])
    item = next(i for i in listed["items"] if i["id"] == str(lead.id))
    assert item["configurations"] == [cfg, cfg2]

    # Remove one configuration.
    out = projects.remove_project_configuration(lead.id, cfg, db, env["admin"])
    assert out["configurations"] == [cfg2]

    # Unknown config -> 404; blank config -> 400.
    with pytest.raises(projects.HTTPException) as err:
        projects.remove_project_configuration(lead.id, cfg, db, env["admin"])
    assert err.value.status_code == 404
    with pytest.raises(projects.HTTPException) as err:
        projects.add_project_configuration(
            lead.id, projects.ProjectConfigurationIn(configuration="  "), db, env["admin"],
        )
    assert err.value.status_code == 400

    # Mutations are admin-only.
    with pytest.raises(projects.HTTPException) as err:
        projects.add_project_configuration(
            lead.id, projects.ProjectConfigurationIn(configuration=cfg2), db, env["emp1"],
        )
    assert err.value.status_code == 403

    # create_project accepts an initial configurations list.
    created = projects.create_project(
        _project_body(contact_number="9123456780", configurations=[cfg]),
        db, env["admin"],
    )
    assert created["configurations"] == [cfg]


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
def _project_body(**overrides):
    body = {
        "customer_name": "Ravi Kumar",
        "company_name": "Acme Industries",
        "contact_number": "9876543210",
        "city": "Chennai",
        "enquiry_date": date.today() - timedelta(days=2),
        "product_name": "Two Post Stack Parking",
        "number_of_cars": "4",
        "quotation_value": 2500000,
        "project_status": "ONGOING",
        "contact_person": "Ravi Kumar\n9876543210",
    }
    body.update(overrides)
    return projects.ProjectCreate(**body)


def test_create_project_full_details_and_listing(env):
    db = env["db"]
    out = projects.create_project(_project_body(project_status="COMPLETED"), db, env["admin"])

    assert out["enquiry_number"] == "ENQ-000001"
    assert out["customer_name"] == "Ravi Kumar"
    assert out["company_name"] == "Acme Industries"
    assert out["contact_number"] == "9876543210"
    assert out["city"] == "Chennai"
    assert out["product_name"] == "Two Post Stack Parking"
    assert out["quantity_num"] == 4
    assert out["quotation_value"] == "2500000"
    assert out["project_status"] == "COMPLETED"
    assert out["contact_person"] == "Ravi Kumar\n9876543210"

    lead = db.get(Lead, UUID(out["id"]))
    assert lead.status_id == env["conv_emp1_completed"].status_id
    assert lead.sla_state == "COMPLETED"
    assert lead.primary_employee_id is None
    assert lead.lead_value and float(lead.lead_value) > 0
    hist = db.query(LeadStatusHistory).filter_by(lead_id=lead.id).all()
    assert len(hist) == 1
    assert hist[0].new_status_id == env["conv_emp1_completed"].status_id
    assert hist[0].reason == "admin add converted project"

    listed = projects.list_projects(db=db, u=env["admin"])
    assert listed["total"] == 4
    assert listed["summary"]["completed"] == 2
    assert listed["summary"]["total_value"] == 2650000
    assert out["id"] in _ids(listed)
    assert _ids(projects.list_projects(db=db, u=env["admin"], search="Ravi Kumar")) == {out["id"]}
    assert out["id"] in _ids(projects.list_projects(db=db, u=env["admin"], search="Chennai"))


def test_create_project_admin_only(env):
    with pytest.raises(projects.HTTPException) as err:
        projects.create_project(_project_body(), env["db"], env["emp1"])
    assert err.value.status_code == 403
    assert env["db"].query(Lead).count() == 5
    assert env["db"].query(LeadStatusHistory).count() == 1


def test_create_project_validation(env):
    db = env["db"]
    with pytest.raises(projects.HTTPException) as err:
        projects.create_project(_project_body(
            contact_number="12345", enquiry_date=date.today() + timedelta(days=1),
            number_of_cars="3", product_name="Two Post Stack Parking",
            quotation_value=Decimal("-1"), contact_person="x" * 501,
            project_status="DONE", enquiry_number="x" * 65,
        ), db, env["admin"])
    detail = err.value.detail
    assert err.value.status_code == 400
    assert "Contact No." in detail
    assert "Date Received" in detail
    assert "No. of Cars" in detail
    assert "Project Value" in detail
    assert "Contact person" in detail
    assert "Project status" in detail
    assert "Enquiry number" in detail
    assert db.query(Lead).count() == 5

    # Duplicate phone and invalid product are also rejected.
    with pytest.raises(projects.HTTPException) as err:
        projects.create_project(_project_body(
            contact_number="9999999999", product_name="Hovercraft",
        ), db, env["admin"])
    assert "duplicate phone" in err.value.detail
    assert "Product / Type" in err.value.detail

    # Contact No. is required (no email field in Add Project).
    with pytest.raises(projects.HTTPException) as err:
        projects.create_project(_project_body(contact_number=""), db, env["admin"])
    assert "Contact No." in err.value.detail
    assert db.query(Lead).count() == 5


def test_create_project_custom_enquiry_number(env):
    db = env["db"]
    out = projects.create_project(_project_body(enquiry_number=" ENQ-000900 "), db, env["admin"])
    assert out["enquiry_number"] == "ENQ-000900"
    assert db.query(EnquirySequence).first().last_number == 900

    # Next project without a typed number continues above the custom one.
    out2 = projects.create_project(_project_body(contact_number="9123456780"), db, env["admin"])
    assert out2["enquiry_number"] == "ENQ-000901"

    # Duplicate custom number (case-insensitive) is rejected.
    with pytest.raises(projects.HTTPException) as err:
        projects.create_project(_project_body(
            contact_number="9123456781", enquiry_number="enq-000900",
        ), db, env["admin"])
    assert err.value.status_code == 400
    assert "already exists" in err.value.detail
    assert db.query(Lead).count() == 7


def test_create_project_minimal_and_missing_converted_status(env):
    db = env["db"]
    out = projects.create_project(_project_body(
        contact_number="9123456780", company_name="", city="",
        product_name="", number_of_cars="", quotation_value=None,
        contact_person="", enquiry_date=None,
    ), db, env["admin"])
    assert out["project_status"] == "ONGOING"
    assert out["quotation_value"] is None
    assert db.get(Lead, UUID(out["id"])).sla_state == "COMPLETED"

    st = db.query(LeadStatus).filter_by(name="Converted").first()
    st.name = "Converted-Renamed"
    db.commit()
    with pytest.raises(projects.HTTPException) as err:
        projects.create_project(_project_body(contact_number="9123456781"), db, env["admin"])
    assert err.value.status_code == 400
    assert "Converted" in err.value.detail


def test_company_logo_upload_replace_delete_and_employee_visibility(env):
    db = env["db"]
    created = projects.create_project(_project_body(contact_number="9123456782"), db, env["admin"])
    lid = UUID(created["id"])

    # Uploaded project photos must never become the card logo, and the logo
    # must stay out of the View files gallery.
    photo = asyncio.run(projects.upload_project_file(
        lid, FakeUpload("site.png", b"\x89PNG-photo", "image/png"), db, env["admin"],
    ))
    logo1 = asyncio.run(projects.upload_company_logo(
        lid, FakeUpload("first-logo.png", b"\x89PNG-logo1", "image/png"), db, env["admin"],
    ))
    assert logo1["kind"] == "image" and logo1["media_type"] == "image/png"
    first_path = Path(db.get(LeadDocument, UUID(logo1["id"])).stored_path)

    admin_item = next(i for i in projects.list_projects(db=db, u=env["admin"])["items"] if i["id"] == created["id"])
    assert admin_item["logo"]["id"] == logo1["id"]
    assert [f["id"] for f in admin_item["files"]] == [photo["id"]]
    assert admin_item["files_count"] == 1

    # Admin-created converted project is visible to employees (view-only),
    # including its company logo.
    emp_item = next(i for i in projects.list_projects(db=db, u=env["emp1"])["items"] if i["id"] == created["id"])
    assert emp_item["logo"]["id"] == logo1["id"]
    resp = projects.get_project_file_content(lid, UUID(logo1["id"]), "", db, env["emp1"])
    assert resp.media_type == "image/png"

    # Replacing the logo deletes the previous row and file.
    logo2 = asyncio.run(projects.upload_company_logo(
        lid, FakeUpload("second-logo.jpg", b"\xff\xd8logo2", "image/jpeg"), db, env["admin"],
    ))
    second_path = Path(db.get(LeadDocument, UUID(logo2["id"])).stored_path)
    assert not first_path.exists()
    assert db.query(LeadDocument).filter_by(lead_id=lid, document_type=projects.PROJECT_LOGO_DOC_TYPE).count() == 1
    item = next(i for i in projects.list_projects(db=db, u=env["admin"])["items"] if i["id"] == created["id"])
    assert item["logo"]["id"] == logo2["id"]

    out = projects.delete_company_logo(lid, db, env["admin"])
    assert out == {"deleted": True}
    assert not second_path.exists()
    assert db.query(LeadDocument).filter_by(lead_id=lid, document_type=projects.PROJECT_LOGO_DOC_TYPE).count() == 0
    with pytest.raises(projects.HTTPException) as err:
        projects.delete_company_logo(lid, db, env["admin"])
    assert err.value.status_code == 404


def test_company_logo_admin_only_and_image_only(env):
    db = env["db"]
    lead = env["conv_emp2"]

    with pytest.raises(projects.HTTPException) as err:
        asyncio.run(projects.upload_company_logo(
            lead.id, FakeUpload("logo.png", b"\x89PNG", "image/png"), db, env["emp2"],
        ))
    assert err.value.status_code == 403

    for name, ctype in [("evil.exe", "application/octet-stream"), ("logo.svg", "image/svg+xml"), ("clip.mp3", "audio/mpeg")]:
        with pytest.raises(projects.HTTPException) as err:
            asyncio.run(projects.upload_company_logo(
                lead.id, FakeUpload(name, b"x", ctype), db, env["admin"],
            ))
        assert err.value.status_code == 400

    asyncio.run(projects.upload_company_logo(
        lead.id, FakeUpload("logo.png", b"\x89PNG", "image/png"), db, env["admin"],
    ))
    with pytest.raises(projects.HTTPException) as err:
        projects.delete_company_logo(lead.id, db, env["emp2"])
    assert err.value.status_code == 403
    assert db.query(LeadDocument).filter_by(lead_id=lead.id, document_type=projects.PROJECT_LOGO_DOC_TYPE).count() == 1


def test_added_project_excluded_from_all_lead_views(env):
    from app.api import dashboard, leads

    db = env["db"]
    created = projects.create_project(_project_body(contact_number="9123456783"), db, env["admin"])
    pid = UUID(created["id"])
    assert created["is_added_project"] is True
    assert db.get(Lead, env["conv_emp2"].id).is_added_project is False

    # Still visible in Project List for both roles.
    assert created["id"] in _ids(projects.list_projects(db=db, u=env["admin"]))
    assert created["id"] in _ids(projects.list_projects(db=db, u=env["emp1"]))

    # Excluded from Leads, Employee Leads summary, dashboard counts and lead detail.
    leads._LEAD_COUNT_CACHE.clear()
    lead_items = leads.list_leads(db=db, u=env["admin"], light="1")["items"]
    assert created["id"] not in {i["id"] for i in lead_items}
    assert str(env["conv_emp2"].id) in {i["id"] for i in lead_items}
    leads._EMPLOYEE_SUMMARY_CACHE.clear()
    summary = leads.employee_summary(db=db, u=env["admin"])
    assert summary["total"] == 4
    matrix = dashboard._by_source_matrix(db)
    assert sum(row.get("total", 0) for row in matrix.values()) == 4
    with pytest.raises(projects.HTTPException) as err:
        leads.get_lead(pid, db, env["admin"])
    assert err.value.status_code == 404
    with pytest.raises(projects.HTTPException) as err:
        leads._owned_lead(db, pid, env["admin"])
    assert err.value.status_code == 404


def test_delete_added_project_admin_only_with_file_cleanup(env):
    db = env["db"]
    created = projects.create_project(_project_body(contact_number="9123456784"), db, env["admin"])
    pid = UUID(created["id"])

    media = asyncio.run(projects.upload_project_file(
        pid, FakeUpload("photo.jpg", b"\xff\xd8photo", "image/jpeg"), db, env["admin"],
    ))
    logo = asyncio.run(projects.upload_company_logo(
        pid, FakeUpload("logo.png", b"\x89PNG", "image/png"), db, env["admin"],
    ))
    media_path = Path(db.get(LeadDocument, UUID(media["id"])).stored_path)
    logo_path = Path(db.get(LeadDocument, UUID(logo["id"])).stored_path)
    assert media_path.is_file() and logo_path.is_file()
    assert projects.list_projects(db=db, u=env["admin"])["total"] == 4

    # Employees cannot delete an added project.
    with pytest.raises(projects.HTTPException) as err:
        projects.delete_added_project(pid, db, env["emp1"])
    assert err.value.status_code == 403

    # CRM-converted leads cannot be deleted through this endpoint.
    with pytest.raises(projects.HTTPException) as err:
        projects.delete_added_project(env["conv_emp2"].id, db, env["admin"])
    assert err.value.status_code == 404
    assert db.get(Lead, env["conv_emp2"].id).is_active is True

    out = projects.delete_added_project(pid, db, env["admin"])
    assert out == {"id": str(pid), "deleted": True}
    assert db.get(Lead, pid).is_active is False
    assert db.query(LeadDocument).filter_by(lead_id=pid).count() == 0
    assert not media_path.exists() and not logo_path.exists()
    listed = projects.list_projects(db=db, u=env["admin"])
    assert str(pid) not in _ids(listed)
    assert listed["total"] == 3
    assert listed["summary"]["total"] == 3
    assert listed["summary"]["total_value"] == 150000

    # A second delete of the same project is a 404.
    with pytest.raises(projects.HTTPException) as err:
        projects.delete_added_project(pid, db, env["admin"])
    assert err.value.status_code == 404


def test_backfill_marks_legacy_added_projects(env):
    import importlib.util
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    db = env["db"]
    legacy = env["conv_emp2"]
    db.add(LeadStatusHistory(
        lead_id=legacy.id, new_status_id=legacy.status_id,
        changed_by=env["admin"].id, reason="admin add converted project",
    ))
    db.commit()
    assert db.get(Lead, legacy.id).is_added_project is False

    path = Path(__file__).resolve().parents[1] / "alembic/versions/p5c6d7e8f9a0_backfill_added_project.py"
    spec = importlib.util.spec_from_file_location("backfill_added_project", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    ctx = MigrationContext.configure(db.connection())
    with Operations.context(ctx):
        module.upgrade()
    db.expire_all()
    assert db.get(Lead, legacy.id).is_added_project is True
    assert db.get(Lead, env["conv_emp1_completed"].id).is_added_project is False


def test_employee_can_view_other_employees_converted_lead_read_only(env):
    from app.api import leads

    db = env["db"]
    # Employee viewing Project List can open a CRM-converted lead owned by
    # another employee as a read-only detail (Image 2, not "Not assigned").
    detail = leads.get_lead(env["conv_emp2"].id, db, env["emp1"])
    assert detail["enquiry_number"] == "ENQ-C2"
    # But mutations stay locked.
    with pytest.raises(projects.HTTPException) as err:
        leads._owned_lead(db, env["conv_emp2"].id, env["emp1"])
    assert err.value.status_code == 403
    # Non-converted leads assigned to someone else are still inaccessible.
    with pytest.raises(projects.HTTPException) as err:
        leads.get_lead(env["follow_emp1"].id, db, env["emp2"])
    assert err.value.status_code == 403
    # Admin-added projects never open a lead detail.
    created = projects.create_project(_project_body(contact_number="9123456788"), db, env["admin"])
    with pytest.raises(projects.HTTPException) as err:
        leads.get_lead(UUID(created["id"]), db, env["emp1"])
    assert err.value.status_code == 404


