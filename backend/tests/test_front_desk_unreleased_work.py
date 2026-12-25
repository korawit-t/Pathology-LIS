"""The front desk reads a surgical result once it is released, not before.

Found in the 2026-12-25 route scan. A register account sees only signed-out
results (#414), but five routes still handed over work done before sign-out:

- every report of a case, pending ones included, with the text written so far
  and the co-signers' notes to each other, inside the case on
  GET /surgical-cases, /surgical-cases/{id} and /patients/{id}/history;
- the colleagues' opinions on GET /internal-consults/report/...;
- the approver's comments on GET /approvals/{report_id}/logs.
"""

import uuid

import pytest

from app.models.gyne_cyto_report import GyneCytoReport, GyneReportStatus
from app.models.internal_consult import InternalConsult
from app.models.surgical_report import ReportApprovalLog, ReportSigner, SurgicalReport
from app.utils.time import local_now
from tests.conftest import _make_user
from tests.factories import make_hospital, make_pending_gyne_report, make_signable_case

PENDING_TEXT = "ZZ-PENDING-DIAGNOSIS"
CONSULT_NOTE = "ZZ-WHY-I-ASKED"
DISAGREE_NOTE = "ZZ-WHY-I-DISAGREE"
OPINION = "ZZ-COLLEAGUE-OPINION"
APPROVER_COMMENT = "ZZ-APPROVER-COMMENT"
UNRELEASED = (PENDING_TEXT, CONSULT_NOTE, DISAGREE_NOTE, OPINION, APPROVER_COMMENT)


def _login_as(client, db, roles):
    user, pwd = _make_user(db, f"u_{uuid.uuid4().hex[:10]}", "TestPass1!", roles)
    client.cookies.clear()
    assert client.post("/auth/login", data={"username": user.username, "password": pwd}).status_code == 200
    return user


@pytest.fixture
def case(db, admin_user, pathologist_user):
    """A signed-out case with its published report (signed by a co-signer who
    disagreed) and a newer report still waiting for the approver, which was
    sent back once and discussed in an internal consult."""
    hospital = make_hospital(db)
    case, _ = make_signable_case(db, registrar_id=admin_user[0].id, hospital=hospital)
    case.status = "signed out"
    pathologist = pathologist_user[0]

    published = SurgicalReport(
        case_id=case.id, hospital_id=hospital.id, accession_no=case.accession_no,
        status="published", published_at=local_now(), diagnosis_summary="RELEASED DIAGNOSIS",
    )
    pending = SurgicalReport(
        case_id=case.id, hospital_id=hospital.id, accession_no=case.accession_no,
        status="pending", diagnosis_summary=PENDING_TEXT, version_no=2,
    )
    db.add_all([published, pending])
    db.flush()
    db.add_all([
        ReportSigner(report_id=published.id, user_id=pathologist.id, role="co-signer",
                     consult_note=CONSULT_NOTE, agreement="disagree",
                     agreement_note=DISAGREE_NOTE, signed_at=local_now()),
        ReportApprovalLog(report_id=pending.id, approver_id=admin_user[0].id,
                          action="REQUEST_CHANGES", comment=APPROVER_COMMENT),
        InternalConsult(case_type="surgical", report_id=pending.id, requester_id=pathologist.id,
                        consultant_id=admin_user[0].id, reason="second look", opinion=OPINION,
                        status="responded"),
    ])
    db.commit()
    return case, published, pending


def _assert_nothing_unreleased(text):
    for marker in UNRELEASED:
        assert marker not in text, marker


