"""A report after the first one (an addendum) on a signed-out non-gyne case.

Saved and left unsigned, it came back on the next visit as the case's result on
the locked view, and "Add New Report" started a second one beside it. Every
entry was printed, signed or not, so the next sign-out issued the abandoned
draft's text too. The reason the screen requires for an addendum was never
saved at all.
"""

from datetime import timedelta

import pytest

from app.crud.nongyne_cyto_report import prepare_nongyne_report_data, publish_nongyne_report
from app.crud.nongyne_diagnosis import create_nongyne_diagnosis
from app.models.nongyne_cyto_report import NongyneCytoReport
from app.models.nongyne_diagnosis import NongyneDiagnosis
from app.schemas.nongyne_diagnosis import NongyneDiagnosisCreate
from app.utils.time import local_now
from tests.factories import make_bare_nongyne_case, make_system_setting

SIGNED_AT = "2026-12-01T10:00:00"


@pytest.fixture
def signer(pathologist_user):
    return pathologist_user[0]


@pytest.fixture
def case(db, admin_user, signer):
    """Signed out once, with "First" on record."""
    make_system_setting(db)
    case = make_bare_nongyne_case(db, registrar_id=admin_user[0].id)
    _sign_out(db, case, signer, create_nongyne_diagnosis(
        db, NongyneDiagnosisCreate(case_id=case.id, diagnosis="First")
    ))
    return case


def _sign_out(db, case, signer, entry):
    signers = [{"user_id": signer.id, "role": "primary", "signed_at": SIGNED_AT}]
    entry.status, entry.signers = "signed", signers
    db.commit()
    publish_nongyne_report(db, case.id, signers=signers, current_user_id=signer.id)
    db.refresh(case)
    assert case.status == "published"


def _addendum(client, case, text="Second", order=2):
    return client.post("/nongyne-diagnosis", json={
        "case_id": case.id, "diagnosis": text, "diagnosis_order": order,
        "entry_type": "Addendum", "revision_reason": "Cell block came back",
    })


def _entries(client, case):
    return {e["diagnosis"]: e for e in client.get(f"/nongyne-diagnosis/case/{case.id}").json()}


def _printed(db, case):
    return prepare_nongyne_report_data(db, case.id)["diagnosis"]


class TestTheReason:
    def test_it_is_saved_on_the_first_save_and_the_later_ones(self, db, case, pathologist_client):
        entry = _addendum(pathologist_client, case).json()
        assert entry["revision_reason"] == "Cell block came back"

        r = pathologist_client.put(f"/nongyne-diagnosis/{entry['id']}", json={"revision_reason": "Typo"})
        assert r.json()["revision_reason"] == "Typo"

    def test_it_comes_back_with_the_entry(self, db, case, pathologist_client):
        """An addendum's heading carries no reason (as surgical), so this is
        where it is read: the history and the continued draft."""
        _addendum(pathologist_client, case)
        assert _entries(pathologist_client, case)["Second"]["revision_reason"] == "Cell block came back"


class TestOneOpenAddendum:
    def test_the_page_is_told_which_entry_is_open(self, db, case, signer, pathologist_client):
        entry = _addendum(pathologist_client, case).json()

        listed = _entries(pathologist_client, case)
        assert listed["Second"]["is_open_addendum"] is True
        assert listed["First"]["is_open_addendum"] is False

        _sign_out(db, case, signer, db.get(NongyneDiagnosis, entry["id"]))
        assert not any(e["is_open_addendum"] for e in _entries(pathologist_client, case).values())

    def test_nothing_is_open_before_the_first_sign_out(self, db, admin_user, pathologist_client):
        draft = make_bare_nongyne_case(db, registrar_id=admin_user[0].id)
        create_nongyne_diagnosis(db, NongyneDiagnosisCreate(case_id=draft.id, diagnosis="Draft"))
        assert _entries(pathologist_client, draft)["Draft"]["is_open_addendum"] is False

    def test_a_second_one_is_refused_until_the_first_goes_out(self, db, case, signer, pathologist_client):
        first = _addendum(pathologist_client, case).json()

        r = _addendum(pathologist_client, case, "Third", order=3)
        assert r.status_code == 409
        assert "continue" in r.json()["detail"]

        revised = pathologist_client.post(
            f"/nongyne-diagnosis/{first['id']}/revise",
            json={"diagnosis": "Third", "revision_reason": "Again", "entry_type": "Addendum"},
        )
        assert revised.status_code == 409

        _sign_out(db, case, signer, db.get(NongyneDiagnosis, first["id"]))
        assert _addendum(pathologist_client, case, "Third", order=3).status_code == 200


class TestWhatIsPrinted:
    def _abandoned(self, db, case):
        """Left behind before this fix: nothing stops it any more."""
        db.add(NongyneDiagnosis(
            case_id=case.id, diagnosis="Abandoned", status="draft",
            entry_type="Addendum", diagnosis_order=2,
        ))
        db.commit()

    def test_an_abandoned_draft_is_left_out(self, db, case, signer):
        self._abandoned(db, case)
        newer = NongyneDiagnosis(
            case_id=case.id, diagnosis="Third", status="draft", entry_type="Addendum", diagnosis_order=3,
        )
        db.add(newer)
        db.commit()

        assert "Abandoned" not in _printed(db, case)  # preview
        _sign_out(db, case, signer, newer)
        issued = (
            db.query(NongyneCytoReport).filter(NongyneCytoReport.case_id == case.id)
            .order_by(NongyneCytoReport.id.desc()).first()
        )
        assert "Third" in issued.diagnosis and "First" in issued.diagnosis
        assert "Abandoned" not in issued.diagnosis

    def test_one_that_was_already_printed_stays(self, db, case):
        """A report already issued with it is reproduced as it was."""
        self._abandoned(db, case)
        db.query(NongyneCytoReport).filter(NongyneCytoReport.case_id == case.id).update(
            {"published_at": local_now() + timedelta(minutes=1)}
        )
        db.commit()
        assert "Abandoned" in _printed(db, case)

    def test_the_open_one_is_in_its_own_preview(self, db, case, pathologist_client):
        _addendum(pathologist_client, case)
        printed = _printed(db, case)
        assert "Second" in printed and "First" in printed
