"""One entry per non-gyne case until it is signed out.

Two people with the case open before anything was saved each created an entry
of their own. The page and the report show the newest, so the screener's text
and signature went out of sight behind the second one, and both printed.
"""

import threading
import uuid

import pytest
from fastapi.testclient import TestClient

from app.crud.nongyne_cyto_report import publish_nongyne_report
from app.models.nongyne_diagnosis import NongyneDiagnosis
from main import app
from tests.conftest import _login, _make_user
from tests.factories import make_bare_nongyne_case, make_system_setting

PWD = "FirstDraft1!"


@pytest.fixture
def people(db):
    """A screener and a pathologist, each in a browser of their own."""
    clients = []

    def sign_in(role):
        user, pwd = _make_user(db, f"fd_{uuid.uuid4().hex[:10]}", PWD, [role])
        client = TestClient(app)
        clients.append(client)
        return user, _login(client, user.username, pwd)

    yield sign_in("cytotechnologist"), sign_in("pathologist")
    for client in clients:
        client.close()


@pytest.fixture
def case(db, people):
    make_system_setting(db)
    return make_bare_nongyne_case(db, registrar_id=people[0][0].id)


def _create(client, case, text, **fields):
    return client.post(
        "/nongyne-diagnosis", json={"case_id": case.id, "diagnosis": text, **fields}
    )


def _texts(db, case):
    db.expire_all()
    rows = db.query(NongyneDiagnosis).filter_by(case_id=case.id).order_by(NongyneDiagnosis.id)
    return [row.diagnosis for row in rows]


def test_the_screeners_entry_is_not_replaced_by_a_page_opened_earlier(db, people, case):
    (screener, cyto), (_, path) = people
    signed = [{"user_id": screener.id, "role": "cytotechnologist", "signed_at": "2026-12-27T09:00:00"}]
    first = _create(cyto, case, "Atypical cells", signers=signed)
    assert first.status_code == 200, first.text

    second = _create(path, case, "Negative for malignant cells")

    assert second.status_code == 409, second.text
    assert "already has a diagnosis" in second.json()["detail"]
    assert "Reload the page" in second.json()["detail"]
    entries = path.get(f"/nongyne-diagnosis/case/{case.id}").json()
    assert [(e["diagnosis"], e["signers"]) for e in entries] == [("Atypical cells", signed)]


def test_a_blank_form_does_not_become_the_result(db, people, case):
    """What the page sent when the entry on record could not be read."""
    (_, cyto), (_, path) = people
    _create(cyto, case, "Atypical cells")

    r = path.post("/nongyne-diagnosis", json={"case_id": case.id})

    assert r.status_code == 409, r.text
    assert _texts(db, case) == ["Atypical cells"]


def test_both_write_to_the_one_entry_after_that(db, people, case):
    (_, cyto), (_, path) = people
    entry = _create(cyto, case, "Atypical cells").json()

    r = path.put(f"/nongyne-diagnosis/{entry['id']}", json={"diagnosis": "Adenocarcinoma"})

    assert r.status_code == 200, r.text
    assert _texts(db, case) == ["Adenocarcinoma"]


def test_two_first_saves_at_the_same_moment_one_wins(db, people, case):
    (_, cyto), (_, path) = people
    start, codes = threading.Barrier(2), {}

    def save(client, text):
        start.wait()
        codes[text] = _create(client, case, text).status_code

    threads = [threading.Thread(target=save, args=x) for x in ((cyto, "A"), (path, "B"))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)

    assert sorted(codes.values()) == [200, 409]
    assert _texts(db, case) == [next(t for t, c in codes.items() if c == 200)]


def test_a_deleted_draft_can_be_started_again(db, people, case, admin_client):
    (_, cyto), _ = people
    entry = _create(cyto, case, "Wrong case").json()
    assert admin_client.delete(f"/nongyne-diagnosis/{entry['id']}").status_code in (200, 204)

    assert _create(cyto, case, "Benign").status_code == 200
    assert _texts(db, case) == ["Benign"]


class TestSignedOut:
    @pytest.fixture
    def signed_out(self, db, people, case):
        (_, cyto), (pathologist, _) = people
        entry = _create(cyto, case, "Benign").json()
        signers = [{"user_id": pathologist.id, "role": "primary", "signed_at": "2026-12-27T10:00:00"}]
        row = db.get(NongyneDiagnosis, entry["id"])
        row.status, row.signers = "signed", signers
        db.commit()
        publish_nongyne_report(db, case.id, signers=signers, current_user_id=pathologist.id)
        db.refresh(case)
        assert case.status == "published"
        return case

    def test_a_new_report_can_still_be_started(self, db, people, signed_out):
        _, (_, path) = people

        r = _create(
            path, signed_out, "Metastatic carcinoma",
            entry_type="Addendum", diagnosis_order=2, revision_reason="Cell block came back",
        )

        assert r.status_code == 200, r.text
        assert _texts(db, signed_out) == ["Benign", "Metastatic carcinoma"]

    def test_a_page_opened_before_any_of_it_does_not_start_one(self, db, people, signed_out):
        """It still thinks it is writing the first report."""
        (_, cyto), _ = people

        r = _create(cyto, signed_out, "Unsatisfactory")

        assert r.status_code == 409, r.text
        assert "already has a diagnosis" in r.json()["detail"]
        assert _texts(db, signed_out) == ["Benign"]
