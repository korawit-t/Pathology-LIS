"""An issued cytology report prints what it was signed out with.

The case stays editable after sign-out (any lab account may PATCH it), and the
gyne PDF used to read the specimen type, collection site and both dates from
the case each time it was opened, the non-gyne PDF the two dates and, when it
was issued without one, the department. Editing the case changed a report the
clinician already had, with no new version."""

import importlib.util
import uuid
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import text

from app.crud.gyne_cyto_report import (
    build_gyne_export_payload,
    complete_gyne_review,
    prepare_gyne_report_pdf_data,
    publish_gyne_report,
)
from app.crud.gyne_diagnosis import create_initial_diagnosis
from app.crud.nongyne_cyto_report import (
    get_nongyne_snapshot_pdf_data,
    prepare_nongyne_report_pdf_data,
    publish_nongyne_report,
)
from app.crud.nongyne_diagnosis import create_nongyne_diagnosis
from app.models.gyne_cyto_report import GyneReportStatus
from app.models.organization import Department
from app.schemas.gyne_diagnosis import GyneDiagnosisCreate
from app.schemas.nongyne_diagnosis import NongyneDiagnosisCreate
from app.utils.time import local_now

from tests.conftest import _login, _make_user
from tests.factories import make_bare_gyne_case, make_bare_nongyne_case, make_system_setting

ISSUED = {
    "specimen_type": "Conventional",
    "collection_site": "Cervical/Endocervical",
    "collect_at": datetime(2026, 12, 1, 9, 0),
}
EDITED = {
    "specimen_type": "ThinPrep",
    "collection_site": "Vaginal vault",
    "collect_at": datetime(2026, 11, 2, 8, 30),
}


@pytest.fixture(autouse=True)
def _no_approval_step(db):
    make_system_setting(db)


def _set(db, case, values):
    for field, value in values.items():
        setattr(case, field, value)
    db.commit()


def _issue_gyne(db, registrar, pathologist, diagnosis_signers=True):
    case = make_bare_gyne_case(db, registrar_id=registrar.id)
    _set(db, case, ISSUED)
    signers = [{"user_id": pathologist.id, "role": "primary", "signed_at": local_now()}]
    create_initial_diagnosis(
        db,
        GyneDiagnosisCreate(case_id=case.id, signers=signers if diagnosis_signers else []),
        actor_id=pathologist.id,
    )
    report = publish_gyne_report(db, case.id, signers=signers, current_user_id=pathologist.id)
    assert report.status == GyneReportStatus.PUBLISHED
    return case, report


def _issue_nongyne(db, registrar, pathologist):
    case = make_bare_nongyne_case(db, registrar_id=registrar.id)
    _set(db, case, ISSUED)
    create_nongyne_diagnosis(db, NongyneDiagnosisCreate(case_id=case.id, diagnosis="Negative"))
    report = publish_nongyne_report(
        db, case.id, signers=[{"user_id": pathologist.id, "role": "primary"}], current_user_id=pathologist.id
    )
    return case, report


def _printed(data):
    return {field: data[field] for field in ISSUED}