class TestFrontDesk:
    def test_the_case_carries_only_the_published_report(self, client, db, case):
        case, published, _ = case
        _login_as(client, db, ["register"])

        r = client.get(f"/surgical-cases/{case.id}")

        assert r.status_code == 200, r.text
        assert [rep["id"] for rep in r.json()["reports"]] == [published.id]
        assert "RELEASED DIAGNOSIS" in r.text
        _assert_nothing_unreleased(r.text)

    def test_the_case_list(self, client, db, case):
        case, published, _ = case
        _login_as(client, db, ["register"])

        r = client.get("/surgical-cases", params={"search": case.accession_no})

        assert r.status_code == 200, r.text
        (item,) = r.json()["items"]
        assert [rep["id"] for rep in item["reports"]] == [published.id]
        _assert_nothing_unreleased(r.text)

    def test_the_patient_history(self, client, db, case):
        case, published, _ = case
        _login_as(client, db, ["register"])

        r = client.get(f"/patients/{case.patient_id}/history")

        assert r.status_code == 200, r.text
        assert [rep["id"] for rep in r.json()[0]["reports"]] == [published.id]
        _assert_nothing_unreleased(r.text)

    def test_saving_the_case_answers_with_the_same_view(self, client, db, case):
        case, published, _ = case
        _login_as(client, db, ["register"])

        r = client.patch(f"/surgical-cases/{case.id}", json={})

        assert r.status_code == 200, r.text
        assert [rep["id"] for rep in r.json()["reports"]] == [published.id]
        _assert_nothing_unreleased(r.text)

    @pytest.mark.parametrize("all_reports", [False, True], ids=["case-history", "print-list"])
    def test_report_lists_leave_out_the_signers_notes(self, client, db, case, all_reports):
        case, published, _ = case
        _login_as(client, db, ["register"])

        if all_reports:
            r = client.get("/surgical-reports/all", params={"search": case.accession_no})
        else:
            r = client.get(f"/surgical-reports/cases/{case.id}")

        assert r.status_code == 200, r.text
        (item,) = r.json()["items"]
        assert item["id"] == published.id
        (signer,) = item["signers"]
        assert signer["signed_at"] is not None
        assert (signer["consult_note"], signer["agreement"], signer["agreement_note"]) == (None, None, None)

    def test_consults_and_approval_comments_are_refused(self, client, db, case):
        _, _, pending = case
        _login_as(client, db, ["register"])

        assert client.get(f"/internal-consults/report/surgical/{pending.id}").status_code == 403
        assert client.get("/internal-consults/my-pending").status_code == 403
        assert client.get(f"/approvals/{pending.id}/logs").status_code == 403

    def test_gyne_report_history_leaves_out_the_signers_notes(self, client, db, admin_user, pathologist_user):
        gyne_case, report = make_pending_gyne_report(db, admin_user[0].id, pathologist_user[0].id)
        report = db.get(GyneCytoReport, report.id)
        report.status = GyneReportStatus.PUBLISHED
        for signer in report.signers:
            signer.consult_note, signer.agreement_note = CONSULT_NOTE, DISAGREE_NOTE
        db.commit()
        _login_as(client, db, ["register"])

        r = client.get(f"/gyne-cyto-reports/cases/{gyne_case.id}")

        assert r.status_code == 200, r.text
        assert [rep["id"] for rep in r.json()] == [report.id]
        _assert_nothing_unreleased(r.text)


class TestLabStillSeesItsWork:
    def test_the_pathologist_gets_every_report_and_note(self, client, db, case):
        case, published, pending = case
        _login_as(client, db, ["pathologist"])

        body = client.get(f"/surgical-cases/{case.id}").json()

        assert {rep["id"] for rep in body["reports"]} == {published.id, pending.id}
        signer = next(rep for rep in body["reports"] if rep["id"] == published.id)["signers"][0]
        assert (signer["consult_note"], signer["agreement_note"]) == (CONSULT_NOTE, DISAGREE_NOTE)

    def test_the_pathologist_reads_consults_and_approval_comments(self, client, db, case):
        _, _, pending = case
        _login_as(client, db, ["pathologist"])

        consults = client.get(f"/internal-consults/report/surgical/{pending.id}")
        logs = client.get(f"/approvals/{pending.id}/logs")

        assert consults.status_code == 200 and OPINION in consults.text
        assert logs.status_code == 200 and APPROVER_COMMENT in logs.text
