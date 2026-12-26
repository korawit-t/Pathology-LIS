"""What may go out on a sign-out, and what a sign-out may change.

- A cancelled case is never signed out, published or approved.
- "Require All Signatures" counts the people on the saved report, not only the
  ones the request chose to name, and an empty list is not "everyone signed".
- Saving or signing one surgical case writes to that case only.
- Approving or returning a surgical report touches its own round only.
- A reported molecular result is final (it has no report rows behind it).
"""

import uuid

import pytest
from fastapi.testclient import TestClient

from app.crud.gyne_diagnosis import create_initial_diagnosis
from app.crud.nongyne_diagnosis import create_nongyne_diagnosis
from app.models.audit_log import AuditLog
from app.models.his_export_log import HisExportLog
from app.models.surgical_diagnosis import SurgicalDiagnosis
from app.models.surgical_report import ReportSigner, SurgicalReport
from app.models.surgical_specimen import SurgicalSpecimen
from app.models.user import User
from app.schemas.gyne_diagnosis import GyneDiagnosisCreate
from app.schemas.nongyne_diagnosis import NongyneDiagnosisCreate
from app.schemas.surgical_bulk import DiagnosisEntry
from main import app
from tests.conftest import _login, _make_user
from tests.factories import (
    build_bulk_save_payload,
    clear_system_settings,
    make_anatomical_pathology_test,
    make_bare_gyne_case,
    make_bare_nongyne_case,
    make_hospital,
    make_patient,
    make_pending_nongyne_report,
    make_signable_case,
    make_system_setting,
)

PWD = "TestPass1!"


@pytest.fixture(autouse=True)
def _isolate_system_settings(db):
    yield
    db.rollback()
    clear_system_settings(db)


@pytest.fixture
def user(db):
    def make(*roles):
        return _make_user(db, f"ri_{uuid.uuid4().hex[:10]}", PWD, list(roles))[0]

    return make


@pytest.fixture
def as_user():
    """A signed-in client of their own for each user (one cookie jar each)."""

    def sign_in(u):
        return _login(TestClient(app), u.username, PWD)

    return sign_in


def _sign_out(client, case_id, payload):
    return client.post(
        f"/surgical-reports/{case_id}/finalize-snapshot", json=payload.model_dump(mode="json")
    )


def _save_draft(client, payload):
    return client.post("/surgical-diagnoses/bulk-save-draft", json=payload.model_dump(mode="json"))


def _cancel(client, prefix, case_id):
    r = client.post(f"/{prefix}/{case_id}/cancel", json={"reason": "wrong patient"})
    assert r.status_code == 200, r.text


# ─── Cancelled cases ─────────────────────────────────────────────────────────