class TestEditingTheCaseAfterSignOut:
    @pytest.mark.parametrize("kind", ["gyne", "nongyne"])
    def test_the_issued_pdf_does_not_follow(self, db, client, admin_user, pathologist_user, kind):
        """Through the API, from an account with no say in the report."""
        issue = _issue_gyne if kind == "gyne" else _issue_nongyne
        case, report = issue(db, admin_user[0], pathologist_user[0])
        registered_at = case.registered_at
        user, password = _make_user(db, f"immuno_{uuid.uuid4().hex[:10]}", "ImmunoPass1!", ["immuno"])
        _login(client, user.username, password)

        payload = {**EDITED, "collect_at": EDITED["collect_at"].isoformat()}
        assert client.patch(f"/{kind}-cytology/{case.id}", json=payload).status_code == 200
        db.expire_all()
        assert case.collection_site == EDITED["collection_site"]  # the edit itself is allowed
        _set(db, case, {"registered_at": datetime(2020, 1, 1)})

        if kind == "gyne":
            data = prepare_gyne_report_pdf_data(db, case.id, report_id=report.id)
        else:
            data = get_nongyne_snapshot_pdf_data(db, report)

        assert _printed(data) == ISSUED
        assert data["registered_at"] == registered_at

    def test_a_value_left_blank_stays_blank(self, db, admin_user, pathologist_user):
        case = make_bare_nongyne_case(db, registrar_id=admin_user[0].id)
        create_nongyne_diagnosis(db, NongyneDiagnosisCreate(case_id=case.id, diagnosis="Negative"))
        report = publish_nongyne_report(
            db, case.id,
            signers=[{"user_id": pathologist_user[0].id, "role": "primary"}],
            current_user_id=pathologist_user[0].id,
        )
        department = Department(name=f"Dept {uuid.uuid4().hex[:10]}")
        db.add(department)
        db.flush()
        _set(db, case, {"department_id": department.id, "collect_at": EDITED["collect_at"]})

        data = get_nongyne_snapshot_pdf_data(db, report)

        assert data["department_name"] is None
        assert data["collect_at"] is None

    def test_a_revision_prints_the_corrected_case(self, db, admin_user, pathologist_user):
        """How a mistake on an issued report is put right: the first version
        stays as it went out, the next one carries the correction."""
        pathologist = pathologist_user[0]
        case, first = _issue_gyne(db, admin_user[0], pathologist)
        _set(db, case, EDITED)
        second = publish_gyne_report(
            db, case.id,
            signers=[{"user_id": pathologist.id, "role": "primary"}],
            current_user_id=pathologist.id,
        )

        assert second.version_no == first.version_no + 1
        assert _printed(prepare_gyne_report_pdf_data(db, case.id, report_id=second.id)) == EDITED
        assert _printed(prepare_gyne_report_pdf_data(db, case.id, report_id=first.id)) == ISSUED

    def test_a_preview_still_shows_the_case(self, db, admin_user, pathologist_user):
        gyne, _ = _issue_gyne(db, admin_user[0], pathologist_user[0])
        nongyne, _ = _issue_nongyne(db, admin_user[0], pathologist_user[0])
        _set(db, gyne, EDITED)
        _set(db, nongyne, EDITED)

        gyne_data = prepare_gyne_report_pdf_data(db, gyne.id, is_preview=True)
        nongyne_data = prepare_nongyne_report_pdf_data(db, nongyne.id)

        assert _printed(gyne_data) == EDITED
        assert _printed(nongyne_data) == EDITED
        assert gyne_data["registered_at"] == gyne.registered_at
        assert nongyne_data["registered_at"] == nongyne.registered_at


class TestGyneSignerNames:
    """A diagnosis saved without signers gave the report no signers_snapshot,
    and its PDF then took the names from the accounts each time."""

    def _rename(self, db, user):
        name = user.report_name or user.full_name
        user.full_name = user.report_name = "Somebody Else, MD"
        db.commit()
        return name

    def test_names_are_kept_when_published_directly(self, db, admin_user, pathologist_user):
        case, report = _issue_gyne(db, admin_user[0], pathologist_user[0], diagnosis_signers=False)
        issued_as = self._rename(db, pathologist_user[0])

        (signer,) = prepare_gyne_report_pdf_data(db, case.id, report_id=report.id)["signers"]

        assert (signer["report_name"] or signer["full_name"]) == issued_as
        assert signer["role"] == "primary"
        assert signer["signed_at"]

    def test_names_are_kept_when_released_by_the_qc_review(self, db, admin_user, two_pathologists):
        screener, reviewer = two_pathologists
        case = make_bare_gyne_case(db, registrar_id=admin_user[0].id)
        create_initial_diagnosis(db, GyneDiagnosisCreate(case_id=case.id, signers=[]), actor_id=screener.id)
        report = publish_gyne_report(
            db, case.id,
            signers=[
                {"user_id": screener.id, "role": "cytotechnologist", "signed_at": local_now()},
                {"user_id": reviewer.id, "role": "primary"},
            ],
            current_user_id=None,
            is_abnormal=True,
        )
        assert report.status == GyneReportStatus.PENDING_APPROVAL
        assert not report.signers_snapshot  # still open: signers may be added

        complete_gyne_review(db, case.id, reviewer.id, review_result="agree")
        db.refresh(report)
        names = [self._rename(db, user) for user in two_pathologists]

        signers = prepare_gyne_report_pdf_data(db, case.id, report_id=report.id)["signers"]
        assert [s["report_name"] or s["full_name"] for s in signers] == names
        assert all(s["signed_at"] for s in signers)
        assert [s["user_id"] for s in build_gyne_export_payload(report)["signers"]] == [screener.id, reviewer.id]


