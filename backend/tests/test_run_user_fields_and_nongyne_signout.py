"""Found in the 2026-12-26 route scan.

1. GET /gyne-stains/runs and GET /stain-runs/{id} had no response model, so the
   run's operator went out as the whole users row, hashed_password included, to
   any signed-in staff account.
2. "Send to Pathologist" took a published, cancelled or awaiting-approval
   non-gyne case, set it back to "slide sent" and with that opened its signed
   diagnosis for editing.
3. A non-gyne stain run took a case out of pending_approval, with the same
   effect, while the approver still released the text as first signed.
4. Any staff account could replace an approved gyne out-lab PDF, which deleted
   the approved file.
5. A cytotechnologist or lab manager could sign out a non-gyne report.
"""

import os
import uuid

import pytest

import app.core.config
from app.crud.gyne_cyto_stain import create_stain_run as create_gyne_run
from app.crud.nongyne_diagnosis import create_nongyne_diagnosis, get_current_diagnosis
from app.crud.stain_run import create_stain_run as create_surgical_run
from app.models.gyne_cyto_stain import GyneCytologyStain
from app.models.nongyne_cyto_report import NongyneCytoReport
from app.models.nongyne_cyto_stain import NongyneCytologyStain
from app.schemas.nongyne_diagnosis import NongyneDiagnosisCreate
from app.schemas.stain_run import StainRunCreate
from tests.conftest import _make_user
from tests.factories import (
    clear_system_settings,
    make_anatomical_pathology_test,
    make_bare_gyne_case,
    make_bare_nongyne_case,
    make_block,
    make_block_stain,
    make_signable_case,
    make_system_setting,
)

PDF = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n1 0 obj\n<< >>\nendobj\n%%EOF"
PRIVATE_USER_FIELDS = {
    "hashed_password", "email", "mfa_enabled", "failed_login_attempts", "locked_until",
}


@pytest.fixture(autouse=True)
def _restore_settings(db):
    yield
    clear_system_settings(db)


def _account(db, role):
    return _make_user(db, f"s14_{uuid.uuid4().hex[:10]}", "TestPass1!", [role])


def _login_as(client, account):
    user, password = account
    client.cookies.clear()
    r = client.post("/auth/login", data={"username": user.username, "password": password})
    assert r.status_code == 200, r.text
    return client


def _keys(value):
    if isinstance(value, dict):
        return set(value) | {k for v in value.values() for k in _keys(v)}
    if isinstance(value, list):
        return {k for v in value for k in _keys(v)}
    return set()


class TestRunsShowOnlyTheOperatorsName:
    @pytest.mark.parametrize("role", ["financial", "register", "histo"])
    def test_gyne_run_list(self, client, db, admin_user, role):
        operator, _ = _account(db, "admin")
        case = make_bare_gyne_case(db, registrar_id=admin_user[0].id)
        test = make_anatomical_pathology_test(db)
        stain = GyneCytologyStain(case_id=case.id, slide_no=1, test_id=test.id)
        db.add(stain)
        db.commit()
        run = create_gyne_run(db, "ST-1", [stain.id], f"G-{uuid.uuid4().hex[:8]}", operator.id)
        _login_as(client, _account(db, role))

        r = client.get("/gyne-stains/runs", params={"limit": 200})

        assert r.status_code == 200, r.text
        assert not _keys(r.json()) & PRIVATE_USER_FIELDS
        assert set(r.json()) == {"total", "items", "skip", "limit"}
        row = next(i for i in r.json()["items"] if i["id"] == run.id)
        # What the run table and the run page read.
        assert row["operator"] == {
            "id": operator.id, "full_name": operator.full_name, "username": operator.username,
        }
        assert row["run_no"] and row["created_at"] and row["status"] == "completed"
        assert row["stainer_id"] == "ST-1"
        order = row["details"][0]["stain_order"]
        assert row["details"][0]["stain_id"] == stain.id
        assert order["accession_no"] == case.accession_no
        assert order["test"]["name"] == test.name
        assert (order["slide_no"], order["status"], order["is_printed"]) == (1, "stained", False)

    def test_creating_a_gyne_run(self, client, db, admin_user):
        case = make_bare_gyne_case(db, registrar_id=admin_user[0].id)
        stain = GyneCytologyStain(
            case_id=case.id, slide_no=1, test_id=make_anatomical_pathology_test(db).id
        )
        db.add(stain)
        db.commit()
        _login_as(client, _account(db, "histo"))

        r = client.post("/gyne-stains/runs", json={
            "stainer_id": "ST-1", "stain_ids": [stain.id], "run_name": f"G-{uuid.uuid4().hex[:8]}",
        })

        assert r.status_code == 200, r.text
        assert not _keys(r.json()) & PRIVATE_USER_FIELDS

    @pytest.mark.parametrize("role", ["financial", "register", "histo"])
    def test_surgical_run(self, client, db, admin_user, role):
        operator, _ = _account(db, "admin")
        case, specimen = make_signable_case(db, registrar_id=admin_user[0].id)
        block = make_block(db, specimen.id, status="sectioned")
        test = make_anatomical_pathology_test(db)
        stain = make_block_stain(db, block.id, test.id)
        run = create_surgical_run(db, StainRunCreate(stain_ids=[stain.id]), operator.id)
        _login_as(client, _account(db, role))

        for r in (
            client.get(f"/stain-runs/{run.id}"),
            client.patch(f"/stain-runs/{run.id}/status", params={"status": "completed"}),
        ):
            assert r.status_code == 200, r.text
            assert not _keys(r.json()) & PRIVATE_USER_FIELDS

        body = client.get(f"/stain-runs/{run.id}").json()
        info = body["run_info"]
        assert info["operator"]["full_name"] == operator.full_name
        assert info["run_no"] == run.run_no and info["completed_at"]
        order = info["details"][0]["stain_order"]
        assert order["accession_no"] == case.accession_no
        assert order["block_code"] == block.block_code
        assert order["test"]["name"] == test.name
        assert [s["id"] for s in body["stains"]] == [stain.id]


