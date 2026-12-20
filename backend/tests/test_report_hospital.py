"""A report follows its case to another hospital (2026-12-20 scan round 10).

The front desk enters the wrong hospital, the case is signed out, then the
hospital is corrected. The archive reads the case, so the right hospital saw
the row; the PDF was checked against the hospital copied onto the report at
issue, so it got a 403 and the wrong hospital could still open the result.
"""

import pytest

from app.utils.report_hospital import report_hospital_id
from app.utils.time import local_now
from tests.factories import make_hospital
from tests.test_unpublished_reports_external import KINDS, _archive_row, _case, _login_as, _report


@pytest.fixture
def corrected(db, admin_user):
    """(kind) -> case and published report, moved from ``wrong`` to ``right``."""

    def make(kind):
        wrong, right = make_hospital(db), make_hospital(db)
        case = _case(db, kind, admin_user[0], wrong)
        report = _report(
            db, kind, case, "PUBLISHED",
            patient_name="Somchai", patient_ln="Jaidee", published_at=local_now(), is_read=False,
        )
        case.hospital_id = right.id
        db.commit()
        db.refresh(report)
        assert report.hospital_id == wrong.id  # the copy made at issue stays
        return case, report, wrong, right

    return make


@pytest.mark.parametrize("kind", KINDS)
class TestOpeningTheReport:
    def test_the_right_hospital_opens_it(self, client, db, corrected, kind):
        case, report, _wrong, right = corrected(kind)
        _login_as(client, db, ["hospital"], right)

        _archive_row(client, kind, case)
        assert client.get(f"{KINDS[kind][3]}/{report.id}/pdf").status_code == 200
        assert client.post(f"{KINDS[kind][3]}/{report.id}/mark-read").status_code == 200

    def test_the_wrong_hospital_no_longer_does(self, client, db, corrected, kind):
        _case_, report, wrong, _right = corrected(kind)
        _login_as(client, db, ["hospital"], wrong)

        assert client.get(f"{KINDS[kind][3]}/{report.id}/pdf").status_code == 403
        assert client.get(f"{KINDS[kind][3]}/{report.id}").status_code == 403
        assert client.post(f"{KINDS[kind][3]}/{report.id}/mark-read").status_code == 403

    def test_a_report_without_a_case_keeps_its_own_hospital(self, db, corrected, kind):
        _case_, report, wrong, _right = corrected(kind)
        report.case_id = None
        db.commit()
        db.refresh(report)

        assert report_hospital_id(report) == wrong.id


class TestHospitalPortalCounts:
    def test_list_and_unread_count_follow_the_case(self, client, db, corrected):
        case, _report_, wrong, right = corrected("surgical")

        def seen_by(hospital):
            _login_as(client, db, ["hospital"], hospital)
            r = client.get("/surgical-cases/hospital-cases", params={"status": "published"})
            assert r.status_code == 200, r.text
            return (
                [i["accession_no"] for i in r.json()["items"]],
                client.get("/surgical-cases/hospital-cases/unread-count").json()["unread"],
            )

        assert seen_by(right) == ([case.accession_no], 1)
        assert seen_by(wrong) == ([], 0)