def _migration():
    path = next(Path(__file__).resolve().parents[1].glob("alembic/versions/df36c9ff35f5_*.py"))
    spec = importlib.util.spec_from_file_location("freeze_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestReportsIssuedBeforeTheColumns:
    def _as_before(self, db, *reports):
        for report in reports:
            report.collect_at = report.registered_at = None
        db.commit()

    def _run(self, db):
        for statement in _migration().BACKFILL:
            db.execute(text(statement))
        db.commit()
        db.expire_all()

    def test_they_take_what_the_case_says_and_keep_it(self, db, admin_user, pathologist_user):
        department = Department(name=f"Dept {uuid.uuid4().hex[:10]}")
        db.add(department)
        db.flush()
        gyne, gyne_report = _issue_gyne(db, admin_user[0], pathologist_user[0])
        nongyne, nongyne_report = _issue_nongyne(db, admin_user[0], pathologist_user[0])
        _set(db, nongyne, {"department_id": department.id})
        gyne_report.specimen_type = gyne_report.collection_site = None
        self._as_before(db, gyne_report, nongyne_report)

        self._run(db)
        for case in (gyne, nongyne):
            _set(db, case, EDITED)
        self._run(db)  # running the manual SQL a second time overwrites nothing

        assert _printed(prepare_gyne_report_pdf_data(db, gyne.id, report_id=gyne_report.id)) == ISSUED
        data = get_nongyne_snapshot_pdf_data(db, nongyne_report)
        assert _printed(data) == ISSUED
        assert data["department_name"] == department.name
        assert gyne_report.registered_at == gyne.registered_at
        assert nongyne_report.registered_at == nongyne.registered_at

    def test_signer_names_are_filled_only_where_none_were_kept(self, db, admin_user, pathologist_user):
        pathologist = pathologist_user[0]
        name = pathologist.full_name
        case, kept_none = _issue_gyne(db, admin_user[0], pathologist)
        _, kept_some = _issue_gyne(db, admin_user[0], pathologist)
        signed_at = prepare_gyne_report_pdf_data(db, case.id, report_id=kept_none.id)["signers"][0]["signed_at"]
        kept_none.signers_snapshot = []
        kept_some.signers_snapshot = [{"full_name": "As issued", "role": "primary"}]
        self._as_before(db, kept_none, kept_some)

        self._run(db)

        assert kept_none.signers_snapshot == [{
            "user_id": pathologist.id,
            "full_name": name,
            "report_name": pathologist.report_name,
            "role": "primary",
            "signed_at": signed_at,
        }]
        assert kept_some.signers_snapshot == [{"full_name": "As issued", "role": "primary"}]

    def test_the_manual_sql_is_the_same_backfill(self):
        path = next(Path(__file__).resolve().parents[1].glob("alembic/versions/df36c9ff35f5_manual.sql"))
        manual = " ".join(path.read_text(encoding="utf-8").split())
        for statement in _migration().BACKFILL:
            assert " ".join(statement.split()) in manual
