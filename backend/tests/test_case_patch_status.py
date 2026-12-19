"""Editing a case does not move it through the workflow.

Found in the 2026-12-19 route scan. PATCH on the three case types is open to
every lab role, and wrote whatever status and result flags it was sent: the
front desk could mark a case signed out with no report, cancel one without
CAN_CANCEL_CASE (and with is_cancelled still false), or move a signed case
back, which lifted the image lock.

The registration form also sent is_processed, is_slide_prepped and is_reported
as false on every edit, so correcting a name on a signed-out case took it out
of the statistics and out of slide release.
"""

import uuid

import pytest
from fastapi import HTTPException

from app.models.surgical_report import ReportStatus, SurgicalReport
from app.schemas.surgical_case import SurgicalCaseCreate
from app.utils.case_lock import assert_surgical_case_unlocked
from tests.conftest import _make_user
from tests.factories import (
    make_bare_case,
    make_bare_gyne_case,
    make_bare_nongyne_case,
    make_hospital,
    make_patient,
)

KINDS = {
    "surgical": (make_bare_case, "/surgical-cases", "signed out", "stained"),
    "gyne": (make_bare_gyne_case, "/gyne-cytology", "published", "screened"),
    "nongyne": (make_bare_nongyne_case, "/nongyne-cytology", "published", "screened"),
}


def _login_as(client, db, role):
    user, pwd = _make_user(db, f"u_{uuid.uuid4().hex[:10]}", "TestPass1!", [role])
    client.cookies.clear()
    r = client.post("/auth/login", data={"username": user.username, "password": pwd})
    assert r.status_code == 200, r.text
    return client


def _case(db, kind, admin_user, **fields):
    case = KINDS[kind][0](db, registrar_id=admin_user[0].id, hospital=make_hospital(db))
    for key, value in fields.items():
        setattr(case, key, value)
    db.commit()
    return case


def _reload(db, case):
    db.expire_all()
    db.refresh(case)
    return case


class TestStatusIsNotEditable:
    @pytest.mark.parametrize("role", ["register", "histo", "gross", "pathologist", "lab_manager"])
    @pytest.mark.parametrize("kind", KINDS)
    def test_no_role_signs_out_or_cancels_by_editing(self, client, db, admin_user, kind, role):
        _, url, signed, _ = KINDS[kind]
        _login_as(client, db, role)
        for target in (signed, "cancelled"):
            case = _case(db, kind, admin_user)

            r = client.patch(f"{url}/{case.id}", json={"status": target})

            assert r.status_code == 409, r.text
            assert _reload(db, case).status == "registered"

    @pytest.mark.parametrize("role", ["register", "gross"])
    @pytest.mark.parametrize("kind", KINDS)
    def test_a_signed_case_does_not_move_back(self, client, db, admin_user, kind, role):
        _, url, signed, earlier = KINDS[kind]
        case = _case(db, kind, admin_user, status=signed)
        _login_as(client, db, role)

        assert client.patch(f"{url}/{case.id}", json={"status": earlier}).status_code == 409
        assert _reload(db, case).status == signed

    def test_the_image_lock_of_a_signed_case_holds(self, client, db, admin_user):
        case = _case(db, "surgical", admin_user, status="signed out")
        db.add(SurgicalReport(
            case_id=case.id, hospital_id=case.hospital_id, accession_no=case.accession_no,
            status=ReportStatus.PUBLISHED,
        ))
        db.commit()
        _login_as(client, db, "gross")

        client.patch(f"/surgical-cases/{case.id}", json={"status": "grossed"})

        with pytest.raises(HTTPException) as exc:
            assert_surgical_case_unlocked(db, _reload(db, case))
        assert exc.value.status_code == 423

    @pytest.mark.parametrize("kind", KINDS)
    def test_resending_the_current_status_saves_the_rest(self, client, db, admin_user, kind):
        """Edit forms submit the record they loaded."""
        _, url, signed, _ = KINDS[kind]
        case = _case(db, kind, admin_user, status=signed)
        _login_as(client, db, "register")

        r = client.patch(f"{url}/{case.id}", json={"status": signed, "hn": "HN-FIXED"})

        assert r.status_code == 200, r.text
        assert (_reload(db, case).status, case.hn) == (signed, "HN-FIXED")


