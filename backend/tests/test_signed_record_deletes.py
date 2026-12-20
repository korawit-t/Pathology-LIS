"""What can still be deleted once a result has gone out.

Two routes used to delete from a signed case as readily as from an open one:
``DELETE /nongyne-diagnosis/{id}`` (the surgical one refuses) and
``DELETE .../request-files/{id}``, which is open to every lab role.
"""

import pytest

from app.crud.nongyne_diagnosis import create_nongyne_diagnosis
from app.models.gyne_cyto_report import GyneCytoReport
from app.models.gyne_cyto_request_file import GyneCytoRequestFile
from app.models.nongyne_cyto_report import NongyneCytoReport
from app.models.nongyne_diagnosis import NongyneDiagnosis
from app.models.nongyne_request_file import NongyneRequestFile
from app.models.surgical_report import SurgicalReport
from app.models.surgical_request_file import SurgicalRequestFile
from app.schemas.nongyne_diagnosis import NongyneDiagnosisCreate
from tests.factories import make_bare_case, make_bare_gyne_case, make_bare_nongyne_case


class TestNongyneDiagnosisDelete:
    def _make(self, db, registrar_id, status):
        case = make_bare_nongyne_case(db, registrar_id=registrar_id)
        diag = create_nongyne_diagnosis(
            db, NongyneDiagnosisCreate(case_id=case.id, diagnosis="Adenocarcinoma")
        )
        diag.status = status
        db.commit()
        return diag.id

    def test_signed_diagnosis_cannot_be_deleted(self, db, lab_manager_client, admin_user):
        registrar, _ = admin_user
        diag_id = self._make(db, registrar.id, "signed")

        response = lab_manager_client.delete(f"/nongyne-diagnosis/{diag_id}")

        # Same answer as DELETE /surgical-diagnoses/{id}.
        assert response.status_code == 400
        assert "signed" in response.json()["detail"].lower()
        db.expire_all()
        assert db.get(NongyneDiagnosis, diag_id) is not None

    def test_setting_it_back_to_draft_does_not_open_the_delete(
        self, db, lab_manager_client, admin_user
    ):
        registrar, _ = admin_user
        diag_id = self._make(db, registrar.id, "draft")
        url = f"/nongyne-diagnosis/{diag_id}"
        assert lab_manager_client.put(url, json={"status": "signed"}).status_code == 200
        lab_manager_client.put(url, json={"status": "draft"})

        assert lab_manager_client.delete(url).status_code == 400

    def test_draft_can_still_be_deleted(self, db, lab_manager_client, admin_user):
        registrar, _ = admin_user
        diag_id = self._make(db, registrar.id, "draft")

        assert lab_manager_client.delete(f"/nongyne-diagnosis/{diag_id}").status_code == 204

        db.expire_all()
        assert db.get(NongyneDiagnosis, diag_id) is None


# case type -> (url prefix, case factory, request-file model, report model)
CASE_TYPES = {
    "surgical": ("/surgical-cases", make_bare_case, SurgicalRequestFile, SurgicalReport),
    "gyne": ("/gyne-cytology", make_bare_gyne_case, GyneCytoRequestFile, GyneCytoReport),
    "nongyne": ("/nongyne-cytology", make_bare_nongyne_case, NongyneRequestFile, NongyneCytoReport),
}


class TestRequestFileDelete:
    """staff_client is histo: a role with no say over the case's paperwork."""

    def _make(self, db, case_type, registrar_id, tmp_path, *, status, report_status=None):
        _, make_case, file_model, report_model = CASE_TYPES[case_type]
        case = make_case(db, registrar_id=registrar_id)
        case.status = status
        stored = tmp_path / "request.pdf"
        stored.write_bytes(b"%PDF-1.4 request form")
        row = file_model(
            case_id=case.id, file_path=str(stored), file_name="request.pdf",
            file_type="application/pdf", uploaded_by_id=registrar_id,
        )
        db.add(row)
        if report_status:
            db.add(report_model(
                case_id=case.id, accession_no=case.accession_no,
                hospital_id=case.hospital_id, status=report_status,
            ))
        db.commit()
        return row.id, stored

    @pytest.fixture(autouse=True)
    def _upload_root(self, tmp_path, monkeypatch):
        from app.core.config import settings

        monkeypatch.setattr(settings, "UPLOAD_ROOT", tmp_path)

    @pytest.mark.parametrize(
        "case_type, status, report_status",
        [
            ("surgical", "signed out", None),
            ("gyne", "published", None),
            ("gyne", "revised", None),
            ("nongyne", "published", None),
            # The case has moved on (an addendum waiting for approval, a
            # revision, a cancel) but a report already went out on this form.
            ("surgical", "pending peer review", "published"),
            ("gyne", "pending_review", "published"),
            ("nongyne", "pending_approval", "published"),
            ("nongyne", "cancelled", "published"),
        ],
    )
    def test_refused_once_the_result_is_out(
        self, db, staff_client, admin_user, tmp_path, case_type, status, report_status
    ):
        registrar, _ = admin_user
        prefix, _, file_model, _ = CASE_TYPES[case_type]
        file_id, stored = self._make(
            db, case_type, registrar.id, tmp_path, status=status, report_status=report_status
        )

        response = staff_client.delete(f"{prefix}/request-files/{file_id}")

        assert response.status_code == 423
        assert stored.exists()
        db.expire_all()
        assert db.get(file_model, file_id) is not None

    @pytest.mark.parametrize(
        "case_type, status, report_status",
        [
            ("surgical", "registered", None),
            ("surgical", "pending diagnosis", "draft"),
            ("surgical", "pending peer review", "pending"),
            ("gyne", "registered", None),
            ("gyne", "pending_review", "pending"),
            ("nongyne", "registered", None),
            ("nongyne", "pending_approval", "pending"),
        ],
    )
    def test_still_allowed_before_that(
        self, db, staff_client, admin_user, tmp_path, case_type, status, report_status
    ):
        registrar, _ = admin_user
        prefix, _, file_model, _ = CASE_TYPES[case_type]
        file_id, stored = self._make(
            db, case_type, registrar.id, tmp_path, status=status, report_status=report_status
        )

        response = staff_client.delete(f"{prefix}/request-files/{file_id}")

        assert response.status_code == 204
        assert not stored.exists()
        db.expire_all()
        assert db.get(file_model, file_id) is None
