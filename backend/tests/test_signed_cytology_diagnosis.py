"""A gyne / non-gyne diagnosis stays as it was signed.

``PUT /gyne-diagnosis/{id}`` and ``PUT /nongyne-diagnosis/{id}`` wrote to a
closed case. Under gyne QC review the pathologist read the edited text on
screen and Agree published the one from before the edit (HSIL read, NILM
issued); on a signed-out case the history, the statistics and the next revision
followed text nobody had signed.
"""

from datetime import timedelta

import pytest

from app.crud.gyne_cyto_report import publish_gyne_report
from app.crud.gyne_diagnosis import create_initial_diagnosis
from app.crud.nongyne_cyto_report import publish_nongyne_report
from app.crud.nongyne_diagnosis import create_nongyne_diagnosis
from app.models.audit_log import AuditLog
from app.models.gyne_cyto_report import GyneCytoReport, GyneReportStatus
from app.models.gyne_diagnosis import GyneDiagnosis
from app.models.nongyne_cyto_report import NongyneCytoReport
from app.models.nongyne_diagnosis import NongyneDiagnosis
from app.schemas.gyne_diagnosis import GyneDiagnosisCreate
from app.schemas.nongyne_diagnosis import NongyneDiagnosisCreate
from app.utils.time import local_now
from tests.factories import make_bare_gyne_case, make_bare_nongyne_case, make_system_setting

SIGNED_AT = "2026-12-01T10:00:00"


def _consult_result_is_back(case):
    """Signed out, sent for an outside opinion, and the PDF has arrived."""
    case.is_out_lab_consult = True
    case.consult_status = "processing"
    case.consult_pdf_path = "consults/result.pdf"


@pytest.fixture
def gyne(db, pathologist_user, admin_user):
    """(case, diagnosis) with NILM on record; the test sets the case status."""
    make_system_setting(db)
    signer, _ = pathologist_user
    case = make_bare_gyne_case(db, registrar_id=admin_user[0].id)
    diag = create_initial_diagnosis(db, GyneDiagnosisCreate(
        case_id=case.id,
        interpretation="NILM",
        signers=[{"user_id": signer.id, "role": "primary", "signed_at": SIGNED_AT}],
    ))
    return case, diag


@pytest.fixture
def nongyne(db, pathologist_user, admin_user):
    """(case, diagnosis) of a case published through the real sign-out."""
    make_system_setting(db)
    signer, _ = pathologist_user
    case = make_bare_nongyne_case(db, registrar_id=admin_user[0].id)
    signers = [{"user_id": signer.id, "role": "primary", "signed_at": SIGNED_AT}]
    diag = create_nongyne_diagnosis(db, NongyneDiagnosisCreate(
        case_id=case.id, diagnosis="<p>Benign &amp; reactive</p>", signers=signers,
    ))
    diag.status = "signed"
    db.commit()
    publish_nongyne_report(db, case.id, signers=signers, current_user_id=signer.id)
    db.refresh(case)
    assert case.status == "published"
    return case, diag


def _set(db, case, status):
    case.status = status
    db.commit()


