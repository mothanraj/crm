"""Project List: converted leads as projects, admin-only mutations,
employee view of own projects only, streamed image/audio files."""
import asyncio
from datetime import date, timedelta
from io import BytesIO
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import openpyxl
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
from app.services.project_export import HEADERS, build_project_excel, build_project_pdf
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
        "total": 3, "ongoing": 2, "completed": 1, "on_hold": 0,
        "under_amc": 0, "not_under_amc": 1,
        "total_value": 150000, "ongoing_value": 0, "completed_value": 150000,
        "on_hold_value": 0,
        "under_amc_value": 0, "not_under_amc_value": 150000,
    }
    by_id = {row["id"]: row for row in result["items"]}
    assert by_id[str(env["conv_emp1_completed"].id)]["project_status"] == "COMPLETED"
    assert by_id[str(env["conv_emp1_completed"].id)]["amc_status"] == "NOT_UNDER_AMC"
    assert by_id[str(env["conv_emp2"].id)]["amc_status"] == "NOT_UNDER_AMC"
    # New projects default to ONGOING.
    assert by_id[str(env["conv_emp2"].id)]["project_status"] == "ONGOING"
    assert by_id[str(env["conv_emp2"].id)]["primary_employee_name"] == "Emp Two"


def test_list_orders_newest_enquiry_date_first(env):
    db = env["db"]
    env["conv_emp1_completed"].enquiry_date = date(2026, 6, 30)
    env["conv_emp2"].enquiry_date = date(2026, 10, 30)
    env["conv_unassigned"].enquiry_date = date(2026, 7, 8)
    db.commit()

    items = projects.list_projects(db=db, u=env["admin"])["items"]
    assert [row["id"] for row in items] == [
        str(env["conv_emp2"].id),
        str(env["conv_unassigned"].id),
        str(env["conv_emp1_completed"].id),
    ]


