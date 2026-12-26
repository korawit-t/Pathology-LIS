"""What a tab left open may still do.

- Its text does not go over a newer draft of the same surgical case.
- After somebody else signs in in another tab of the same browser, nothing it
  sends is taken as theirs.
"""

import threading
import uuid

import pytest
from fastapi.testclient import TestClient

from app.dependencies.auth import PAGE_USER_HEADER, SESSION_USER_CHANGED_HEADER
from app.models.surgical_diagnosis import SurgicalDiagnosis
from app.schemas.surgical_bulk import DiagnosisEntry
from main import app
from tests.conftest import _login, _make_user
from tests.factories import (
    build_bulk_save_payload,
    clear_system_settings,
    make_signable_case,
    make_system_setting,
)

PWD = "TestPass1!"


@pytest.fixture(autouse=True)
def _settings(db):
    make_system_setting(db)
    yield
    db.rollback()
    clear_system_settings(db)


@pytest.fixture
def people(db):
    def make():
        u = _make_user(db, f"sp_{uuid.uuid4().hex[:10]}", PWD, ["pathologist"])[0]
        return u, _login(TestClient(app), u.username, PWD)

    return make(), make()


class TestNewerDraft:
    @pytest.fixture
    def case(self, db, people):
        return make_signable_case(db, registrar_id=people[0][0].id)

    def _body(self, case, people, text, base):
        surgical_case, specimen = case
        return build_bulk_save_payload(
            surgical_case.id,
            specimen.id,
            people[0][0].id,
            diagnoses={specimen.id: DiagnosisEntry(diagnosis=text)},
            base_diagnosis_id=base,
        ).model_dump(mode="json")

    def _save(self, client, body):
        return client.post("/surgical-diagnoses/bulk-save-draft", json=body)

    def _text(self, db, case):
        db.expire_all()
        return [d.diagnosis for d in db.query(SurgicalDiagnosis).filter_by(case_id=case[0].id)]

    def test_an_old_tab_does_not_overwrite_a_newer_draft(self, db, people, case):
        (_, a), (_, b) = people
        opened = self._save(a, self._body(case, people, "first", 0)).json()["latest_diagnosis_id"]
        newer = self._save(b, self._body(case, people, "newer", opened))
        assert newer.status_code == 200, newer.text

        old = self._save(a, self._body(case, people, "old", opened))

        assert old.status_code == 412, old.text
        assert "newer version" in old.json()["detail"]
        assert self._text(db, case) == ["newer"]

    def test_the_first_draft_of_a_case_counts_too(self, db, people, case):
        (_, a), (_, b) = people
        assert self._save(b, self._body(case, people, "newer", 0)).status_code == 200
        assert self._save(a, self._body(case, people, "old", 0)).status_code == 412
        assert self._text(db, case) == ["newer"]

    def test_an_old_tab_cannot_sign_its_text_out(self, db, people, case):
        (_, a), (_, b) = people
        assert self._save(b, self._body(case, people, "newer", 0)).status_code == 200

        r = a.post(
            f"/surgical-reports/{case[0].id}/finalize-snapshot",
            json=self._body(case, people, "old", 0),
        )

        assert r.status_code == 412, r.text
        assert self._text(db, case) == ["newer"]
        db.refresh(case[0])
        assert case[0].status != "signed out"

    def test_saving_again_and_again_from_one_tab(self, db, people, case):
        (_, a), _ = people
        base = 0
        for text in ("one", "two", "three"):
            r = self._save(a, self._body(case, people, text, base))
            assert r.status_code == 200, r.text
            base = r.json()["latest_diagnosis_id"]
        assert self._text(db, case) == ["three"]
        # The same number the page gets by loading the case again.
        rows = a.get(f"/surgical-diagnoses/case/{case[0].id}").json()
        assert max(row["id"] for row in rows) == base

    def test_a_page_that_sends_no_version_still_saves(self, db, people, case):
        (_, a), (_, b) = people
        self._save(b, self._body(case, people, "newer", 0))
        assert self._save(a, self._body(case, people, "old page", None)).status_code == 200

    def test_two_saves_at_the_same_moment_one_wins(self, db, people, case):
        (_, a), (_, b) = people
        start, codes = threading.Barrier(2), {}

        def save(client, text):
            start.wait()
            codes[text] = self._save(client, self._body(case, people, text, 0)).status_code

        threads = [threading.Thread(target=save, args=x) for x in ((a, "A"), (b, "B"))]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)

        assert sorted(codes.values()) == [200, 412]
        assert self._text(db, case) == [next(t for t, c in codes.items() if c == 200)]


class TestAnotherUserSignedIn:
    def test_the_old_users_page_is_refused(self, people):
        (alpha, _), (beta, browser) = people

        r = browser.get("/users/me", headers={PAGE_USER_HEADER: str(alpha.id)})

        assert r.status_code == 409, r.text
        assert r.headers[SESSION_USER_CHANGED_HEADER] == "1"
        assert "Reload the page" in r.json()["detail"]

    def test_nothing_it_sends_is_written(self, db, people):
        (alpha, _), (beta, browser) = people
        case, specimen = make_signable_case(db, registrar_id=alpha.id)
        body = build_bulk_save_payload(case.id, specimen.id, alpha.id).model_dump(mode="json")

        r = browser.post(
            f"/surgical-reports/{case.id}/finalize-snapshot",
            json=body,
            headers={PAGE_USER_HEADER: str(alpha.id)},
        )

        assert r.status_code == 409, r.text
        assert db.query(SurgicalDiagnosis).filter_by(case_id=case.id).count() == 0

    def test_your_own_page_and_clients_without_the_header_work(self, people):
        _, (beta, browser) = people
        mine = browser.get("/users/me", headers={PAGE_USER_HEADER: str(beta.id)})
        assert mine.status_code == browser.get("/users/me").status_code == 200

    def test_a_browser_may_send_the_header_and_read_the_answer(self, people):
        _, (beta, browser) = people
        origin = "http://localhost:5173"
        ask = browser.options(
            "/users/me",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": PAGE_USER_HEADER.lower(),
            },
        )
        assert ask.status_code == 200, ask.text
        answer = browser.get("/users/me", headers={"Origin": origin})
        assert SESSION_USER_CHANGED_HEADER in answer.headers["access-control-expose-headers"]