class TestGyne:
    def test_the_text_under_qc_review_is_the_text_that_was_sent(self, db, gyne, pathologist_client):
        case, diag = gyne
        _set(db, case, "pending_review")

        r = pathologist_client.put(f"/gyne-diagnosis/{diag.id}", json={"interpretation": "HSIL"})

        assert r.status_code == 409
        db.expire_all()
        assert db.get(GyneDiagnosis, diag.id).interpretation == "NILM"
        logged = db.query(AuditLog).filter(
            AuditLog.action == "QC_BYPASS_BLOCKED", AuditLog.resource_id == case.id
        ).one()
        assert logged.new_values["attempted"] == "update_diagnosis"

    @pytest.mark.parametrize("status, why", [("published", "signed out"), ("cancelled", "cancelled")])
    @pytest.mark.parametrize("change", [{"interpretation": "HSIL"}, {"note": "added"}, {"signers": []}])
    def test_a_closed_case_is_not_rewritten(self, db, gyne, pathologist_client, status, why, change):
        case, diag = gyne
        _set(db, case, status)

        r = pathologist_client.put(f"/gyne-diagnosis/{diag.id}", json=change)

        assert r.status_code == 423
        assert why in r.json()["detail"]
        db.expire_all()
        row = db.get(GyneDiagnosis, diag.id)
        assert (row.interpretation, row.note, len(row.signers)) == ("NILM", None, 1)

    def test_an_open_case_is_saved_as_before(self, db, gyne, pathologist_client):
        case, diag = gyne
        for status in ("registered", "screened", "revised"):
            _set(db, case, status)
            r = pathologist_client.put(f"/gyne-diagnosis/{diag.id}", json={"interpretation": status})
            assert r.status_code == 200
            assert r.json()["interpretation"] == status

    def test_saving_what_is_on_record_is_not_an_error(self, db, gyne, pathologist_client):
        """A tab from before the upgrade saves the whole form before a preview."""
        case, diag = gyne
        _set(db, case, "published")
        form = pathologist_client.get(f"/gyne-diagnosis/case/{case.id}").json()
        fields = ("interpretation", "note", "adequacy_id", "category_1_id", "signers")

        r = pathologist_client.put(f"/gyne-diagnosis/{diag.id}", json={f: form[f] for f in fields})

        assert r.status_code == 200

    def test_a_consult_result_can_be_signed_out(self, db, gyne, pathologist_client, two_pathologists):
        """The case stays published while an outside opinion is awaited; signing
        it out again saves the signatures, and only those."""
        case, diag = gyne
        case.status = "published"
        _consult_result_is_back(case)
        db.commit()
        url = f"/gyne-diagnosis/{diag.id}"
        signers = [*diag.signers, {"user_id": two_pathologists[0].id, "role": "co-sign pathologist",
                                   "signed_at": SIGNED_AT}]

        assert pathologist_client.put(url, json={"signers": signers}).status_code == 200
        r = pathologist_client.put(url, json={"signers": signers, "interpretation": "HSIL"})

        assert r.status_code == 423
        db.expire_all()
        row = db.get(GyneDiagnosis, diag.id)
        assert (row.interpretation, len(row.signers)) == ("NILM", 2)

    def test_a_replaced_version_is_history(self, db, gyne, pathologist_client):
        case, diag = gyne
        _set(db, case, "published")
        r = pathologist_client.put(
            f"/gyne-diagnosis/{diag.id}/revise",
            json={"interpretation": "HSIL", "revised_reason": "Reviewed again"},
        )
        assert r.status_code == 200

        old = pathologist_client.put(f"/gyne-diagnosis/{diag.id}", json={"interpretation": "x"})
        new = pathologist_client.put(f"/gyne-diagnosis/{r.json()['id']}", json={"interpretation": "LSIL"})

        assert (old.status_code, new.status_code) == (409, 200)

    def test_a_second_diagnosis_is_no_way_round(self, db, gyne, pathologist_client):
        case, _ = gyne
        body = {"case_id": case.id, "interpretation": "HSIL"}
        for status, code in (("screened", 409), ("pending_review", 409), ("published", 423)):
            _set(db, case, status)
            assert pathologist_client.post("/gyne-diagnosis", json=body).status_code == code
        assert db.query(GyneDiagnosis).filter(GyneDiagnosis.case_id == case.id).count() == 1

    def test_revising_does_not_reopen_a_cancelled_case(self, db, gyne, pathologist_client):
        case, diag = gyne
        case.is_cancelled = True
        _set(db, case, "cancelled")

        r = pathologist_client.put(
            f"/gyne-diagnosis/{diag.id}/revise", json={"revised_reason": "Reviewed again"}
        )

        assert r.status_code == 423
        db.expire_all()
        assert case.status == "cancelled"

    def test_agree_publishes_the_text_the_reviewer_saw(
        self, db, gyne, pathologist_client, pathologist_user, two_pathologists
    ):
        case, diag = gyne
        screener = two_pathologists[0]
        publish_gyne_report(
            db, case.id, signers=[{"user_id": screener.id, "role": "cytotechnologist"}],
            current_user_id=screener.id, is_abnormal=True,
        )
        pathologist_client.put(f"/gyne-diagnosis/{diag.id}", json={"interpretation": "HSIL"})
        on_screen = pathologist_client.get(f"/gyne-diagnosis/case/{case.id}").json()["interpretation"]

        r = pathologist_client.post(
            f"/gyne-cyto-reports/cases/{case.id}/complete-review", json={"review_result": "agree"}
        )

        assert r.status_code == 200, r.text
        issued = db.query(GyneCytoReport).filter(GyneCytoReport.case_id == case.id).one()
        db.refresh(issued)
        assert issued.status == GyneReportStatus.PUBLISHED
        assert issued.interpretation == on_screen == "NILM"


