"""A report after a signed one is an Addendum, Corrected or Revised, and the
last two say why. The page asked for both and sent only the reason, which the
server had no field for: every such report was printed as an ADDENDUM, with no
reason, whatever the pathologist chose."""

import uuid

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.models.surgical_diagnosis import SurgicalDiagnosis
from main import app
from tests.conftest import _login, _make_user
from tests.factories import (
    build_bulk_save_payload,
    clear_system_settings,
    make_signable_case,
    make_system_setting,
)

PWD = "TestPass1!"
REASON = "Slides were re-read, <5% tumour cells"


@pytest.fixture(autouse=True)
def _isolate_system_settings(db):
    make_system_setting(db)
    yield
    db.rollback()
    clear_system_settings(db)


@pytest.fixture
def report(db):
    return Report(db)


class Report:
    """One case, its pathologist, and what the page posts."""

    def __init__(self, db):
        self.db = db
        self.doctor = _make_user(db, f"ut_{uuid.uuid4().hex[:10]}", PWD, ["pathologist"])[0]
        self.client = _login(TestClient(app), self.doctor.username, PWD)
        self.case, self.specimen = make_signable_case(db, registrar_id=self.doctor.id)

    def _body(self, **fields):
        body = build_bulk_save_payload(self.case.id, self.specimen.id, self.doctor.id)
        return {**body.model_dump(mode="json", exclude_unset=True), **fields}

    def save(self, **fields):
        return self.client.post("/surgical-diagnoses/bulk-save-draft", json=self._body(**fields))

    def sign(self, **fields):
        return self.client.post(f"/surgical-reports/{self.case.id}/finalize-snapshot", json=self._body(**fields))

    def rows(self, order=2):
        """(level, type, reason) as the page loads them."""
        loaded = self.client.get(f"/surgical-diagnoses/case/{self.case.id}").json()
        return {
            (r["diagnosis_level"], r["entry_type"], r["revision_reason"])
            for r in loaded
            if r["diagnosis_order"] == order
        }


def _ok(response):
    assert response.status_code == 200, response.text
    return response.json()


def test_revised_with_its_reason_is_printed(report):
    _ok(report.sign())

    issued = _ok(report.sign(global_entry_type="Revised", global_revision_reason=f"  {REASON} "))

    assert issued["status"] == "published"
    assert report.rows() == {("SPECIMEN", "Revised", REASON)}
    pdf = report.client.get(f"/surgical-reports/{issued['id']}/pdf")
    with pymupdf.open(stream=pdf.content) as doc:
        text = " ".join(" ".join(page.get_text() for page in doc).split())
    assert "REVISED REPORT" in text
    assert f"(Revised Reason: {REASON})" in text
    assert "ADDENDUM" not in text


@pytest.mark.parametrize("mode", ["individual", "integrated", "clean"])
def test_a_draft_keeps_them_in_every_mode(report, mode):
    _ok(report.sign())

    _ok(report.save(
        diagnosis_mode=mode, case_diagnosis_text="<p>x</p>",
        global_entry_type="Corrected", global_revision_reason=REASON,
    ))

    levels = {"SPECIMEN"} if mode == "individual" else {"SPECIMEN", "CASE"}
    assert report.rows() == {(level, "Corrected", REASON) for level in levels}


@pytest.mark.parametrize("entry_type", ["Revised", "Corrected"])
@pytest.mark.parametrize("reason", [None, "", "   "])
def test_signing_without_the_reason_is_refused(report, entry_type, reason):
    first = _ok(report.sign())
    saved = _ok(report.save(global_entry_type=entry_type, global_revision_reason=reason))
    assert report.rows() == {("SPECIMEN", entry_type, None)}

    refused = report.sign(
        global_entry_type=entry_type, global_revision_reason=reason,
        base_diagnosis_id=saved["latest_diagnosis_id"],
    )

    assert refused.status_code == 422
    assert "reason" in refused.json()["detail"]
    # Nothing was saved either, so the page may sign once it has the reason.
    signed = _ok(report.sign(
        global_entry_type=entry_type, global_revision_reason=REASON,
        base_diagnosis_id=saved["latest_diagnosis_id"],
    ))
    assert signed["status"] == "published" and signed["id"] != first["id"]


def test_an_addendum_needs_no_reason(report):
    _ok(report.sign())

    assert _ok(report.sign(global_entry_type="Addendum"))["status"] == "published"
    assert report.rows() == {("SPECIMEN", "Addendum", None)}


def test_each_report_has_its_own(report):
    _ok(report.sign())
    _ok(report.sign(global_entry_type="Revised", global_revision_reason=REASON))
    _ok(report.sign(global_entry_type="Addendum"))

    assert report.rows(2) == {("SPECIMEN", "Revised", REASON)}
    assert report.rows(3) == {("SPECIMEN", "Addendum", None)}


def test_the_first_report_has_neither(report):
    # The page sends its default with every save.
    _ok(report.sign(global_entry_type="Revised", global_revision_reason=None))

    assert report.rows(1) == {("SPECIMEN", "Original", None)}


def test_a_page_that_does_not_send_the_type_leaves_it(report):
    _ok(report.sign())
    _ok(report.save(global_revision_reason=None))
    assert report.rows() == {("SPECIMEN", "Addendum", None)}
    _ok(report.save(global_entry_type="Revised", global_revision_reason=REASON))

    _ok(report.save(global_revision_reason=None))

    assert report.rows() == {("SPECIMEN", "Revised", REASON)}


def test_a_later_report_cannot_be_called_the_original(report):
    _ok(report.sign())

    assert report.save(global_entry_type="Original").status_code == 422
    assert report.db.query(SurgicalDiagnosis).filter_by(case_id=report.case.id).count() == 1