class TestGrossingStillMovesTheCase:
    @pytest.mark.parametrize("role", ["gross", "pathologist", "lab_manager", "admin"])
    def test_saving_a_draft_then_confirming(self, client, db, admin_user, role):
        case = _case(db, "surgical", admin_user)
        _login_as(client, db, role)

        r = client.patch(f"/surgical-cases/{case.id}", json={"status": "in progress"})
        assert r.status_code == 200, r.text
        assert _reload(db, case).status == "in progress"

        r = client.patch(f"/surgical-cases/{case.id}", json={"status": "grossed", "is_grossed": True})
        assert r.status_code == 200, r.text
        assert (_reload(db, case).status, case.is_grossed) == ("grossed", True)

    def test_a_processed_case_keeps_its_stage_when_gross_is_edited(self, client, db, admin_user):
        """The screen re-sends the status it just read."""
        case = _case(db, "surgical", admin_user, status="embedded", is_grossed=False)
        _login_as(client, db, "gross")

        r = client.patch(f"/surgical-cases/{case.id}", json={"status": "embedded", "is_grossed": True})

        assert r.status_code == 200, r.text
        assert (_reload(db, case).status, case.is_grossed) == ("embedded", True)

    @pytest.mark.parametrize("role", ["register", "histo"])
    def test_other_roles_do_not(self, client, db, admin_user, role):
        case = _case(db, "surgical", admin_user)
        _login_as(client, db, role)

        assert client.patch(f"/surgical-cases/{case.id}", json={"status": "grossed"}).status_code == 409
        client.patch(f"/surgical-cases/{case.id}", json={"is_grossed": True})
        assert (_reload(db, case).status, case.is_grossed) == ("registered", False)


class TestWorkflowFlags:
    def test_editing_registration_leaves_a_signed_case_reported(self, client, db, admin_user):
        """What a registration form loaded before the upgrade still sends."""
        case = _case(
            db, "surgical", admin_user,
            status="signed out", is_grossed=True, is_processed=True, is_slide_prepped=True, is_reported=True,
        )
        _login_as(client, db, "register")

        r = client.patch(f"/surgical-cases/{case.id}", json={
            "hn": "HN-FIXED", "status": "signed out",
            "is_grossed": False, "is_processed": False, "is_slide_prepped": False, "is_reported": False,
        })

        assert r.status_code == 200, r.text
        _reload(db, case)
        assert case.hn == "HN-FIXED"
        assert (case.is_grossed, case.is_processed, case.is_slide_prepped, case.is_reported) == (True,) * 4

    def test_surgical_result_flags_are_not_editable(self, client, db, admin_user):
        case = _case(db, "surgical", admin_user, has_malignancy=True, has_critical=True)
        _login_as(client, db, "register")

        client.patch(f"/surgical-cases/{case.id}", json={
            "has_malignancy": False, "has_critical": False, "discard_status": True, "is_pending": True,
        })

        _reload(db, case)
        assert (case.has_malignancy, case.has_critical) == (True, True)
        assert not case.discard_status
        assert not case.is_pending

    @pytest.mark.parametrize("flag", ["has_malignancy", "has_critical"])
    def test_nongyne_result_flags_take_a_reporting_role(self, client, db, admin_user, flag):
        case = _case(db, "nongyne", admin_user, **{flag: True})
        url = f"/nongyne-cytology/{case.id}"

        _login_as(client, db, "register")
        assert client.patch(url, json={flag: False}).status_code == 403
        assert client.patch(url, json={flag: True, "hn": "HN-FIXED"}).status_code == 200
        assert getattr(_reload(db, case), flag) is True

        _login_as(client, db, "cytotechnologist")
        assert client.patch(url, json={flag: False}).status_code == 200
        assert getattr(_reload(db, case), flag) is False


class TestRegisteringAndHandingOff:
    @pytest.mark.parametrize("sent,stored", [
        (None, "registered"), ("registered", "registered"), ("formalin_fixing", "formalin_fixing"),
    ])
    def test_a_new_surgical_case_starts_at_registration(self, sent, stored):
        assert SurgicalCaseCreate(patient_id=1, registrar_id=1, status=sent).status == stored

    @pytest.mark.parametrize("sent", ["signed out", "cancelled", "grossed"])
    def test_and_nowhere_later(self, client, db, admin_user, sent):
        patient = make_patient(db)
        _login_as(client, db, "register")

        r = client.post("/surgical-cases", json={
            "patient_id": patient.id, "registrar_id": admin_user[0].id, "hn": "HN1", "status": sent,
        })

        assert r.status_code == 422, r.text

    def test_the_nongyne_hand_off_takes_only_its_own_status(self, client, db, admin_user, pathologist_user):
        case = _case(db, "nongyne", admin_user, status="stained")
        _login_as(client, db, "cytotechnologist")
        url = f"/nongyne-cytology/{case.id}/send-to-pathologist"

        r = client.post(url, json={"pathologist_id": pathologist_user[0].id, "status": "published"})
        assert r.status_code == 422
        assert _reload(db, case).status == "stained"

        r = client.post(url, json={"pathologist_id": pathologist_user[0].id, "status": "slide sent"})
        assert r.status_code == 200, r.text
        assert _reload(db, case).status == "slide sent"