class TestNongyne:
    @pytest.mark.parametrize("field", ["diagnosis", "microscopic_description", "gross_description", "comment"])
    def test_a_signed_out_entry_is_not_rewritten(self, db, nongyne, pathologist_client, field):
        _, diag = nongyne
        before = getattr(diag, field)

        r = pathologist_client.put(f"/nongyne-diagnosis/{diag.id}", json={field: "<p>Malignant</p>"})

        assert r.status_code == 423
        assert "addendum" in r.json()["detail"]
        db.expire_all()
        assert getattr(db.get(NongyneDiagnosis, diag.id), field) == before

    def test_marking_it_draft_first_does_not_open_it(self, db, nongyne, pathologist_client):
        _, diag = nongyne
        assert pathologist_client.put(f"/nongyne-diagnosis/{diag.id}", json={"status": "draft"}).status_code == 423

    @pytest.mark.parametrize("status", ["pending_approval", "cancelled"])
    def test_nor_one_awaiting_approval_or_cancelled(self, db, nongyne, pathologist_client, status):
        case, diag = nongyne
        _set(db, case, status)
        new = {"case_id": case.id, "diagnosis": "Malignant"}
        revision = {"diagnosis": "Malignant", "revision_reason": "Second look"}

        assert pathologist_client.put(f"/nongyne-diagnosis/{diag.id}", json={"diagnosis": "x"}).status_code == 423
        assert pathologist_client.post("/nongyne-diagnosis", json=new).status_code == 423
        assert pathologist_client.post(f"/nongyne-diagnosis/{diag.id}/revise", json=revision).status_code == 423
        assert db.query(NongyneDiagnosis).filter(NongyneDiagnosis.case_id == case.id).count() == 1

    def test_an_addendum_is_written_and_saved_until_it_goes_out(
        self, db, nongyne, pathologist_client, pathologist_user
    ):
        case, _ = nongyne
        body = {"case_id": case.id, "diagnosis": "First words", "diagnosis_order": 2, "entry_type": "Addendum"}
        entry = pathologist_client.post("/nongyne-diagnosis", json=body).json()
        url = f"/nongyne-diagnosis/{entry['id']}"

        assert pathologist_client.put(url, json={"diagnosis": "Final words"}).status_code == 200
        # Sign-off marks it signed before it publishes; when the publish is
        # refused, the pathologist corrects the entry and tries again.
        assert pathologist_client.put(url, json={"status": "signed"}).status_code == 200
        assert pathologist_client.put(url, json={"diagnosis": "Better words"}).status_code == 200

        publish_nongyne_report(db, case.id, current_user_id=pathologist_user[0].id)
        assert pathologist_client.put(url, json={"diagnosis": "Too late"}).status_code == 423

    def test_a_leftover_draft_that_went_out_is_closed_too(self, db, nongyne, pathologist_client):
        """Before one addendum was one entry, a preview left a newer draft
        behind, and the report was built from the newest."""
        case, _ = nongyne
        leftover = create_nongyne_diagnosis(db, NongyneDiagnosisCreate(
            case_id=case.id, diagnosis="Printed", diagnosis_order=2, entry_type="Addendum",
        ))
        db.query(NongyneCytoReport).filter(NongyneCytoReport.case_id == case.id).update(
            {"published_at": local_now() + timedelta(minutes=1)}
        )
        db.commit()

        r = pathologist_client.put(f"/nongyne-diagnosis/{leftover.id}", json={"diagnosis": "Other"})

        assert r.status_code == 423

    def test_the_same_words_in_other_markup_are_not_a_change(self, db, nongyne, pathologist_client):
        _, diag = nongyne
        r = pathologist_client.put(
            f"/nongyne-diagnosis/{diag.id}",
            json={"diagnosis": "<div><b>Benign</b> &amp; reactive</div>", "comment": "", "status": "signed"},
        )
        assert r.status_code == 200
        assert r.json()["diagnosis"] == "<p>Benign &amp; reactive</p>"

    def test_a_consult_result_can_be_signed_out(self, db, nongyne, pathologist_client, two_pathologists):
        case, diag = nongyne
        _consult_result_is_back(case)
        db.commit()
        signers = [*diag.signers, {"user_id": two_pathologists[0].id, "role": "co-sign pathologist"}]
        body = {"diagnosis": diag.diagnosis, "status": "signed", "signers": signers}
        url = f"/nongyne-diagnosis/{diag.id}"

        assert len(pathologist_client.put(url, json=body).json()["signers"]) == 2
        assert pathologist_client.put(url, json={**body, "diagnosis": "Malignant"}).status_code == 423

    def test_a_consult_result_does_not_turn_the_entry_back_into_a_draft(self, db, nongyne, pathologist_client):
        """Signing out again sends "signed"; no screen sends "draft" here."""
        case, diag = nongyne
        _consult_result_is_back(case)
        db.commit()

        r = pathologist_client.put(f"/nongyne-diagnosis/{diag.id}", json={"status": "draft"})

        assert r.status_code == 423
        db.expire_all()
        assert db.get(NongyneDiagnosis, diag.id).status == "signed"

    def test_a_case_sent_back_by_the_approver_is_open_again(self, db, nongyne, pathologist_client):
        case, diag = nongyne
        _set(db, case, "screened")
        r = pathologist_client.put(f"/nongyne-diagnosis/{diag.id}", json={"diagnosis": "Corrected"})
        assert r.status_code == 200
