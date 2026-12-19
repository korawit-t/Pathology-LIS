"""The front desk reads a result once it is released, not before.

Two reads #414 left open, found in the 2026-12-19 route scan: a molecular
case's own page returned the draft result the list blanks, and the patient
card's gyne history returned the working Bethesda category. /storage also
served an out-lab PDF to anyone in the lab who had its path, which the case
list carries.
"""

import uuid

import pytest

from app.models.gyne_cyto_report import GyneCytoReport, GyneReportStatus
from app.models.gyne_diagnosis import GyneDiagnosis, GyneDiagnosisCategory
from app.models.molecular_case import MolecularCase
from tests.conftest import _make_user
from tests.factories import (
    make_anatomical_pathology_test,
    make_bare_gyne_case,
    make_hospital,
    make_patient,
)


def _login_as(client, db, roles):
    user, pwd = _make_user(db, f"u_{uuid.uuid4().hex[:10]}", "TestPass1!", roles)
    client.cookies.clear()
    assert client.post("/auth/login", data={"username": user.username, "password": pwd}).status_code == 200
    return client


class TestMolecularCase:
    @pytest.fixture
    def case(self, db, admin_user):
        case = MolecularCase(
            # Not "M26-...": the row stays for the rest of the run, and the
            # number generator would read it as the last one issued.
            accession_no=f"MX-{uuid.uuid4().hex[:8]}",
            ap_test_id=make_anatomical_pathology_test(db, category="Molecular").id,
            patient_id=make_patient(db).id, hospital_id=make_hospital(db).id,
            status="pending", result_text="DRAFT EGFR", outlab_pdf_path="molecular/x.pdf",
            hn="HN-M", registrar_id=admin_user[0].id,
        )
        db.add(case)
        db.commit()
        return case

    def test_register_opens_the_case_without_the_draft(self, client, db, case):
        _login_as(client, db, ["register"])

        body = client.get(f"/molecular-cases/{case.id}").json()

        assert body["hn"] == "HN-M"
        assert (body["result_text"], body["outlab_pdf_path"]) == (None, None)

    def test_register_reads_it_once_reported(self, client, db, case):
        case.status = "reported"
        db.commit()
        _login_as(client, db, ["register"])

        assert client.get(f"/molecular-cases/{case.id}").json()["result_text"] == "DRAFT EGFR"

    @pytest.mark.parametrize("roles", [["pathologist"], ["pathologist", "register"], ["lab_manager"]])
    def test_whoever_writes_the_result_still_gets_it(self, client, db, case, roles):
        """The result editor loads from here: blanking it for someone who also
        registers cases would save the blank over the draft."""
        _login_as(client, db, roles)

        assert client.get(f"/molecular-cases/{case.id}").json()["result_text"] == "DRAFT EGFR"


class TestGyneHistory:
    @pytest.fixture
    def categories(self, db):
        rows = [GyneDiagnosisCategory(code=uuid.uuid4().hex[:8], text=f"{t}-{uuid.uuid4().hex[:6]}")
                for t in ("NILM", "HSIL")]
        db.add_all(rows)
        db.commit()
        return rows

    def _history(self, client, case):
        rows = client.get(f"/patients/{case.patient_id}/gyne-cyto-history").json()
        return next(r for r in rows if r["id"] == case.id)

    def test_register_does_not_see_the_working_diagnosis(self, client, db, admin_user, categories):
        _, hsil = categories
        case = make_bare_gyne_case(db, registrar_id=admin_user[0].id)
        db.add(GyneDiagnosis(case_id=case.id, category_1_id=hsil.id, is_current=True))
        db.commit()

        _login_as(client, db, ["register"])
        assert self._history(client, case)["category_1"] is None

        _login_as(client, db, ["cytotechnologist"])
        assert self._history(client, case)["category_1"] == {"code": hsil.code, "text": hsil.text}

    def test_register_sees_what_was_published_during_a_revision(self, client, db, admin_user, categories):
        nilm, hsil = categories
        case = make_bare_gyne_case(db, registrar_id=admin_user[0].id)
        db.add(GyneDiagnosis(case_id=case.id, category_1_id=hsil.id, is_current=True))
        db.add(GyneCytoReport(
            case_id=case.id, hospital_id=case.hospital_id, accession_no=case.accession_no,
            status=GyneReportStatus.PUBLISHED, category_1_text=nilm.text,
        ))
        db.commit()

        _login_as(client, db, ["register"])
        assert self._history(client, case)["category_1"] == {"code": nilm.code, "text": nilm.text}


class TestRawResultFiles:
    @pytest.fixture
    def root(self, tmp_path, monkeypatch):
        import app.core.config

        monkeypatch.setattr(app.core.config.settings, "UPLOAD_ROOT", tmp_path)
        for folder in ("molecular", "outlab", "consults", "requests"):
            (tmp_path / folder).mkdir()
            (tmp_path / folder / "x.pdf").write_bytes(b"%PDF-1.4")
        return tmp_path

    @pytest.mark.parametrize("folder", ["molecular", "outlab", "consults"])
    def test_register_is_refused(self, client, db, root, folder):
        _login_as(client, db, ["register"])
        assert client.get(f"/storage/{folder}/x.pdf").status_code == 403

    def test_register_still_opens_request_forms(self, client, db, root):
        _login_as(client, db, ["register"])
        assert client.get("/storage/requests/x.pdf").status_code == 200

    @pytest.mark.parametrize("folder", ["molecular", "outlab", "consults"])
    def test_the_lab_is_not(self, client, db, root, folder):
        _login_as(client, db, ["pathologist"])
        assert client.get(f"/storage/{folder}/x.pdf").status_code == 200
