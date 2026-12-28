"""A result counts as out once a report is published, not when it is signed.

``report_at`` was stamped at the signature, stayed when an approver or QC sent
the report back, and moved with every addendum: blocks and specimens of a case
nobody had a result for could be thrown away, and an addendum months later made
an on-time case a late one.
"""

import uuid
from datetime import timedelta

import pytest
from fastapi import HTTPException

from app.crud.gyne_cyto_report import complete_gyne_review
from app.crud.gyne_report_crud import process_gyne_report_approval
from app.crud.nongyne_cyto_report import process_nongyne_report_approval
from app.crud.report_crud import process_report_approval
from app.crud.specimen_disposal_batch import create_batch
from app.crud.surgical_report import finalize_and_snapshot_orchestrator
from app.models.surgical_report import ReportStatus, SurgicalReport
from app.schemas.report_approval import ReportApproveRequest
from app.utils.disposal_guard import assert_cases_done
from app.utils.report_release import not_out_yet
from app.utils.time import local_now

from tests.conftest import _make_user
from tests.factories import (
    build_bulk_save_payload,
    make_bare_case,
    make_bare_gyne_case,
    make_bare_nongyne_case,
    make_pending_gyne_report,
    make_pending_nongyne_report,
    make_signable_case,
    make_system_setting,
)


def _pending_surgical_report(db, registrar_id, pathologist_id):
    make_system_setting(db, require_all_pathologists_sign=False, enable_approve_system=True)
    case, specimen = make_signable_case(db, registrar_id=registrar_id)
    report = finalize_and_snapshot_orchestrator(
        db, case.id, build_bulk_save_payload(case.id, specimen.id, pathologist_id), pathologist_id
    )
    db.refresh(case)
    return case, report


KINDS = {
    "surgical": (_pending_surgical_report, process_report_approval),
    "gyne": (make_pending_gyne_report, process_gyne_report_approval),
    "nongyne": (make_pending_nongyne_report, process_nongyne_report_approval),
}


@pytest.fixture
def approver(db):
    return _make_user(db, f"release_{uuid.uuid4().hex[:6]}", "PathPass1!", ["pathologist", "senior_pathologist"])[0]


@pytest.fixture
def people(admin_user, pathologist_user):
    return admin_user[0].id, pathologist_user[0].id


def _refused(db, case):
    with pytest.raises(HTTPException) as exc:
        assert_cases_done(db, [case])
    assert exc.value.status_code == 400
    assert case.accession_no in exc.value.detail


@pytest.mark.parametrize("kind", ["surgical", "nongyne"])
def test_tissue_is_kept_until_the_report_is_approved(db, people, approver, kind):
    make, process = KINDS[kind]
    case, report = make(db, *people)
    assert case.report_at is not None  # stamped at the signature
    _refused(db, case)

    process(db, report.id, approver, ReportApproveRequest(action="REJECT", comment="fix"))
    db.refresh(case)
    assert case.report_at is None
    _refused(db, case)

    # As left by a version that kept the time of the signature.
    case.report_at = local_now() - timedelta(days=400)
    db.commit()
    _refused(db, case)

    report.status = "published"
    db.commit()
    assert_cases_done(db, [case])


def test_a_gyne_case_waits_for_qc(db, people):
    case, _report = make_pending_gyne_report(db, *people)
    _refused(db, case)

    complete_gyne_review(db, case.id, people[1], review_result="disagree", review_note="look again")
    db.refresh(case)
    assert case.report_at is None
    _refused(db, case)


def test_a_sent_back_addendum_leaves_the_first_report_out(db, people, approver):
    registrar_id, _ = people
    case, report = _pending_surgical_report(db, *people)
    process_report_approval(db, report.id, approver, ReportApproveRequest(action="APPROVE"))
    first_out = report.published_at
    addendum = SurgicalReport(
        case_id=case.id, hospital_id=case.hospital_id, accession_no=case.accession_no,
        status=ReportStatus.PENDING_APPROVAL, version_no=2,
    )
    db.add(addendum)
    case.report_at = local_now()
    db.commit()

    process_report_approval(db, addendum.id, approver, ReportApproveRequest(action="REJECT", comment="fix"))

    db.refresh(case)
    assert case.report_at == first_out
    assert_cases_done(db, [case])