class TestCancelledCasesStayCancelled:
    def test_surgical_sign_out_is_refused(self, db, user, as_user):
        make_system_setting(db)
        path = user("pathologist")
        case, specimen = make_signable_case(db, registrar_id=path.id)
        _cancel(as_user(user("admin")), "surgical-cases", case.id)

        r = _sign_out(as_user(path), case.id, build_bulk_save_payload(case.id, specimen.id, path.id))

        assert r.status_code == 423, r.text
        assert "cancelled" in r.json()["detail"]
        db.refresh(case)
        assert (case.status, case.is_cancelled) == ("cancelled", True)
        assert db.query(SurgicalReport).filter_by(case_id=case.id).count() == 0

    def test_surgical_approval_is_refused_but_the_report_can_be_sent_back(self, db, user, as_user):
        make_system_setting(db, enable_approve_system=True)
        path = user("pathologist")
        case, specimen = make_signable_case(db, registrar_id=path.id)
        signed = _sign_out(as_user(path), case.id, build_bulk_save_payload(case.id, specimen.id, path.id))
        assert signed.json()["status"] == "pending"
        _cancel(as_user(user("admin")), "surgical-cases", case.id)
        senior = as_user(user("senior_pathologist"))
        url = f"/approvals/surgical/{signed.json()['id']}"

        assert senior.post(url, json={"action": "APPROVE"}).status_code == 423
        back = senior.post(url, json={"action": "REJECTED"})

        assert back.status_code == 200, back.text
        assert back.json()["status"] == "draft"
        db.refresh(case)
        assert case.status == "cancelled"

    @pytest.mark.parametrize("kind", ["gyne", "nongyne"])
    def test_cytology_publish_is_refused(self, db, user, as_user, kind):
        make_system_setting(db)
        path = user("pathologist")
        if kind == "gyne":
            case = make_bare_gyne_case(db, registrar_id=path.id)
            create_initial_diagnosis(db, GyneDiagnosisCreate(case_id=case.id), actor_id=path.id)
        else:
            case = make_bare_nongyne_case(db, registrar_id=path.id)
            create_nongyne_diagnosis(db, NongyneDiagnosisCreate(case_id=case.id, diagnosis="Dx"))
        _cancel(as_user(user("admin")), f"{kind}-cytology", case.id)

        r = as_user(path).post(
            f"/{kind}-cyto-reports/{case.id}/publish",
            json={"signers": [{"user_id": path.id, "role": "primary"}]},
        )

        assert r.status_code == 423, r.text
        db.refresh(case)
        assert (case.status, case.is_cancelled) == ("cancelled", True)

    def test_nongyne_approval_is_refused_but_the_report_can_be_sent_back(self, db, user, as_user):
        path = user("pathologist")
        case, report = make_pending_nongyne_report(db, path.id, path.id)
        _cancel(as_user(user("admin")), "nongyne-cytology", case.id)
        senior = as_user(user("senior_pathologist"))
        url = f"/approvals/nongyne/{report.id}"

        assert senior.post(url, json={"action": "APPROVE"}).status_code == 423
        assert senior.post(url, json={"action": "REJECTED"}).status_code == 200

        db.refresh(case)
        db.refresh(report)
        assert case.status == "cancelled"
        assert report.status.value == "draft"
        assert (
            db.query(HisExportLog)
            .filter_by(resource_type="NongyneCytoReport", resource_id=report.id)
            .count()
            == 0
        )


# ─── Require all signatures ──────────────────────────────────────────────────


