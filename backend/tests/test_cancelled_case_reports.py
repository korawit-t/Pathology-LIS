"""What is left of a report once its case is cancelled, and how a report that
isn't released prints (2026-12-20 security scan, round 9).

Cancelling a case leaves its published report row as it was. Every screen and
PDF the referring side has read the report's own status, so a result the lab
had withdrawn went on showing as a normal, valid one. Now a cancelled case
hands that side no report at all and says "cancelled"; lab staff can still
open it, marked CANCELLED on every page.

Gyne and non-gyne reports awaiting approval also printed exactly like released
ones; they carry PREVIEW now, as surgical ones always have.
"""

import fitz
import pytest

from app.crud.nongyne_diagnosis import create_nongyne_diagnosis
from app.schemas.nongyne_diagnosis import NongyneDiagnosisCreate
from app.utils.time import local_now
from tests.test_unpublished_reports_external import (
    KINDS,
    _archive_row,
    _case,
    _login_as,
    _report,
)
from tests.factories import make_hospital

RESULT_FIELDS = {
    "surgical": {"has_malignancy": True},
    "gyne": {"category_1_text": "HSIL", "interpretation": "HSIL, CIN 2", "adequacy_text": "Satisfactory"},
    "nongyne": {"has_malignancy": True},
}
HISTORY = {"gyne": "gyne-cyto-history", "nongyne": "nongyne-cyto-history"}


def _cancel(db, case):
    case.is_cancelled = True
    case.status = "cancelled"
    db.commit()


def _cancelled_published(db, kind, registrar, hospital):
    case = _case(db, kind, registrar, hospital)
    report = _report(db, kind, case, "PUBLISHED", **RESULT_FIELDS[kind])
    _cancel(db, case)
    return case, report


def _pdf_text(response):
    assert response.status_code == 200, response.text
    with fitz.open(stream=response.content, filetype="pdf") as doc:
        return [page.get_text() for page in doc]


@pytest.mark.parametrize("kind", KINDS)
class TestReferringSideGetsNoReportOfACancelledCase:
    def test_archive_says_cancelled_and_carries_no_result(self, client, db, admin_user, kind):
        hospital = make_hospital(db)
        case, report = _cancelled_published(db, kind, admin_user[0], hospital)

        for role in ("clinician", "hospital", "register"):
            _login_as(client, db, [role], hospital)
            row = _archive_row(client, kind, case)

            assert row["status"] == "cancelled"
            assert row["id"] == case.id  # the case, not the report
            assert not any(row.get(field) for field in RESULT_FIELDS[kind])

    def test_report_is_refused_and_says_why(self, client, db, admin_user, kind):
        hospital = make_hospital(db)
        _, report = _cancelled_published(db, kind, admin_user[0], hospital)
        _login_as(client, db, ["clinician"], hospital)

        r = client.get(f"{KINDS[kind][3]}/{report.id}/pdf")

        assert r.status_code == 403
        assert "cancelled" in r.json()["detail"]

    def test_register_reads_it_by_no_other_route(self, client, db, admin_user, kind):
        hospital = make_hospital(db)
        case, report = _cancelled_published(db, kind, admin_user[0], hospital)
        base = KINDS[kind][3]
        _login_as(client, db, ["register"], hospital)

        assert client.get(f"{base}/{report.id}").status_code == 403
        history = client.get(f"{base}/cases/{case.id}").json()
        assert (history["items"] if kind == "surgical" else history) == []
        listed = client.get("/surgical-reports/all" if kind == "surgical" else base, params={"search": case.accession_no})
        assert listed.status_code == 200, listed.text
        assert listed.json()["items"] == []

    def test_unified_search_finds_the_case_without_a_report(self, client, db, admin_user, kind):
        hospital = make_hospital(db)
        case, _ = _cancelled_published(db, kind, admin_user[0], hospital)
        _login_as(client, db, ["clinician"], hospital)

        r = client.get("/surgical-cases/search-public-all", params={"q": case.accession_no})
        rows = [i for i in r.json()["items"] if i["accession_no"] == case.accession_no]

        assert [(i["status"], i["report_id"]) for i in rows] == [("cancelled", None)]

    def test_it_comes_back_if_the_case_is_reinstated(self, client, db, admin_user, kind):
        hospital = make_hospital(db)
        case, report = _cancelled_published(db, kind, admin_user[0], hospital)
        case.is_cancelled = False
        case.status = "published"
        db.commit()
        _login_as(client, db, ["clinician"], hospital)

        row = _archive_row(client, kind, case)
        assert (row["status"], row["id"]) == ("published", report.id)
        assert client.get(f"{KINDS[kind][3]}/{report.id}/pdf").status_code == 200