def test_a_case_reported_outside_the_system_has_only_its_report_at(db, people):
    cases = [make(db, registrar_id=people[0]) for make in (make_bare_case, make_bare_gyne_case, make_bare_nongyne_case)]
    assert {case_id for _model, case_id in not_out_yet(db, cases)} == {c.id for c in cases}
    for case in cases:
        case.report_at = local_now()
    db.commit()
    assert not_out_yet(db, cases) == set()


def test_specimens_of_a_sent_back_case_get_no_disposal_list(db, people, approver):
    case, _report = _pending_surgical_report(db, *people)
    case.report_at = local_now() - timedelta(days=400)
    case.specimen_storage_status = "Stored"
    db.commit()

    with pytest.raises(HTTPException) as exc:
        create_batch(
            db, case_ids=[case.id], disposer_id=people[0], verifier_id=people[1],
            approver_id=approver.id, printed_by_id=people[0],
        )
    assert "ยังไม่ได้รายงานผล" in exc.value.detail


TAT_URL = {
    "surgical": "/surgical-cases/tat-stats",
    "gyne": "/gyne-cytology/tat-stats",
    "nongyne": "/nongyne-cytology/tat-stats",
}
STATISTICS_URL = {
    "surgical": "/surgical-reports/statistics",
    "gyne": "/gyne-cytology/statistics",
    "nongyne": "/nongyne-cytology/statistics",
}


@pytest.mark.parametrize("kind", KINDS)
def test_turnaround_ends_with_the_first_report_out(db, admin_client, people, kind):
    # A year of its own: the endpoints for cytology can't be scoped otherwise.
    received = local_now().replace(year=2019, month=3, day=4, hour=9)
    case, report = KINDS[kind][0](db, *people)
    case.registered_at = received
    case.pathologist_id = people[1]
    case.report_at = received + timedelta(days=60)
    db.commit()
    window = {"date_from": "2019-01-01", "date_to": "2019-12-31"}

    stats = admin_client.get(TAT_URL[kind], params=window).json()
    assert stats["total_reported"] == 0  # signed, but nobody has it yet

    report.status = "published"
    report.published_at = received + timedelta(days=2)
    # An addendum two months later, and a correction still being approved.
    for version, status, days in ((2, "published", 60), (3, "pending", None)):
        db.add(type(report)(
            case_id=case.id, hospital_id=case.hospital_id, accession_no=case.accession_no,
            status=status, version_no=version,
            published_at=received + timedelta(days=days) if days else None,
        ))
    db.commit()
    try:
        stats = admin_client.get(TAT_URL[kind], params=window).json()
        assert (stats["total_reported"], stats["avg_tat_days"], stats["on_time_pct"]) == (1, 2.0, 100.0)

        res = admin_client.get(STATISTICS_URL[kind], params={"start_date": "2019-01-01", "end_date": "2019-12-31"})
        assert res.status_code == 200, res.text
        assert [d["tt_days"] for d in res.json()["tt_distribution"]] == ["2"]
    finally:
        case.registered_at = local_now()
        db.commit()


def test_the_list_behind_a_turnaround_bar_shows_the_first_report(db, admin_client, people):
    received = local_now().replace(year=2018, month=3, day=5, hour=9)
    case, report = _pending_surgical_report(db, *people)
    case.registered_at = received
    case.report_at = received + timedelta(days=60)
    report.status = "published"
    report.published_at = received + timedelta(days=2)
    db.commit()
    window = {"date_from": "2018-01-01", "date_to": "2018-12-31"}

    rows = admin_client.get("/surgical-cases/tat-cases", params={**window, "bucket": "lt3"}).json()

    assert [(r["accession_no"], r["report_at"]) for r in rows] == [
        (case.accession_no, report.published_at.isoformat())
    ]
    assert admin_client.get("/surgical-cases/tat-cases", params={**window, "bucket": "gt10"}).json() == []