class TestRequireAllSignatures:
    def test_surgical_with_no_signer_is_refused(self, db, user, as_user):
        make_system_setting(db, require_all_pathologists_sign=True)
        path = user("pathologist")
        case, specimen = make_signable_case(db, registrar_id=path.id)

        r = _sign_out(
            as_user(path), case.id,
            build_bulk_save_payload(case.id, specimen.id, path.id, pathologists=[]),
        )

        assert r.status_code == 409, r.text
        assert "signer" in r.json()["detail"]
        db.refresh(case)
        assert case.status != "signed out"
        assert db.query(SurgicalReport).filter_by(case_id=case.id, status="published").count() == 0

    def test_surgical_waits_for_every_listed_signer(self, db, user, as_user):
        make_system_setting(db, require_all_pathologists_sign=True)
        first, second = user("pathologist"), user("pathologist")
        case, specimen = make_signable_case(db, registrar_id=first.id)
        payload = build_bulk_save_payload(
            case.id, specimen.id, first.id,
            pathologists=[
                {"user_id": first.id, "role": "primary"},
                {"user_id": second.id, "role": "co-signer"},
            ],
        )

        assert _sign_out(as_user(first), case.id, payload).json()["status"] == "draft"
        assert _sign_out(as_user(second), case.id, payload).json()["status"] == "published"

    @staticmethod
    def _case(db, kind, cyto, path):
        signers = [
            {"user_id": cyto.id, "role": "cytotechnologist"},
            {"user_id": path.id, "role": "primary"},
        ]
        if kind == "gyne":
            case = make_bare_gyne_case(db, registrar_id=cyto.id)
            create_initial_diagnosis(
                db, GyneDiagnosisCreate(case_id=case.id, signers=signers), actor_id=cyto.id
            )
        else:
            case = make_bare_nongyne_case(db, registrar_id=cyto.id)
            create_nongyne_diagnosis(
                db, NongyneDiagnosisCreate(case_id=case.id, diagnosis="Dx", signers=signers)
            )
        return case

    @pytest.mark.parametrize("kind", ["gyne", "nongyne"])
    def test_cytology_names_the_unsigned_person_left_out_of_the_request(
        self, db, user, as_user, kind
    ):
        make_system_setting(db, require_all_gyne_sign=True, require_all_non_gyne_sign=True)
        # Whoever may sign it out: a non-gyne report takes a pathologist.
        signing = user("cytotechnologist" if kind == "gyne" else "pathologist")
        path = user("pathologist")
        client = as_user(signing)

        for signers in ([{"user_id": signing.id, "role": "cytotechnologist"}], []):
            case = self._case(db, kind, signing, path)
            r = client.post(f"/{kind}-cyto-reports/{case.id}/publish", json={"signers": signers})
            assert r.status_code == 409, r.text
            assert path.full_name in r.json()["detail"]
            assert signing.full_name not in r.json()["detail"]

    @pytest.mark.parametrize("kind", ["gyne", "nongyne"])
    def test_cytology_with_nobody_listed_is_refused(self, db, user, as_user, kind):
        make_system_setting(db, require_all_gyne_sign=True, require_all_non_gyne_sign=True)
        path = user("pathologist")
        if kind == "gyne":
            case = make_bare_gyne_case(db, registrar_id=path.id)
            create_initial_diagnosis(db, GyneDiagnosisCreate(case_id=case.id), actor_id=path.id)
        else:
            case = make_bare_nongyne_case(db, registrar_id=path.id)
            create_nongyne_diagnosis(db, NongyneDiagnosisCreate(case_id=case.id, diagnosis="Dx"))

        r = as_user(path).post(f"/{kind}-cyto-reports/{case.id}/publish", json={"signers": []})

        assert r.status_code == 409, r.text
        assert "nobody is listed" in r.json()["detail"]

    def test_taking_a_signer_off_the_saved_diagnosis_still_works(self, db, user, as_user):
        """What the screens do: the Signatories card is saved, then published."""
        make_system_setting(db, require_all_non_gyne_sign=True)
        path, other = user("pathologist"), user("pathologist")
        case = self._case(db, "nongyne", other, path)
        client = as_user(path)
        mine = [{"user_id": path.id, "role": "primary"}]
        current = client.get(f"/nongyne-diagnosis/case/{case.id}").json()[0]
        assert len(current["signers"]) == 2
        saved = client.put(f"/nongyne-diagnosis/{current['id']}", json={"signers": mine})
        assert saved.status_code == 200, saved.text

        r = client.post(f"/nongyne-cyto-reports/{case.id}/publish", json={"signers": mine})

        assert r.status_code == 200, r.text
        assert r.json()["status"] == "published"

    def test_first_nongyne_save_keeps_the_signers_but_not_claimed_signatures(
        self, db, user, as_user
    ):
        make_system_setting(db, require_all_non_gyne_sign=True)
        cyto, path = user("cytotechnologist"), user("pathologist")
        case = make_bare_nongyne_case(db, registrar_id=cyto.id)
        claimed = "2026-12-01T09:00:00"

        r = as_user(cyto).post("/nongyne-diagnosis", json={
            "case_id": case.id, "diagnosis": "Dx",
            "signers": [
                {"user_id": cyto.id, "role": "cytotechnologist", "signed_at": claimed},
                {"user_id": path.id, "role": "primary", "signed_at": claimed},
            ],
        })

        assert r.status_code == 200, r.text
        signed = {s["user_id"]: s["signed_at"] for s in r.json()["signers"]}
        assert signed[cyto.id] is not None
        assert signed[path.id] is None

    def test_addendum_is_not_held_by_the_first_rounds_unsigned_signers(self, db, user, as_user):
        make_system_setting(db, require_all_non_gyne_sign=False)
        cyto, path = user("cytotechnologist"), user("pathologist")
        case = self._case(db, "nongyne", cyto, path)
        client = as_user(path)
        mine = [{"user_id": path.id, "role": "primary"}]
        first = client.post(f"/nongyne-cyto-reports/{case.id}/publish", json={"signers": mine})
        assert first.json()["status"] == "published", first.text
        make_system_setting(db, require_all_non_gyne_sign=True)
        created = client.post("/nongyne-diagnosis", json={
            "case_id": case.id, "diagnosis": "More", "diagnosis_order": 2, "entry_type": "Addendum",
        })
        assert created.status_code == 200, created.text

        r = client.post(f"/nongyne-cyto-reports/{case.id}/publish", json={"signers": mine})

        assert r.status_code == 200, r.text

    def test_setting_off_is_unchanged(self, db, user, as_user):
        make_system_setting(db, require_all_non_gyne_sign=False)
        cyto, path = user("cytotechnologist"), user("pathologist")
        case = self._case(db, "nongyne", cyto, path)

        r = as_user(path).post(
            f"/nongyne-cyto-reports/{case.id}/publish",
            json={"signers": [{"user_id": path.id, "role": "primary"}]},
        )

        assert r.status_code == 200, r.text


