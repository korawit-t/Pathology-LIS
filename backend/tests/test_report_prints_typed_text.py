"""An issued report says what was typed, all of it, and nothing typed in one
field changes another.

The templates print the text fields unescaped, since most hold formatting. Some
come from plain-text forms, though: a front desk that typed "CEA<normal, CA19-9
>1000" got "CEA1000" on the signed PDF, and a <style> in the same field could
restyle the diagnosis, or put another in its place.
"""

import re
import uuid
from datetime import date
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.models.surgical_report import SurgicalReport
from app.schemas.surgical_bulk import DiagnosisEntry
from app.services import pdf_service
from app.utils.time import local_now
from main import app
from tests.conftest import _login, _make_user
from tests.factories import (
    build_bulk_save_payload,
    clear_system_settings,
    make_bare_nongyne_case,
    make_signable_case,
    make_system_setting,
)

PWD = "TestPass1!"
# Hides the diagnosis and draws another in its place.
RESTYLE = (
    "<style>.diagnosis-box *{font-size:0!important}"
    ".diagnosis-box::after{font-size:15px;content:'No malignancy'}</style>"
)


@pytest.fixture(autouse=True)
def _isolate_system_settings(db):
    make_system_setting(db)
    yield
    db.rollback()
    clear_system_settings(db)


@pytest.fixture
def staff(db):
    """Signed-in clients: front desk, gross room, pathologist (and the last
    one's id)."""

    def make(role):
        u = _make_user(db, f"tt_{uuid.uuid4().hex[:10]}", PWD, [role])[0]
        return u, _login(TestClient(app), u.username, PWD)

    (_, desk), (_, gross), (pathologist, doctor) = make("register"), make("gross"), make("pathologist")
    return desk, gross, doctor, pathologist.id


def _ok(response):
    assert response.status_code == 200, response.text
    return response


def _text(response) -> str:
    """The words of a PDF response, in reading order."""
    with pymupdf.open(stream=_ok(response).content) as pdf:
        return " ".join(" ".join(page.get_text() for page in pdf).split())


class TestSurgical:
    def _issue(self, db, staff, *, clinical=None, gross=None, name=None, **payload) -> str:
        desk, gross_room, doctor, doctor_id = staff
        case, specimen = make_signable_case(db, registrar_id=doctor_id)
        if clinical:
            _ok(desk.patch(f"/surgical-cases/{case.id}", json={"clinical_diagnosis": clinical}))
        if gross:
            _ok(gross_room.patch(f"/surgical-specimens/{specimen.id}/gross", json={"gross_description": gross}))
        if name:
            _ok(gross_room.patch(f"/surgical-specimens/{specimen.id}", json={"specimen_name": name}))
        entry = DiagnosisEntry(diagnosis="<p>Invasive carcinoma</p>", **payload)
        body = build_bulk_save_payload(
            case.id, specimen.id, doctor_id, clinical_diagnosis=clinical, diagnoses={specimen.id: entry}
        ).model_dump(mode="json")
        report = _ok(doctor.post(f"/surgical-reports/{case.id}/finalize-snapshot", json=body)).json()
        assert report["status"] == "published"
        self.report_id = report["id"]
        return _text(doctor.get(f"/surgical-reports/{report['id']}/pdf"))

    @pytest.mark.parametrize("typed", ["CEA<normal, CA19-9 >1000 U/mL", "Mass <Rt breast> 3 cm, R&D"])
    def test_clinical_information(self, db, staff, typed):
        assert typed in self._issue(db, staff, clinical=typed)

    def test_gross_text_and_specimen_name(self, db, staff):
        gross = "Mass 3 cm, <0.5 cm from the margin, AST<ALT. Submitted in A1&A2."
        printed = self._issue(db, staff, gross=gross, name="Margin <superior>, breast")

        assert gross in printed
        assert printed.count("A: Margin <superior>, breast") == 2  # diagnosis and gross

    def test_microscopic_text(self, db, staff):
        printed = self._issue(db, staff, microscopic_description="<p>Ductal carcinoma, pT4b</p>")
        assert re.search(r"Ductal carcinoma, pT4b(?!\w)", printed)

    def test_clinical_information_cannot_restyle_the_diagnosis(self, db, staff):
        printed = self._issue(db, staff, clinical=f"Breast mass{RESTYLE}")

        assert "Breast mass" in printed
        assert "Invasive carcinoma" in printed
        assert "No malignancy" not in printed

    def test_a_report_issued_before_is_reprinted_clean(self, db, staff):
        # Its text is on record the way the old version stored it.
        self._issue(db, staff)
        report = db.get(SurgicalReport, self.report_id)
        report.clinical_history_snapshot = f"CEA<normal{RESTYLE}"
        report.gross_description_summary = "<b>A: Skin <left></b><br/>Firm"
        db.commit()

        printed = _text(staff[2].get(f"/surgical-reports/{self.report_id}/pdf"))

        assert "CEA<normal" in printed
        assert "A: Skin <left> Firm" in printed
        assert "No malignancy" not in printed