def _nongyne_with_diagnosis(db, admin_user, text="<p>Negative</p>", **fields):
    case = make_bare_nongyne_case(db, registrar_id=admin_user[0].id)
    create_nongyne_diagnosis(db, NongyneDiagnosisCreate(case_id=case.id, diagnosis=text))
    for key, value in fields.items():
        setattr(case, key, value)
    db.commit()
    return case


def _publish(client, case, pathologist):
    return client.post(f"/nongyne-cyto-reports/{case.id}/publish", json={
        "signers": [{"user_id": pathologist.id, "role": "primary", "signed_at": "2026-12-20T09:00:00"}],
    })


def _hand_off(client, case, pathologist):
    return client.post(f"/nongyne-cytology/{case.id}/send-to-pathologist", json={
        "pathologist_id": pathologist.id, "status": "slide sent", "signers": [],
    })


class TestSignedNongyneCaseStaysClosed:
    @pytest.mark.parametrize("approval,expected", [(False, "published"), (True, "pending_approval")])
    def test_hand_off_does_not_reopen_it(self, client, db, admin_user, approval, expected):
        make_system_setting(db, enable_non_gyne_approve_system=approval)
        pathologist = _account(db, "pathologist")
        other, _ = _account(db, "pathologist")
        case = _nongyne_with_diagnosis(db, admin_user)
        assert _publish(_login_as(client, pathologist), case, pathologist[0]).status_code == 200
        diagnosis = get_current_diagnosis(db, case.id)
        db.refresh(case)
        assert case.status == expected
        before = (case.pathologist_id, list(diagnosis.signers))
        _login_as(client, _account(db, "cytotechnologist"))

        r = _hand_off(client, case, other)

        assert r.status_code == 423, r.text
        assert case.accession_no in r.json()["detail"]
        db.expire_all()
        diagnosis = get_current_diagnosis(db, case.id)
        assert case.status == expected
        assert (case.pathologist_id, list(diagnosis.signers)) == before
        r = client.put(f"/nongyne-diagnosis/{diagnosis.id}", json={"diagnosis": "<p>Changed</p>"})
        assert r.status_code == 423

    def test_a_cancelled_case_is_not_handed_off(self, client, db, admin_user):
        case = _nongyne_with_diagnosis(db, admin_user, status="cancelled", is_cancelled=True)
        pathologist, _ = _account(db, "pathologist")
        _login_as(client, _account(db, "cytotechnologist"))

        assert _hand_off(client, case, pathologist).status_code == 423
        db.expire_all()
        assert case.status == "cancelled"

    @pytest.mark.parametrize("status", ["registered", "stained", "slide sent", "screened"])
    def test_an_open_case_still_goes_to_the_pathologist(self, client, db, admin_user, status):
        case = _nongyne_with_diagnosis(db, admin_user, status=status)
        pathologist, _ = _account(db, "pathologist")
        _login_as(client, _account(db, "cytotechnologist"))

        r = _hand_off(client, case, pathologist)

        assert r.status_code == 200, r.text
        db.expire_all()
        assert (case.status, case.pathologist_id) == ("slide sent", pathologist.id)
        assert case.is_screened and case.screened_at

    @pytest.mark.parametrize("before,after", [
        ("pending_approval", "pending_approval"), ("published", "published"), ("registered", "stained"),
    ])
    def test_a_stain_run_leaves_it_with_the_approver(self, client, db, admin_user, before, after):
        case = _nongyne_with_diagnosis(db, admin_user, status=before)
        stain = NongyneCytologyStain(
            case_id=case.id, slide_no=1, test_id=make_anatomical_pathology_test(db).id
        )
        db.add(stain)
        db.commit()
        _login_as(client, _account(db, "histo"))

        r = client.post("/nongyne-stains/runs", json={
            "stainer_id": "ST-1", "stain_ids": [stain.id], "run_name": f"N-{uuid.uuid4().hex[:8]}",
        })

        assert r.status_code == 200, r.text
        db.expire_all()
        assert (case.status, stain.status) == (after, "stained")


