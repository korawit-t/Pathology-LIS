"""Gross text saved over a newer one.

The Gross page and the report page both hold the gross text of a case for as
long as they are open. Each used to send all of it back on every save (the
Gross page every minute), so a page left open undid what a colleague had
written since. A save now names the text it started from, and is refused when
another one is on record.
"""

import pytest

from app.crud import surgical_report
from app.models.surgical_report import SurgicalReport
from app.models.surgical_specimen import SurgicalSpecimen
from tests.factories import (
    build_bulk_save_payload,
    clear_system_settings,
    make_signable_case,
    make_system_setting,
)

OLD = "<p>1 cm nodule</p>"
THEIRS = "<p>3 cm nodule, margin inked</p>"
MINE = "<p>1 cm nodule, tan</p>"

ROUTES = ["/gross", "/gross/draft", ""]


@pytest.fixture(autouse=True)
def _isolate_system_settings(db):
    yield
    db.rollback()
    clear_system_settings(db)


@pytest.fixture
def case(db, admin_user):
    surgical_case, specimen = make_signable_case(db, registrar_id=admin_user[0].id)
    specimen.gross_description = OLD
    db.commit()
    return surgical_case, specimen


def on_record(db, specimen_id):
    db.expire_all()
    return db.get(SurgicalSpecimen, specimen_id).gross_description


@pytest.mark.parametrize("route", ROUTES)
class TestGrossPage:
    def _patch(self, client, specimen, route, **body):
        return client.patch(f"/surgical-specimens/{specimen.id}{route}", json=body)

    def test_the_text_it_started_from_is_replaced(self, db, pathologist_client, case, route):
        _, specimen = case
        r = self._patch(
            pathologist_client, specimen, route,
            gross_description=MINE, base_gross_description=OLD,
        )
        assert r.status_code == 200, r.text
        assert on_record(db, specimen.id) == MINE

    def test_a_newer_text_is_not_replaced(self, db, pathologist_client, case, route):
        _, specimen = case
        specimen.gross_description = THEIRS
        db.commit()

        r = self._patch(
            pathologist_client, specimen, route,
            gross_description=MINE, base_gross_description=OLD,
        )
        assert r.status_code == 412, r.text
        assert "newer gross text" in r.json()["detail"]
        assert on_record(db, specimen.id) == THEIRS

    def test_a_first_text_somebody_else_wrote_is_not_replaced(
        self, db, pathologist_client, case, route
    ):
        _, specimen = case
        r = self._patch(
            pathologist_client, specimen, route,
            gross_description=MINE, base_gross_description="",
        )
        assert r.status_code == 412, r.text
        assert on_record(db, specimen.id) == OLD

    def test_an_empty_specimen_counts_as_no_text(self, db, pathologist_client, case, route):
        _, specimen = case
        specimen.gross_description = None
        db.commit()
        r = self._patch(
            pathologist_client, specimen, route,
            gross_description=MINE, base_gross_description="",
        )
        assert r.status_code == 200, r.text
        assert on_record(db, specimen.id) == MINE

    def test_sending_the_same_text_twice_is_fine(self, db, pathologist_client, case, route):
        """The answer to the first one got lost."""
        _, specimen = case
        body = {"gross_description": MINE, "base_gross_description": OLD}
        assert self._patch(pathologist_client, specimen, route, **body).status_code == 200
        assert self._patch(pathologist_client, specimen, route, **body).status_code == 200

    def test_a_page_that_names_no_text_is_not_checked(self, db, pathologist_client, case, route):
        _, specimen = case
        r = self._patch(pathologist_client, specimen, route, gross_description=MINE)
        assert r.status_code == 200, r.text
        assert on_record(db, specimen.id) == MINE

    def test_the_submitted_switch_alone_leaves_the_text(self, db, pathologist_client, case, route):
        _, specimen = case
        r = self._patch(pathologist_client, specimen, route, is_entirely_submitted=True)
        assert r.status_code == 200, r.text
        assert on_record(db, specimen.id) == OLD