# ─── One surgical case at a time ─────────────────────────────────────────────


class TestSurgicalSaveStaysInItsCase:
    def test_another_cases_specimen_is_refused(self, db, user, as_user):
        make_system_setting(db)
        path = user("pathologist")
        other_case, other_specimen = make_signable_case(db, registrar_id=path.id)
        other_specimen.gross_description = "<p>Original</p>"
        db.commit()
        case, specimen = make_signable_case(db, registrar_id=path.id)
        client = as_user(path)

        for overrides in (
            {"gross_descriptions": {other_specimen.id: "<p>Overwritten</p>"}},
            {"diagnoses": {other_specimen.id: DiagnosisEntry(diagnosis="Elsewhere")}},
        ):
            r = _save_draft(client, build_bulk_save_payload(case.id, specimen.id, path.id, **overrides))
            assert r.status_code == 422, r.text
            assert str(other_specimen.id) in r.json()["detail"]

        db.expire_all()
        assert db.get(SurgicalSpecimen, other_specimen.id).gross_description == "<p>Original</p>"
        assert db.query(SurgicalDiagnosis).filter_by(case_id=case.id).count() == 0

    def test_own_gross_text_is_saved(self, db, user, as_user):
        make_system_setting(db)
        path = user("pathologist")
        case, specimen = make_signable_case(db, registrar_id=path.id)

        r = _save_draft(
            as_user(path),
            build_bulk_save_payload(
                case.id, specimen.id, path.id, gross_descriptions={specimen.id: "<p>Mine</p>"}
            ),
        )

        assert r.status_code == 200, r.text
        db.expire_all()
        assert db.get(SurgicalSpecimen, specimen.id).gross_description == "<p>Mine</p>"

    @pytest.mark.parametrize(
        "route", ["/surgical-reports/{id}/finalize-snapshot", "/surgical-diagnoses/{id}/finalize"]
    )
    def test_sign_out_refuses_the_diagnosis_of_another_case(self, db, user, as_user, route):
        make_system_setting(db)
        path = user("pathologist")
        case, _ = make_signable_case(db, registrar_id=path.id)
        other_case, other_specimen = make_signable_case(db, registrar_id=path.id)
        payload = build_bulk_save_payload(other_case.id, other_specimen.id, path.id)

        r = as_user(path).post(route.format(id=case.id), json=payload.model_dump(mode="json"))

        assert r.status_code == 422, r.text
        assert db.query(SurgicalReport).filter(
            SurgicalReport.case_id.in_([case.id, other_case.id])
        ).count() == 0


# ─── Approving one round ─────────────────────────────────────────────────────


class TestSurgicalApprovalRound:
    @staticmethod
    def _pending(db, user, as_user):
        make_system_setting(db, enable_approve_system=True)
        path = user("pathologist")
        case, specimen = make_signable_case(db, registrar_id=path.id)
        r = _sign_out(as_user(path), case.id, build_bulk_save_payload(case.id, specimen.id, path.id))
        assert r.json()["status"] == "pending", r.text
        return path, case, specimen, r.json()["id"]

    @staticmethod
    def _rounds(db, case_id):
        db.expire_all()
        return {
            d.diagnosis_order: d.status
            for d in db.query(SurgicalDiagnosis).filter_by(case_id=case_id)
        }

    def test_saving_while_a_report_awaits_approval_is_refused(self, db, user, as_user):
        path, case, specimen, _ = self._pending(db, user, as_user)

        r = _save_draft(as_user(path), build_bulk_save_payload(case.id, specimen.id, path.id))

        assert r.status_code == 423, r.text
        assert "awaiting approval" in r.json()["detail"]
        assert list(self._rounds(db, case.id)) == [1]

    def test_approving_leaves_a_later_draft_alone(self, db, user, as_user):
        path, case, specimen, report_id = self._pending(db, user, as_user)
        # One that got in before saving was refused.
        db.add(SurgicalDiagnosis(
            case_id=case.id, surgical_specimen_id=specimen.id, diagnosis_level="SPECIMEN",
            diagnosis="Unfinished", status="draft", diagnosis_order=2,
        ))
        db.commit()

        r = as_user(user("senior_pathologist")).post(
            f"/approvals/surgical/{report_id}", json={"action": "APPROVE"}
        )

        assert r.status_code == 200, r.text
        assert r.json()["status"] == "published"
        assert self._rounds(db, case.id) == {1: "signed", 2: "draft"}

    def test_returning_an_addendum_keeps_the_published_round_signed(self, db, user, as_user):
        path, case, specimen, report_id = self._pending(db, user, as_user)
        senior = as_user(user("senior_pathologist"))
        senior.post(f"/approvals/surgical/{report_id}", json={"action": "APPROVE"})
        addendum = _sign_out(
            as_user(path), case.id, build_bulk_save_payload(case.id, specimen.id, path.id)
        )
        assert addendum.json()["status"] == "pending", addendum.text
        assert self._rounds(db, case.id) == {1: "signed", 2: "signed"}

        r = senior.post(
            f"/approvals/surgical/{addendum.json()['id']}", json={"action": "REJECTED"}
        )

        assert r.status_code == 200, r.text
        assert self._rounds(db, case.id) == {1: "signed", 2: "draft"}
        signed = db.query(ReportSigner).filter_by(report_id=report_id).one()
        assert signed.signed_at is not None