class TestOnlyAPathologistSignsOutNongyne:
    @pytest.mark.parametrize("role", ["cytotechnologist", "lab_manager"])
    def test_other_roles_are_refused(self, client, db, admin_user, role):
        case = _nongyne_with_diagnosis(db, admin_user)
        pathologist, _ = _account(db, "pathologist")
        _login_as(client, _account(db, role))

        r = _publish(client, case, pathologist)

        assert r.status_code == 403, r.text
        db.expire_all()
        assert case.status == "registered"
        assert db.query(NongyneCytoReport).filter_by(case_id=case.id).count() == 0
        # Writing the draft stays theirs.
        diagnosis = get_current_diagnosis(db, case.id)
        r = client.put(f"/nongyne-diagnosis/{diagnosis.id}", json={"diagnosis": "<p>Atypical</p>"})
        assert r.status_code == 200, r.text

    @pytest.mark.parametrize("role", ["pathologist", "senior_pathologist"])
    def test_pathologists_sign_out(self, client, db, admin_user, role):
        case = _nongyne_with_diagnosis(db, admin_user)
        signer = _account(db, role)

        assert _publish(_login_as(client, signer), case, signer[0]).status_code == 200


class TestApprovedGyneOutlabResult:
    @pytest.fixture(autouse=True)
    def _uploads(self, tmp_path, monkeypatch):
        monkeypatch.setattr(app.core.config.settings, "UPLOAD_ROOT", str(tmp_path))

    @pytest.fixture
    def case(self, db, admin_user):
        case = make_bare_gyne_case(db, registrar_id=admin_user[0].id)
        case.is_out_lab = True
        db.commit()
        return case

    @staticmethod
    def _upload(client, case, content=PDF):
        return client.post(
            f"/gyne-cytology/{case.id}/outlab-test-result",
            files={"file": ("result.pdf", content, "application/pdf")},
        )

    def _approved(self, client, db, case):
        _login_as(client, _account(db, "pathologist"))
        assert self._upload(client, case).status_code == 200
        r = client.post(f"/gyne-cytology/{case.id}/outlab-test-result/approve")
        assert r.status_code == 200, r.text
        db.refresh(case)
        assert os.path.exists(case.out_lab_result_pdf_path)
        return case.out_lab_result_pdf_path

    @pytest.mark.parametrize("role", ["financial", "histo", "immuno", "clinician"])
    def test_uploading_takes_a_role_that_files_outlab_results(self, client, db, case, role):
        _login_as(client, _account(db, role))

        assert self._upload(client, case).status_code == 403
        db.refresh(case)
        assert case.out_lab_result_pdf_path is None

    @pytest.mark.parametrize("role", ["register", "cytotechnologist", "lab_manager"])
    def test_the_queue_page_roles_replace_it_only_until_it_is_approved(self, client, db, case, role):
        account = _account(db, role)
        _login_as(client, account)
        assert self._upload(client, case).status_code == 200
        assert self._upload(client, case, PDF + b"2").status_code == 200
        approved = self._approved(client, db, case)
        approved_at = case.outlab_result_approved_at
        _login_as(client, account)

        r = self._upload(client, case, PDF + b"3")

        assert r.status_code == 403
        assert "approved" in r.json()["detail"]
        db.refresh(case)
        assert (case.out_lab_result_pdf_path, case.outlab_result_approved_at) == (approved, approved_at)
        assert os.path.exists(approved)

    def test_a_pathologist_replaces_an_approved_one_and_it_needs_approval_again(self, client, db, case):
        approved = self._approved(client, db, case)

        assert self._upload(client, case, PDF + b"2").status_code == 200

        db.refresh(case)
        assert case.outlab_result_approved_at is None
        assert case.out_lab_result_pdf_path != approved
        assert os.path.exists(case.out_lab_result_pdf_path) and not os.path.exists(approved)

    def test_a_cancelled_case_keeps_its_result(self, client, db, case):
        approved = self._approved(client, db, case)
        case.is_cancelled = True
        case.status = "cancelled"
        db.commit()

        assert self._upload(client, case, PDF + b"2").status_code == 400
        assert os.path.exists(approved)

    def test_a_failed_save_keeps_the_previous_result(self, client, db, case, monkeypatch):
        from app.utils import storage_paths

        _login_as(client, _account(db, "register"))
        assert self._upload(client, case).status_code == 200
        db.refresh(case)
        before = case.out_lab_result_pdf_path

        def _full_disk(*args, **kwargs):
            raise OSError("No space left on device")

        monkeypatch.setattr(storage_paths, "save", _full_disk)

        assert self._upload(client, case, PDF + b"2").status_code == 500
        db.refresh(case)
        assert case.out_lab_result_pdf_path == before and os.path.exists(before)