class TestReportPage:
    def _body(self, case, user, **overrides):
        surgical_case, specimen = case
        return build_bulk_save_payload(
            surgical_case.id, specimen.id, user.id, **overrides
        ).model_dump(mode="json")

    def _save(self, client, body):
        return client.post("/surgical-diagnoses/bulk-save-draft", json=body)

    def _sign(self, client, case, body):
        return client.post(f"/surgical-reports/{case[0].id}/finalize-snapshot", json=body)

    def _they_write(self, db, case):
        case[1].gross_description = THEIRS
        db.commit()

    def test_a_draft_that_edits_no_gross_text_leaves_theirs(
        self, db, pathologist_client, pathologist_user, case
    ):
        _, specimen = case
        self._they_write(db, case)
        body = self._body(case, pathologist_user[0], base_gross_descriptions={specimen.id: OLD})

        r = self._save(pathologist_client, body)
        assert r.status_code == 200, r.text
        assert on_record(db, specimen.id) == THEIRS

    def test_a_draft_does_not_replace_newer_gross_text(
        self, db, pathologist_client, pathologist_user, case
    ):
        _, specimen = case
        self._they_write(db, case)
        body = self._body(
            case, pathologist_user[0],
            gross_descriptions={specimen.id: MINE},
            base_gross_descriptions={specimen.id: OLD},
        )

        r = self._save(pathologist_client, body)
        assert r.status_code == 412, r.text
        assert on_record(db, specimen.id) == THEIRS

    def test_an_edit_of_the_text_on_record_is_saved(
        self, db, pathologist_client, pathologist_user, case
    ):
        _, specimen = case
        body = self._body(
            case, pathologist_user[0],
            gross_descriptions={specimen.id: MINE},
            base_gross_descriptions={specimen.id: OLD},
        )
        assert self._save(pathologist_client, body).status_code == 200
        assert on_record(db, specimen.id) == MINE

    def test_nobody_signs_gross_text_they_have_not_seen(
        self, db, pathologist_client, pathologist_user, case
    ):
        make_system_setting(db)
        surgical_case, specimen = case
        self._they_write(db, case)
        body = self._body(case, pathologist_user[0], base_gross_descriptions={specimen.id: OLD})

        r = self._sign(pathologist_client, case, body)
        assert r.status_code == 412, r.text
        db.expire_all()
        assert db.query(SurgicalReport).filter_by(case_id=surgical_case.id).count() == 0

    def test_text_written_between_the_save_and_the_signature_is_not_signed(
        self, db, pathologist_client, pathologist_user, case, monkeypatch
    ):
        make_system_setting(db)
        surgical_case, specimen = case
        save = surgical_report.bulk_save_draft_orchestrator

        def save_then_they_write(session, *args):
            result = save(session, *args)
            session.query(SurgicalSpecimen).filter_by(id=specimen.id).update(
                {"gross_description": THEIRS}
            )
            session.commit()
            return result

        monkeypatch.setattr(surgical_report, "bulk_save_draft_orchestrator", save_then_they_write)
        body = self._body(case, pathologist_user[0], base_gross_descriptions={specimen.id: OLD})

        r = self._sign(pathologist_client, case, body)
        assert r.status_code == 412, r.text
        db.expire_all()
        signed = db.query(SurgicalReport).filter_by(case_id=surgical_case.id, status="published")
        assert signed.count() == 0

    def test_sign_out_with_the_text_on_record(self, db, pathologist_client, pathologist_user, case):
        make_system_setting(db)
        _, specimen = case
        body = self._body(
            case, pathologist_user[0],
            gross_descriptions={specimen.id: MINE},
            base_gross_descriptions={specimen.id: OLD},
        )
        r = self._sign(pathologist_client, case, body)
        assert r.status_code == 200, r.text
        assert on_record(db, specimen.id) == MINE

    def test_a_page_that_names_no_text_is_not_checked(
        self, db, pathologist_client, pathologist_user, case
    ):
        _, specimen = case
        self._they_write(db, case)
        body = self._body(case, pathologist_user[0], gross_descriptions={specimen.id: MINE})
        body.pop("base_gross_descriptions", None)
        assert self._save(pathologist_client, body).status_code == 200
        assert on_record(db, specimen.id) == MINE