# ─── Molecular ───────────────────────────────────────────────────────────────


class TestReportedMolecularResultIsFinal:
    @pytest.fixture
    def setup(self, db, user, as_user):
        hospital = make_hospital(db)
        test = make_anatomical_pathology_test(
            db, category="Molecular", system_code=None, name=f"EGFR {uuid.uuid4().hex[:6]}"
        )
        created = as_user(user("register")).post("/molecular-cases", json={
            "patient_id": make_patient(db).id, "ap_test_id": test.id,
            "hospital_id": hospital.id, "hn": "HN1",
        })
        assert created.status_code == 201, created.text
        clinician = user("clinician")
        db.get(User, clinician.id).hospitals = [hospital]
        db.commit()
        return created.json()["id"], as_user(user("pathologist")), as_user(clinician)

    @staticmethod
    def _report(client, case_id, text="<p>NOT DETECTED</p>"):
        return client.post(f"/molecular-cases/{case_id}/finalize", json={"result_text": text})

    def test_nothing_about_it_can_be_changed(self, db, setup):
        case_id, path, clinician = setup
        assert path.patch(f"/molecular-cases/{case_id}", json={"hn": "HN2"}).status_code == 200
        reported = self._report(path, case_id)
        assert reported.status_code == 200, reported.text
        other = make_patient(db, name="Somebody Else")

        for change in (
            {"result_text": "<p>DETECTED</p>"}, {"patient_id": other.id}, {"hn": "HN9"},
        ):
            r = path.patch(f"/molecular-cases/{case_id}", json=change)
            assert r.status_code == 423, r.text
        assert self._report(path, case_id, "<p>DETECTED</p>").status_code == 423

        seen = next(c for c in clinician.get("/molecular-cases").json() if c["id"] == case_id)
        assert seen["result_text"] == "<p>NOT DETECTED</p>"
        assert (seen["hn"], seen["reported_at"]) == ("HN2", reported.json()["reported_at"])

    def test_cancelling_it_takes_it_back(self, setup):
        case_id, path, clinician = setup
        self._report(path, case_id)
        assert clinician.get(f"/molecular-cases/{case_id}/result-pdf").status_code == 200

        cancelled = path.post(f"/molecular-cases/{case_id}/cancel", json={"cancel_reason": "x"})

        assert cancelled.status_code == 200, cancelled.text
        assert clinician.get(f"/molecular-cases/{case_id}/result-pdf").status_code == 403
        assert path.get(f"/molecular-cases/{case_id}/result-pdf").status_code == 200
        assert self._report(path, case_id).status_code == 423

    def test_changes_are_in_the_audit_log(self, db, setup):
        case_id, path, _ = setup
        path.patch(f"/molecular-cases/{case_id}", json={"result_text": "<p>First</p>"})
        self._report(path, case_id, "<p>Second</p>")

        rows = (
            db.query(AuditLog)
            .filter_by(resource_type="MolecularCase", resource_id=case_id, action="UPDATE")
            .order_by(AuditLog.id)
            .all()
        )

        assert rows[0].new_values == {"result_text": "<p>First</p>"}
        assert rows[-1].old_values["result_text"] == "<p>First</p>"
        assert rows[-1].new_values["status"] == "reported"
        assert all(r.user_id for r in rows)