def test_list_employee_sees_all_projects(env):
    db = env["db"]
    # Employees see the same full converted list as admins (view-only).
    mine = projects.list_projects(db=db, u=env["emp1"])
    assert _ids(mine) == {
        str(env["conv_emp1_completed"].id), str(env["conv_emp2"].id), str(env["conv_unassigned"].id),
    }
    assert mine["summary"] == {
        "total": 3, "ongoing": 2, "completed": 1, "on_hold": 0,
        "under_amc": 0, "not_under_amc": 1,
        "total_value": 150000, "ongoing_value": 0, "completed_value": 150000,
        "on_hold_value": 0,
        "under_amc_value": 0, "not_under_amc_value": 150000,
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

    # Converted CRM leads with only a city still expose state and district,
    # and those parts are searchable.
    filled = projects.list_projects(db=db, u=env["admin"], search="Tamil Nadu")
    assert target in _ids(filled)
    item = [i for i in filled["items"] if i["id"] == target][0]
    assert item["state"] == "Tamil Nadu"
    assert item["district"] == "Chennai"
    assert item["area"] != "Chennai"
    by_district = projects.list_projects(db=db, u=env["admin"], search="Chennai")
    assert target in _ids(by_district)


def test_project_status_change_admin_only(env):
    db = env["db"]
    lead = env["conv_emp2"]
    out = projects.set_project_status(
        lead.id, projects.ProjectStatusIn(project_status="completed"), db, env["admin"],
    )
    assert out["id"] == str(lead.id)
    assert out["project_status"] == "COMPLETED"
    # Completing a project starts a 1-year Under AMC term automatically.
    assert out["amc_status"] == "UNDER_AMC"
    assert out["amc_end_date"] == str(projects._plus_one_year(projects._today()))
    assert db.get(Lead, lead.id).project_status == "COMPLETED"
    assert db.get(Lead, lead.id).amc_status == "UNDER_AMC"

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


def test_on_hold_project_status_summary_and_export(env):
    db = env["db"]
    out = projects.create_project(_project_body(
        project_status="ON_HOLD", quotation_value=250000,
        contact_number="9123456781",
    ), db, env["admin"])
    assert out["project_status"] == "ON_HOLD"
    assert out["amc_status"] == "NOT_UNDER_AMC"
    hold_id = str(out["id"])
    stored = db.get(Lead, UUID(hold_id))
    assert (stored.project_status, stored.amc_status, stored.amc_end_date) == (
        "ON_HOLD", "NOT_UNDER_AMC", None,
    )

    listed = projects.list_projects(db=db, u=env["admin"])
    assert listed["summary"]["on_hold"] == 1
    assert listed["summary"]["on_hold_value"] == 250000
    assert listed["summary"]["ongoing"] == 2
    assert listed["summary"]["total"] == 4
    assert listed["summary"]["total_value"] == 400000

    filtered = projects.list_projects(db=db, u=env["admin"], project_status="ON_HOLD")
    assert _ids(filtered) == {hold_id}

    res = projects.export_projects(
        format="excel", project_status="ON_HOLD", db=db, u=env["admin"],
    )
    ws = openpyxl.load_workbook(BytesIO(_collect_stream(res))).active
    assert any("On Hold" in str(cell.value) for row in ws.iter_rows() for cell in row)

    # Moving a Completed, Under AMC project to On Hold clears AMC.
    done = env["conv_emp1_completed"]
    projects.set_project_status(
        done.id, projects.ProjectStatusIn(project_status="ONGOING"), db, env["admin"],
    )
    projects.set_project_status(
        done.id, projects.ProjectStatusIn(project_status="COMPLETED"), db, env["admin"],
    )
    assert db.get(Lead, done.id).amc_status == "UNDER_AMC"
    held = projects.set_project_status(
        done.id, projects.ProjectStatusIn(project_status="on_hold"), db, env["admin"],
    )
    assert held["project_status"] == "ON_HOLD"
    assert held["amc_status"] == "NOT_UNDER_AMC"
    assert held["amc_end_date"] is None
    assert db.get(Lead, done.id).amc_end_date is None

    # Completing an On Hold project starts a fresh 1-year AMC term.
    resumed = projects.set_project_status(
        done.id, projects.ProjectStatusIn(project_status="COMPLETED"), db, env["admin"],
    )
    assert resumed["amc_status"] == "UNDER_AMC"
    assert resumed["amc_end_date"] == str(projects._plus_one_year(projects._today()))

    with pytest.raises(projects.HTTPException) as err:
        projects.set_project_status(
            done.id, projects.ProjectStatusIn(project_status="ON HOLD"), db, env["admin"],
        )
    assert err.value.status_code == 400


def test_progress_and_amc_are_separate_terms(env):
    db = env["db"]
    lead = env["conv_emp1_completed"]  # already Completed, AMC Not by default

    # Progress no longer accepts AMC values anywhere.
    count = db.query(Lead).count()
    with pytest.raises(projects.HTTPException) as err:
        projects.create_project(
            _project_body(project_status="UNDER_AMC", contact_number="9123456780"), db, env["admin"],
        )
    assert err.value.status_code == 400
    assert db.query(Lead).count() == count
    with pytest.raises(projects.HTTPException) as err:
        projects.list_projects(db=db, u=env["admin"], project_status="UNDER_AMC")
    assert err.value.status_code == 400
    with pytest.raises(projects.HTTPException) as err:
        projects.set_project_status(
            lead.id, projects.ProjectStatusIn(project_status="NOT_UNDER_AMC"), db, env["admin"],
        )
    assert err.value.status_code == 400

    # Manual Under AMC with a custom expiry date.
    custom_end = projects._today() + timedelta(days=400)
    out = projects.set_project_amc(
        lead.id,
        projects.ProjectAmcIn(amc_status="under_amc", amc_end_date=custom_end),
        db, env["admin"],
    )
    assert out == {
        "id": str(lead.id), "amc_status": "UNDER_AMC",
        "amc_end_date": str(custom_end),
    }
    listed = projects.list_projects(db=db, u=env["admin"], amc_status="UNDER_AMC")
    assert str(lead.id) in _ids(listed)
    assert listed["summary"]["under_amc"] == 1
    assert listed["summary"]["under_amc_value"] == 150000
    assert listed["summary"]["not_under_amc"] == 0

    # A past expiry date is rejected and changes nothing.
    with pytest.raises(projects.HTTPException) as err:
        projects.set_project_amc(
            lead.id,
            projects.ProjectAmcIn(
                amc_status="UNDER_AMC",
                amc_end_date=projects._today() - timedelta(days=1),
            ),
            db, env["admin"],
        )
    assert err.value.status_code == 400
    assert db.get(Lead, lead.id).amc_end_date == custom_end

    # Employees cannot change AMC (view-only Project List).
    with pytest.raises(projects.HTTPException) as err:
        projects.set_project_amc(
            lead.id, projects.ProjectAmcIn(amc_status="NOT_UNDER_AMC"), db, env["emp1"],
        )
    assert err.value.status_code == 403

    # Unknown AMC values are rejected.
    with pytest.raises(projects.HTTPException) as err:
        projects.set_project_amc(
            lead.id, projects.ProjectAmcIn(amc_status="AMC"), db, env["admin"],
        )
    assert err.value.status_code == 400

    # Blank expiry defaults to a fresh 1-year term; Not under AMC clears it.
    projects.set_project_amc(
        lead.id, projects.ProjectAmcIn(amc_status="NOT_UNDER_AMC"), db, env["admin"],
    )
    stored = db.get(Lead, lead.id)
    assert (stored.amc_status, stored.amc_end_date) == ("NOT_UNDER_AMC", None)
    out = projects.set_project_amc(
        lead.id, projects.ProjectAmcIn(amc_status="UNDER_AMC"), db, env["admin"],
    )
    assert out["amc_end_date"] == str(projects._plus_one_year(projects._today()))

    # An expired term behaves as Not under AMC everywhere, while the
    # project itself stays Completed.
    stored.amc_end_date = projects._today() - timedelta(days=1)
    db.commit()
    listed = projects.list_projects(db=db, u=env["admin"])
    item = [i for i in listed["items"] if i["id"] == str(lead.id)][0]
    assert item["project_status"] == "COMPLETED"
    assert item["amc_status"] == "NOT_UNDER_AMC"
    assert listed["summary"]["under_amc"] == 0
    assert listed["summary"]["not_under_amc"] == 1
    under = projects.list_projects(db=db, u=env["admin"], amc_status="UNDER_AMC")
    assert str(lead.id) not in _ids(under)
    not_under = projects.list_projects(db=db, u=env["admin"], amc_status="NOT_UNDER_AMC")
    assert str(lead.id) in _ids(not_under)

    # Moving progress back to OnGoing clears AMC; completing again starts
    # a fresh 1-year Under AMC term.
    out = projects.set_project_status(
        lead.id, projects.ProjectStatusIn(project_status="ONGOING"), db, env["admin"],
    )
    assert out["project_status"] == "ONGOING"
    assert out["amc_status"] == "NOT_UNDER_AMC"
    assert out["amc_end_date"] is None
    stored = db.get(Lead, lead.id)
    assert (stored.amc_status, stored.amc_end_date) == ("NOT_UNDER_AMC", None)

    # AMC cannot start before completion.
    with pytest.raises(projects.HTTPException) as err:
        projects.set_project_amc(
            lead.id, projects.ProjectAmcIn(amc_status="UNDER_AMC"), db, env["admin"],
        )
    assert err.value.status_code == 400

    out = projects.set_project_status(
        lead.id, projects.ProjectStatusIn(project_status="COMPLETED"), db, env["admin"],
    )
    assert out["amc_status"] == "UNDER_AMC"
    assert out["amc_end_date"] == str(projects._plus_one_year(projects._today()))


def test_amc_term_counts_one_year_from_date_received(env):
    db = env["db"]
    today = projects._today()

    # Recent Date Received: completing starts Under AMC ending 1 year after
    # the Date Received, not 1 year after today.
    recent = env["conv_emp2"]
    recent.enquiry_date = today - timedelta(days=180)
    db.commit()
    out = projects.set_project_status(
        recent.id, projects.ProjectStatusIn(project_status="COMPLETED"), db, env["admin"],
    )
    assert out["amc_end_date"] == str(projects._plus_one_year(today - timedelta(days=180)))
    assert out["amc_status"] == "UNDER_AMC"

    # The manual editor's blank expiry defaults to the same received-based date.
    projects.set_project_amc(
        recent.id, projects.ProjectAmcIn(amc_status="NOT_UNDER_AMC"), db, env["admin"],
    )
    out = projects.set_project_amc(
        recent.id, projects.ProjectAmcIn(amc_status="UNDER_AMC"), db, env["admin"],
    )
    assert out["amc_end_date"] == str(projects._plus_one_year(today - timedelta(days=180)))

    # Old Date Received: the computed term is already past, so the project
    # reads Not under AMC (while staying Completed) everywhere.
    old = env["conv_unassigned"]
    old.enquiry_date = today - timedelta(days=800)
    db.commit()
    out = projects.set_project_status(
        old.id, projects.ProjectStatusIn(project_status="COMPLETED"), db, env["admin"],
    )
    assert out["amc_end_date"] == str(projects._plus_one_year(today - timedelta(days=800)))
    assert out["amc_status"] == "NOT_UNDER_AMC"
    stored = db.get(Lead, old.id)
    assert stored.amc_status == "UNDER_AMC"
    assert stored.amc_end_date == projects._plus_one_year(today - timedelta(days=800))

    # A manual future expiry still overrides the automatic term...
    custom_end = today + timedelta(days=30)
    out = projects.set_project_amc(
        old.id,
        projects.ProjectAmcIn(amc_status="UNDER_AMC", amc_end_date=custom_end),
        db, env["admin"],
    )
    assert out == {"id": str(old.id), "amc_status": "UNDER_AMC", "amc_end_date": str(custom_end)}

    # ...but a blank manual expiry cannot resurrect the past automatic date.
    with pytest.raises(projects.HTTPException) as err:
        projects.set_project_amc(
            old.id, projects.ProjectAmcIn(amc_status="UNDER_AMC"), db, env["admin"],
        )
    assert err.value.status_code == 400
    assert "already past" in err.value.detail
    assert db.get(Lead, old.id).amc_end_date == custom_end

    # Created directly as Completed with an old Date Received: same rule.
    created = projects.create_project(_project_body(
        project_status="COMPLETED",
        enquiry_date=today - timedelta(days=800),
        contact_number="9123456799",
    ), db, env["admin"])
    assert created["amc_end_date"] == str(projects._plus_one_year(today - timedelta(days=800)))
    assert created["amc_status"] == "NOT_UNDER_AMC"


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
    cfg2 = "2x2 Basement -1,+1"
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


def _export_sample_items():
    return [
        {
            "enquiry_number": "ENQ-1", "enquiry_date": "2026-12-28",
            "customer_name": "Ravi", "company_name": "Acme",
            "contact_number": "9876543210", "email": "a@b.com",
            "city": "Chennai", "location": "", "product_name": "Two Post Stack Parking",
            "address": "12 Anna Salai", "area": "Sivakasi", "district": "Virudhunagar", "state": "Tamil Nadu",
            "quantity_num": 4, "quantity_raw": "4", "quotation_value": "2500000",
            "project_status": "ONGOING", "contact_person": "Ravi",
            "configurations": ["3x3 Ground -5"], "files_count": 2,
        },
        {
            "enquiry_number": "", "enquiry_date": None,
            "customer_name": "Meena", "company_name": "",
            "contact_number": "9123456780", "email": "",
            "city": "", "location": "Trichy", "product_name": "",
            "quantity_num": None, "quantity_raw": "", "quotation_value": None,
            "project_status": "COMPLETED", "contact_person": "",
            "amc_status": "UNDER_AMC", "amc_end_date": "2027-12-29",
            "configurations": [], "files_count": 0,
        },
    ]


def _collect_stream(res) -> bytes:
    async def collect():
        parts = []
        async for chunk in res.body_iterator:
            parts.append(chunk if isinstance(chunk, bytes) else str(chunk).encode())
        return b"".join(parts)

    return asyncio.run(collect())


def test_project_export_excel_has_logo_and_table():
    buf = build_project_excel(_export_sample_items(), ["Status: OnGoing"])
    ws = openpyxl.load_workbook(BytesIO(buf.getvalue())).active
    assert len(ws._images) == 1  # E-Star logo embedded at the top
    assert ws["A2"].value == "Project List"
    assert [c.value for c in ws[5]] == HEADERS
    assert ws.cell(6, 1).value == "ENQ-1"
    assert ws.cell(6, 2).value == "28-12-2026"
    assert ws.cell(6, 9).value == 4
    assert ws.cell(6, 10).value == 2500000
    assert ws.cell(6, 11).value == "OnGoing"
    assert ws.cell(6, 12).value == "Not under AMC"
    assert ws.cell(7, 11).value == "Completed"
    assert ws.cell(7, 12).value == "Under AMC (until 29-12-2027)"
    # Location matches the card: Area, District. Legacy-only rows fall back.
    assert ws.cell(6, 7).value == "Sivakasi, Virudhunagar"
    assert ws.cell(7, 7).value == "Trichy"
    assert ws.cell(7, 1).value in (None, "")
    assert ws.cell(7, 10).value is None
    assert ws.freeze_panes == "A6"


def test_project_export_pdf_has_logo_header():
    pdf = build_project_pdf(_export_sample_items(), [])
    assert pdf[:5] == b"%PDF-"
    assert len(pdf) > 1000


def test_project_export_endpoint_filters_and_roles(env):
    db = env["db"]

    with pytest.raises(projects.HTTPException) as err:
        projects.export_projects(format="csv", db=db, u=env["admin"])
    assert err.value.status_code == 400

    # Employee can export; all active converted seed projects are included.
    res = projects.export_projects(format="excel", db=db, u=env["emp1"])
    assert res.media_type.startswith("application/vnd.openxmlformats")
    assert "Project_List_" in res.headers["content-disposition"]
    ws = openpyxl.load_workbook(BytesIO(_collect_stream(res))).active
    assert [c.value for c in ws[5]] == HEADERS
    assert ws.max_row == 8  # header block (5) + 3 seeded projects

    # Status filter narrows the export (seed has one COMPLETED project).
    res = projects.export_projects(
        format="excel", project_status="COMPLETED", db=db, u=env["admin"],
    )
    ws = openpyxl.load_workbook(BytesIO(_collect_stream(res))).active
    assert ws.max_row == 6
    assert ws.cell(6, 11).value == "Completed"

    # PDF endpoint returns a real PDF.
    res = projects.export_projects(format="pdf", db=db, u=env["admin"])
    assert res.media_type == "application/pdf"
    assert _collect_stream(res)[:5] == b"%PDF-"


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


def test_project_location_save_search_and_validation(env):
    db = env["db"]
    lead = env["conv_emp2"]

    out = projects.set_project_location(
        lead.id,
        projects.ProjectLocationIn(
            address=" 12 Anna Salai ", state="Tamil Nadu",
            district="Virudhunagar", area=" Sivakasi ",
        ),
        db, env["admin"],
    )
    # Legacy city/location are kept in sync (city=district, location=address).
    assert out == {
        "id": str(lead.id), "address": "12 Anna Salai",
        "state": "Tamil Nadu", "district": "Virudhunagar", "area": "Sivakasi",
        "city": "Virudhunagar", "location": "12 Anna Salai",
    }

    # Search matches the new area/district/state fields.
    for term in ("Virudhunagar", "Tamil Nadu", "Anna Salai", "Sivakasi"):
        listed = projects.list_projects(db=db, u=env["admin"], search=term)
        assert str(lead.id) in _ids(listed), term
    item = [i for i in listed["items"] if i["id"] == str(lead.id)][0]
    assert item["address"] == "12 Anna Salai"
    assert item["state"] == "Tamil Nadu"
    assert item["district"] == "Virudhunagar"
    assert item["area"] == "Sivakasi"

    # Employees are view-only on the Project List.
    with pytest.raises(projects.HTTPException) as err:
        projects.set_project_location(
            lead.id,
            projects.ProjectLocationIn(state="Kerala", district="Kochi"),
            db, env["emp1"],
        )
    assert err.value.status_code == 403

    # A district without a state is rejected and changes nothing.
    with pytest.raises(projects.HTTPException) as err:
        projects.set_project_location(
            lead.id,
            projects.ProjectLocationIn(address="x", district="Nowhere"),
            db, env["admin"],
        )
    assert err.value.status_code == 400
    assert "District" in err.value.detail
    stored = db.get(Lead, lead.id)
    assert (stored.address, stored.state, stored.district, stored.area) == (
        "12 Anna Salai", "Tamil Nadu", "Virudhunagar", "Sivakasi",
    )
    assert (stored.city, stored.location) == ("Virudhunagar", "12 Anna Salai")

    # An area without a district is rejected and changes nothing.
    with pytest.raises(projects.HTTPException) as err:
        projects.set_project_location(
            lead.id,
            projects.ProjectLocationIn(state="Tamil Nadu", district="", area="Adyar"),
            db, env["admin"],
        )
    assert err.value.status_code == 400
    assert "Area" in err.value.detail
    stored = db.get(Lead, lead.id)
    assert (stored.address, stored.state, stored.district, stored.area) == (
        "12 Anna Salai", "Tamil Nadu", "Virudhunagar", "Sivakasi",
    )

    # Non-converted leads are not projects.
    with pytest.raises(projects.HTTPException) as err:
        projects.set_project_location(
            env["follow_emp1"].id,
            projects.ProjectLocationIn(state="Tamil Nadu"),
            db, env["admin"],
        )
    assert err.value.status_code == 404

    # Blank clears all four (and the synced legacy fields, so the clear
    # sticks instead of being backfilled from city/location on listing).
    projects.set_project_location(
        lead.id, projects.ProjectLocationIn(), db, env["admin"],
    )
    stored = db.get(Lead, lead.id)
    assert (stored.address, stored.state, stored.district, stored.area) == ("", "", "", "")
    assert (stored.city, stored.location) == ("", "")
    listed = projects.list_projects(db=db, u=env["admin"])
    item = [i for i in listed["items"] if i["id"] == str(lead.id)][0]
    assert (item["address"], item["state"], item["district"], item["area"]) == ("", "", "", "")
    assert (item["city"], item["location"]) == ("", "")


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

    # No enquiry number typed by the admin -> none stored or shown.
    assert out["enquiry_number"] == ""
    assert out["customer_name"] == "Ravi Kumar"
    assert out["company_name"] == "Acme Industries"
    assert out["contact_number"] == "9876543210"
    assert out["city"] == "Chennai"
    assert out["product_name"] == "Two Post Stack Parking"
    assert out["quantity_num"] == 4
    assert out["quotation_value"] == "2500000"
    assert out["project_status"] == "COMPLETED"
    # Created directly as Completed -> Under AMC for 1 year from Date Received
    # (the body fixture's enquiry_date is 2 days ago).
    assert out["amc_status"] == "UNDER_AMC"
    assert out["amc_end_date"] == str(projects._plus_one_year(date.today() - timedelta(days=2)))
    assert out["contact_person"] == "Ravi Kumar\n9876543210"

    lead = db.get(Lead, UUID(out["id"]))
    assert lead.enquiry_number is None
    assert db.query(EnquirySequence).first() is None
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


def test_create_project_with_address_state_district_area(env):
    db = env["db"]
    out = projects.create_project(_project_body(
        city="", address=" 12 Anna Salai ",
        state="Tamil Nadu", district="Chennai", area=" Adyar ",
    ), db, env["admin"])
    assert out["address"] == "12 Anna Salai"
    assert out["state"] == "Tamil Nadu"
    assert out["district"] == "Chennai"
    assert out["area"] == "Adyar"

    lead = db.get(Lead, UUID(out["id"]))
    assert (lead.address, lead.state, lead.district, lead.area) == (
        "12 Anna Salai", "Tamil Nadu", "Chennai", "Adyar",
    )

    # A district without a state is rejected and creates nothing.
    count = db.query(Lead).count()
    with pytest.raises(projects.HTTPException) as err:
        projects.create_project(_project_body(
            contact_number="9123456799", district="Chennai",
        ), db, env["admin"])
    assert err.value.status_code == 400
    assert "District" in err.value.detail
    assert db.query(Lead).count() == count

    # An area without a district is rejected and creates nothing.
    with pytest.raises(projects.HTTPException) as err:
        projects.create_project(_project_body(
            contact_number="9123456799", state="Tamil Nadu", area="Adyar",
        ), db, env["admin"])
    assert err.value.status_code == 400
    assert "Area" in err.value.detail
    assert db.query(Lead).count() == count


def test_uploaded_project_area_filled_from_address(env):
    db = env["db"]
    lead = env["conv_unassigned"]
    lead.is_added_project = True
    lead.address = "Maraimalaiadigal Salai, Nellithope, Opp New bustand Pondichery"
    lead.state = "Puducherry"
    lead.district = "Puducherry"
    lead.area = ""
    db.commit()

    listed = projects.list_projects(db=db, u=env["admin"], search="Nellithope")
    assert str(lead.id) in _ids(listed)
    item = [i for i in listed["items"] if i["id"] == str(lead.id)][0]
    assert item["state"] == "Puducherry"
    assert item["district"] == "Puducherry"
    assert item["area"] == "Nellithope"


def test_city_district_name_is_not_stored_as_area(env):
    db = env["db"]
    lead = env["conv_unassigned"]
    lead.city = "Chennai"
    lead.location = ""
    lead.address = "AMC Rd, Near Bus Stand, Mendonsa Colony, Dindigul, Tamil Nadu 624003"
    lead.state = ""
    lead.district = ""
    lead.area = "Chennai"
    db.commit()

    listed = projects.list_projects(db=db, u=env["admin"], search="Chennai")
    item = [i for i in listed["items"] if i["id"] == str(lead.id)][0]
    assert item["state"] == "Tamil Nadu"
    assert item["district"] == "Chennai"
    assert item["area"] == ""


def test_create_project_custom_enquiry_number(env):
    db = env["db"]
    out = projects.create_project(_project_body(enquiry_number=" ENQ-000900 "), db, env["admin"])
    assert out["enquiry_number"] == "ENQ-000900"
    assert db.query(EnquirySequence).first().last_number == 900

    # Next project without a typed number gets none, and the sequence does
    # not advance past the custom number.
    out2 = projects.create_project(_project_body(contact_number="9123456780"), db, env["admin"])
    assert out2["enquiry_number"] == ""
    assert db.get(Lead, UUID(out2["id"])).enquiry_number is None
    assert db.query(EnquirySequence).first().last_number == 900

    # Multiple blank enquiry numbers are allowed (multiple NULLs).
    out3 = projects.create_project(_project_body(contact_number="9123456782"), db, env["admin"])
    assert out3["enquiry_number"] == ""

    # Duplicate custom number (case-insensitive) is rejected.
    with pytest.raises(projects.HTTPException) as err:
        projects.create_project(_project_body(
            contact_number="9123456781", enquiry_number="enq-000900",
        ), db, env["admin"])
    assert err.value.status_code == 400
    assert "already exists" in err.value.detail
    assert db.query(Lead).count() == 8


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


def test_completion_certificate_upload_replace_delete_and_visibility(env):
    db = env["db"]
    created = projects.create_project(_project_body(contact_number="9123456790"), db, env["admin"])
    lid = UUID(created["id"])

    cert = asyncio.run(projects.upload_completion_certificate(
        lid, FakeUpload("completion.pdf", b"%PDF-1.4 certificate", "application/pdf"), db, env["admin"],
    ))
    assert cert["document_type"] == projects.PROJECT_CERTIFICATE_DOC_TYPE
    cert_path = Path(db.get(LeadDocument, UUID(cert["id"])).stored_path)
    assert cert_path.is_file()

    # Exposed on the card as `certificate`, but kept out of View-files list.
    item = next(i for i in projects.list_projects(db=db, u=env["admin"])["items"] if i["id"] == created["id"])
    assert item["certificate"]["id"] == cert["id"]
    assert item["files"] == [] and item["files_count"] == 0

    # Employees can view/download the certificate (read-only).
    emp_item = next(i for i in projects.list_projects(db=db, u=env["emp1"])["items"] if i["id"] == created["id"])
    assert emp_item["certificate"]["id"] == cert["id"]
    resp = projects.get_project_file_content(lid, UUID(cert["id"]), "", db, env["emp1"])
    assert "pdf" in (resp.media_type or "")

    # Re-upload replaces the previous row and deletes the old file.
    cert2 = asyncio.run(projects.upload_completion_certificate(
        lid, FakeUpload("completion-v2.pdf", b"%PDF-1.4 new", "application/pdf"), db, env["admin"],
    ))
    cert2_path = Path(db.get(LeadDocument, UUID(cert2["id"])).stored_path)
    assert not cert_path.exists()
    assert db.query(LeadDocument).filter_by(
        lead_id=lid, document_type=projects.PROJECT_CERTIFICATE_DOC_TYPE).count() == 1
    item = next(i for i in projects.list_projects(db=db, u=env["admin"])["items"] if i["id"] == created["id"])
    assert item["certificate"]["id"] == cert2["id"]

    out = projects.delete_completion_certificate(lid, db, env["admin"])
    assert out == {"deleted": True}
    assert not cert2_path.exists()
    assert db.query(LeadDocument).filter_by(
        lead_id=lid, document_type=projects.PROJECT_CERTIFICATE_DOC_TYPE).count() == 0
    item = next(i for i in projects.list_projects(db=db, u=env["admin"])["items"] if i["id"] == created["id"])
    assert item["certificate"] is None
    with pytest.raises(projects.HTTPException) as err:
        projects.delete_completion_certificate(lid, db, env["admin"])
    assert err.value.status_code == 404


def test_completion_certificate_admin_only_types_and_size(env):
    db = env["db"]
    lead = env["conv_emp2"]

    # Employees cannot upload.
    with pytest.raises(projects.HTTPException) as err:
        asyncio.run(projects.upload_completion_certificate(
            lead.id, FakeUpload("c.pdf", b"%PDF", "application/pdf"), db, env["emp2"],
        ))
    assert err.value.status_code == 403

    # Only PDF / image types are accepted.
    for name, ctype in [
        ("evil.exe", "application/octet-stream"),
        ("notes.mp3", "audio/mpeg"),
        ("doc.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    ]:
        with pytest.raises(projects.HTTPException) as err:
            asyncio.run(projects.upload_completion_certificate(
                lead.id, FakeUpload(name, b"x", ctype), db, env["admin"],
            ))
        assert err.value.status_code == 400

    # Hard 2 MB cap is enforced while streaming -> 413.
    big = b"x" * (projects.CERTIFICATE_MAX_BYTES + 1)
    with pytest.raises(projects.HTTPException) as err:
        asyncio.run(projects.upload_completion_certificate(
            lead.id, FakeUpload("big.pdf", big, "application/pdf"), db, env["admin"],
        ))
    assert err.value.status_code == 413
    assert db.query(LeadDocument).filter_by(
        lead_id=lead.id, document_type=projects.PROJECT_CERTIFICATE_DOC_TYPE).count() == 0

    # A valid image upload succeeds; employees still cannot delete it.
    cert = asyncio.run(projects.upload_completion_certificate(
        lead.id, FakeUpload("ok.png", b"\x89PNG", "image/png"), db, env["admin"],
    ))
    assert cert["kind"] == "image"
    with pytest.raises(projects.HTTPException) as err:
        projects.delete_completion_certificate(lead.id, db, env["emp2"])
    assert err.value.status_code == 403
    assert db.query(LeadDocument).filter_by(
        lead_id=lead.id, document_type=projects.PROJECT_CERTIFICATE_DOC_TYPE).count() == 1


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


def test_backfill_completed_projects_get_amc_term(env):
    import importlib.util
    from datetime import datetime

    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    db = env["db"]
    today = projects._today()
    recent_day = today - timedelta(days=180)
    old_day = today - timedelta(days=800)

    # Already Completed with the p11 default (Not under AMC, no end date):
    # the backfill must start its 1-year term from updated_at.
    recent = env["conv_emp1_completed"]
    recent.updated_at = datetime(recent_day.year, recent_day.month, recent_day.day, 10, 0)
    old = env["conv_emp2"]
    old.project_status = "COMPLETED"
    old.amc_status = "NOT_UNDER_AMC"
    old.amc_end_date = None
    old.updated_at = datetime(old_day.year, old_day.month, old_day.day, 10, 0)
    ongoing = env["conv_unassigned"]  # OnGoing: untouched by the backfill.
    db.commit()

    path = Path(__file__).resolve().parents[1] / "alembic/versions/p12a2b3c4d5e6_project_amc_backfill.py"
    spec = importlib.util.spec_from_file_location("project_amc_backfill", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    ctx = MigrationContext.configure(db.connection())
    with Operations.context(ctx):
        module.upgrade()
    db.expire_all()

    recent = db.get(Lead, recent.id)
    assert recent.amc_status == "UNDER_AMC"
    assert recent.amc_end_date == projects._plus_one_year(recent_day)
    old = db.get(Lead, old.id)
    assert old.amc_status == "UNDER_AMC"
    assert old.amc_end_date == projects._plus_one_year(old_day)
    ongoing = db.get(Lead, ongoing.id)
    assert (ongoing.amc_status, ongoing.amc_end_date) == ("NOT_UNDER_AMC", None)

    # The older project's term is already past, so it reads as Not under
    # AMC everywhere while staying Completed.
    listed = projects.list_projects(db=db, u=env["admin"])
    by_id = {row["id"]: row for row in listed["items"]}
    assert by_id[str(recent.id)]["amc_status"] == "UNDER_AMC"
    assert by_id[str(old.id)]["project_status"] == "COMPLETED"
    assert by_id[str(old.id)]["amc_status"] == "NOT_UNDER_AMC"
    assert listed["summary"]["under_amc"] == 1
    assert listed["summary"]["not_under_amc"] == 1

    # Re-running the backfill is a no-op for rows already stamped.
    ctx = MigrationContext.configure(db.connection())
    with Operations.context(ctx):
        module.upgrade()
    db.expire_all()
    assert db.get(Lead, recent.id).amc_end_date == projects._plus_one_year(recent_day)


def test_backfill_amc_term_from_date_received(env):
    import importlib.util
    from datetime import datetime

    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    db = env["db"]
    today = projects._today()
    recent_received = today - timedelta(days=180)
    old_received = today - timedelta(days=800)
    no_received_updated = today - timedelta(days=180)

    # Completed with a recent Date Received and a manually picked far-future
    # expiry: the backfill restamps it to Date Received + 1 year.
    recent = env["conv_emp1_completed"]
    recent.enquiry_date = recent_received
    recent.amc_status = "UNDER_AMC"
    recent.amc_end_date = today + timedelta(days=3650)
    # Completed with an old Date Received: restamped, but already past.
    old = env["conv_emp2"]
    old.project_status = "COMPLETED"
    old.enquiry_date = old_received
    old.amc_status = "NOT_UNDER_AMC"
    old.amc_end_date = None
    # Completed with no Date Received: falls back to updated_at.
    no_received = env["conv_unassigned"]
    no_received.project_status = "COMPLETED"
    no_received.enquiry_date = None
    no_received.updated_at = datetime(
        no_received_updated.year, no_received_updated.month, no_received_updated.day, 10, 0,
    )
    no_received.amc_status = "NOT_UNDER_AMC"
    no_received.amc_end_date = None
    # OnGoing: untouched.
    ongoing = db.query(Lead).filter(Lead.project_status == "ONGOING").first()
    ongoing.amc_status = "NOT_UNDER_AMC"
    ongoing.amc_end_date = None
    db.commit()

    path = Path(__file__).resolve().parents[1] / "alembic/versions/p14a2b3c4d5e6_project_amc_from_received.py"
    spec = importlib.util.spec_from_file_location("project_amc_from_received", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    ctx = MigrationContext.configure(db.connection())
    with Operations.context(ctx):
        module.upgrade()
    db.expire_all()

    recent = db.get(Lead, recent.id)
    assert recent.amc_status == "UNDER_AMC"
    assert recent.amc_end_date == projects._plus_one_year(recent_received)
    old = db.get(Lead, old.id)
    assert (old.amc_status, old.amc_end_date) == (
        "UNDER_AMC", projects._plus_one_year(old_received),
    )
    no_received = db.get(Lead, no_received.id)
    assert no_received.amc_end_date == projects._plus_one_year(no_received_updated)
    assert (db.get(Lead, ongoing.id).amc_status, db.get(Lead, ongoing.id).amc_end_date) == (
        "NOT_UNDER_AMC", None,
    )

    # The old project's term is past, so it reads Not under AMC.
    listed = projects.list_projects(db=db, u=env["admin"])
    by_id = {row["id"]: row for row in listed["items"]}
    assert by_id[str(recent.id)]["amc_status"] == "UNDER_AMC"
    assert by_id[str(old.id)]["amc_status"] == "NOT_UNDER_AMC"
    assert by_id[str(no_received.id)]["amc_status"] == "UNDER_AMC"

    # Re-running the backfill recomputes the same dates (idempotent).
    ctx = MigrationContext.configure(db.connection())
    with Operations.context(ctx):
        module.upgrade()
    db.expire_all()
    assert db.get(Lead, recent.id).amc_end_date == projects._plus_one_year(recent_received)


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


def _seed_filter_data(env):
    """Give the three seeded projects distinct state/district/product/cars/config."""
    db = env["db"]
    prod = db.query(Product).first()
    emp2 = env["conv_emp2"]
    emp2.state, emp2.district, emp2.area = "Tamil Nadu", "Virudhunagar", "Sivakasi"
    emp2.quantity_num = 4
    emp2.product_id = prod.id
    emp2.configurations = '["3x3 Ground -5"]'
    done = env["conv_emp1_completed"]
    done.state, done.district, done.area = "Tamil Nadu", "Chennai", "Adyar"
    done.quantity_num = 10
    done.configurations = '["2x2 Basement +2"]'
    unassigned = env["conv_unassigned"]
    unassigned.state, unassigned.district = "Kerala", "Kochi"
    unassigned.quantity_num = 2
    db.commit()
    return prod


def test_get_project_filters_options(env):
    db = env["db"]
    prod = _seed_filter_data(env)

    opts = projects.get_project_filters(db=db, u=env["admin"])
    assert opts["states"] == ["Kerala", "Tamil Nadu"]
    assert opts["districts"] == ["Chennai", "Kochi", "Virudhunagar"]
    assert opts["areas"] == ["Adyar", "Sivakasi"]
    assert opts["products"] == [{"id": str(prod.id), "name": prod.name}]
    assert opts["configurations"] == ["2x2 Basement +2", "3x3 Ground -5"]

    # Districts can be scoped to the selected state; areas to state/district.
    scoped = projects.get_project_filters(db=db, u=env["emp1"], state="Tamil Nadu")
    assert scoped["districts"] == ["Chennai", "Virudhunagar"]
    assert scoped["areas"] == ["Adyar", "Sivakasi"]
    assert scoped["states"] == ["Kerala", "Tamil Nadu"]
    scoped_area = projects.get_project_filters(
        db=db, u=env["admin"], state="Tamil Nadu", district="Chennai",
    )
    assert scoped_area["areas"] == ["Adyar"]


def test_list_advanced_filters(env):
    db = env["db"]
    prod = _seed_filter_data(env)
    emp2, done, unassigned = (
        str(env["conv_emp2"].id), str(env["conv_emp1_completed"].id),
        str(env["conv_unassigned"].id),
    )

    def ids(**kw):
        return _ids(projects.list_projects(db=db, u=env["admin"], **kw))

    assert ids(state="Kerala") == {unassigned}
    assert ids(district="Virudhunagar") == {emp2}
    assert ids(state="Tamil Nadu", district="Chennai") == {done}
    assert ids(area="Adyar") == {done}
    assert ids(state="Tamil Nadu", area="Sivakasi") == {emp2}
    assert ids(product=str(prod.id)) == {emp2}
    assert ids(configuration="3x3 Ground") == {emp2}
    assert ids(cars_min="5") == {done}
    assert ids(cars_max="4") == {emp2, unassigned}
    assert ids(cars_min="2", cars_max="4") == {emp2, unassigned}
    assert ids(cars_min="11") == set()

    # Summary still respects search only, so the tiles stay meaningful.
    filtered = projects.list_projects(db=db, u=env["admin"], state="Kerala")
    assert filtered["summary"]["total"] == 3

    # Non-numeric car bounds are rejected.
    with pytest.raises(projects.HTTPException) as err:
        projects.list_projects(db=db, u=env["admin"], cars_min="abc")
    assert err.value.status_code == 400


def test_export_respects_advanced_filters(env):
    db = env["db"]
    _seed_filter_data(env)

    res = projects.export_projects(format="excel", state="Kerala", db=db, u=env["admin"])
    ws = openpyxl.load_workbook(BytesIO(_collect_stream(res))).active
    assert ws.max_row == 6  # header block (5) + the one Kerala project
    meta = str(ws["A3"].value or "")
    assert "State: Kerala" in meta