class TestNongyne:
    def test_clinical_history(self, db, staff):
        desk, _, doctor, doctor_id = staff
        case = make_bare_nongyne_case(db, registrar_id=doctor_id)
        typed = "Effusion, LDH<serum, ADA >40"
        _ok(desk.patch(f"/nongyne-cytology/{case.id}", json={"clinical_history": typed + RESTYLE}))
        signers = [{"user_id": doctor_id, "role": "primary", "signed_at": local_now().isoformat()}]
        draft = {"case_id": case.id, "diagnosis": "<p>Malignant cells, N/C<1:1</p>", "signers": signers}
        _ok(doctor.post("/nongyne-diagnosis", json=draft))
        report = _ok(doctor.post(f"/nongyne-cyto-reports/{case.id}/publish", json={"signers": signers})).json()

        printed = _text(doctor.get(f"/nongyne-cyto-reports/{report['id']}/pdf"))

        assert typed in printed
        assert "Malignant cells, N/C<1:1" in printed
        assert "No malignancy" not in printed


def test_every_text_a_template_prints_unescaped_is_cleaned_first():
    """A new `| safe` on something people type has to go in RICH_TEXT_FIELDS."""
    # Files, colours and the header an admin sets under Settings.
    not_typed_per_case = {
        "font_path", "barcode_svg", "item.barcode_svg", "img.base64", "img.data_uri", "thumb",
        "primary_color", "primary_color_dark",
        "preview_date", "report_logo_url_snapshot", "report_footer_snapshot",
        "lab_name_snapshot", "lab_name_en_snapshot", "lab_address_snapshot", "lab_name_th", "lab_address",
    }
    templates = sorted((Path(pdf_service.TEMPLATE_DIR) / "reports").glob("*.html"))
    assert len(templates) >= 4
    printed = {}
    for template in templates:
        for expression in re.findall(r"\{\{(.*?)\}\}", template.read_text(encoding="utf-8"), re.S):
            if re.search(r"\|\s*safe\b", expression):
                value = re.sub(r"""'[^']*'|"[^"]*"|\|\s*safe\b""", "", expression)
                for name in set(re.findall(r"[a-z_][\w.]*", value)) - {"or", "if", "else"}:
                    printed.setdefault(name, template.name)

    cleaned = set(pdf_service.RICH_TEXT_FIELDS)
    assert {n: t for n, t in printed.items() if n not in cleaned | not_typed_per_case} == {}
    assert cleaned <= set(printed)


def test_the_cleaner_leaves_the_callers_values_alone(monkeypatch):
    from jinja2 import DictLoader, Environment

    env = Environment(loader=DictLoader({"t.html": "<p>{{ comment_summary | safe }}</p>{{ other }}"}), autoescape=True)
    monkeypatch.setattr(pdf_service, "env", env)
    data = {"comment_summary": f"x{RESTYLE}", "other": date(2026, 12, 27)}

    pdf_service.generate_pdf_blob(data, template_name="t.html")

    assert data["comment_summary"] == f"x{RESTYLE}"