class TestOtherWaysToACancelledResult:
    def test_latest_surgical_report_is_refused(self, client, db, admin_user):
        hospital = make_hospital(db)
        case, _ = _cancelled_published(db, "surgical", admin_user[0], hospital)
        _login_as(client, db, ["clinician"], hospital)

        assert client.get(f"/surgical-reports/cases/{case.id}/latest/pdf").status_code == 403

    def test_hospital_page_and_unread_badge_leave_it_out(self, client, db, admin_user):
        hospital = make_hospital(db)
        case, _ = _cancelled_published(db, "surgical", admin_user[0], hospital)
        live = _case(db, "surgical", admin_user[0], hospital)
        _report(db, "surgical", live, "PUBLISHED")
        _login_as(client, db, ["hospital"], hospital)

        assert client.get("/surgical-cases/hospital-cases/unread-count").json()["unread"] == 1
        items = client.get("/surgical-cases/hospital-cases").json()["items"]
        by_accession = {i["accession_no"]: i for i in items}
        assert by_accession[case.accession_no]["status"] == "cancelled"
        assert by_accession[live.accession_no]["status"] == "published"

    @pytest.mark.parametrize("kind", HISTORY)
    def test_patient_history_offers_no_report(self, client, db, admin_user, kind):
        hospital = make_hospital(db)
        case, report = _cancelled_published(db, kind, admin_user[0], hospital)

        def entry():
            r = client.get(f"/patients/{case.patient_id}/{HISTORY[kind]}")
            assert r.status_code == 200, r.text
            return next(i for i in r.json() if i["accession_no"] == case.accession_no)

        _login_as(client, db, ["register"], hospital)
        assert entry()["latest_report_id"] is None

        _login_as(client, db, ["pathologist"], hospital)
        assert entry()["latest_report_id"] == report.id

    def test_gyne_outlab_result_is_refused(self, client, db, admin_user, tmp_path, monkeypatch):
        monkeypatch.setattr("app.core.config.settings.UPLOAD_ROOT", str(tmp_path))
        result = tmp_path / "result.pdf"
        with fitz.open() as doc:
            doc.new_page()
            doc.save(result)
        hospital = make_hospital(db)
        case = _case(db, "gyne", admin_user[0], hospital)
        case.is_out_lab = True
        case.out_lab_result_pdf_path = str(result)
        case.outlab_result_approved_at = local_now()
        db.commit()
        _login_as(client, db, ["clinician"], hospital)
        url = f"/gyne-cytology/{case.id}/outlab-test-result"
        assert client.get(url).status_code == 200

        _cancel(db, case)

        assert client.get(url).status_code == 403
        assert _archive_row(client, "gyne", case)["has_outlab_result"] is False

        # Lab staff still open it, with the cover sheet in front marked.
        _login_as(client, db, ["pathologist"], hospital)
        assert "CANCELLED" in _pdf_text(client.get(url))[0]


@pytest.mark.parametrize("kind", KINDS)
class TestMarksOnTheReportPdf:
    def _open(self, client, db, kind, report, hospital):
        _login_as(client, db, ["pathologist"], hospital)
        return _pdf_text(client.get(f"{KINDS[kind][3]}/{report.id}/pdf"))

    def test_lab_staff_copy_of_a_cancelled_case_says_so_on_every_page(self, client, db, admin_user, kind):
        hospital = make_hospital(db)
        _, report = _cancelled_published(db, kind, admin_user[0], hospital)

        assert all("CANCELLED" in page for page in self._open(client, db, kind, report, hospital))

    def test_report_awaiting_approval_is_marked_preview(self, client, db, admin_user, kind):
        hospital = make_hospital(db)
        report = _report(db, kind, _case(db, kind, admin_user[0], hospital), "PENDING_APPROVAL")

        assert all("PREVIEW" in page for page in self._open(client, db, kind, report, hospital))

    def test_released_report_has_neither_mark(self, client, db, admin_user, kind):
        hospital = make_hospital(db)
        report = _report(db, kind, _case(db, kind, admin_user[0], hospital), "PUBLISHED")

        text = "".join(self._open(client, db, kind, report, hospital))
        assert "PREVIEW" not in text
        assert "CANCELLED" not in text


def test_nongyne_diagnosis_entry_prints_as_preview_whatever_its_status(client, db, admin_user):
    """"signed" on the entry is what the last save said, not a released report."""
    hospital = make_hospital(db)
    case = _case(db, "nongyne", admin_user[0], hospital)
    diag = create_nongyne_diagnosis(db, NongyneDiagnosisCreate(case_id=case.id, diagnosis="Test"))
    diag.status = "signed"
    db.commit()
    _login_as(client, db, ["pathologist"], hospital)

    assert all("PREVIEW" in page for page in _pdf_text(client.get(f"/nongyne-diagnosis/{diag.id}/pdf")))
