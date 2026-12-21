"""The referring side sees a surgical / gyne / non-gyne report only once it is
published (2026-12-19 variant hunt after the molecular-draft fix).

The results portal's routes (archive, report PDF, search-public-all) were
scoped to the account's hospitals but not to *when*:

- the PDF routes rendered drafts, reports awaiting approval and cancelled
  reports, so the draft id the archive handed out opened the draft diagnosis;
- the archives showed the newest report of any status, so the hospital portal
  displayed an unreviewed Pap call (Bethesda category, adequacy,
  interpretation) and a malignancy flag still awaiting approval, and hid a
  published v1 behind a revision in progress;
- search-public-all returned the pending reason typed in the draft.

Accounts gated: CLINICIAN_FACING_ROLES (clinician, hospital, register), as on
the out-lab PDF endpoints. Lab staff still preview unpublished reports.

register is internal staff, so InternalStaffOnly let it through to every
other report and diagnosis read as well: the report list, history and by-id
JSON, draft previews, the co-sign worklists, diagnosis entries and
tumor-registry coding. Those now hold back unpublished reports, or refuse
outright where nothing published is served (CAN_READ_UNRELEASED_WORK).
"""

import uuid

import pytest

from app.models.gyne_cyto_report import GyneCytoReport, GyneReportStatus
from app.models.nongyne_cyto_report import NongyneCytoReport, NongyneReportStatus
from app.models.surgical_report import ReportStatus, SurgicalReport
from tests.conftest import _make_user
from tests.factories import (
    make_bare_case,
    make_bare_gyne_case,
    make_bare_nongyne_case,
    make_hospital,
)

KINDS = {
    "surgical": (make_bare_case, SurgicalReport, ReportStatus, "/surgical-reports"),
    "gyne": (make_bare_gyne_case, GyneCytoReport, GyneReportStatus, "/gyne-cyto-reports"),
    "nongyne": (make_bare_nongyne_case, NongyneCytoReport, NongyneReportStatus, "/nongyne-cyto-reports"),
}
UNPUBLISHED = ["DRAFT", "PENDING_APPROVAL", "CANCELLED"]


def _login_as(client, db, roles, hospital):
    user, pwd = _make_user(db, f"u_{uuid.uuid4().hex[:10]}", "TestPass1!", roles)
    user.hospitals = [hospital]
    db.commit()
    client.cookies.clear()
    r = client.post("/auth/login", data={"username": user.username, "password": pwd})
    assert r.status_code == 200, r.text
    return client


def _case(db, kind, registrar, hospital):
    make_case = KINDS[kind][0]
    return make_case(db, registrar_id=registrar.id, hospital=hospital)


def _report(db, kind, case, status, **fields):
    _, model, statuses, _ = KINDS[kind]
    report = model(
        case_id=case.id,
        hospital_id=case.hospital_id,
        accession_no=case.accession_no,
        status=getattr(statuses, status),
        **fields,
    )
    db.add(report)
    db.commit()
    db.refresh(report)
    return report


def _archive_row(client, kind, case):
    r = client.get(f"{KINDS[kind][3]}/archive", params={"search": case.accession_no})
    assert r.status_code == 200, r.text
    rows = [i for i in r.json()["items"] if i["accession_no"] == case.accession_no]
    assert len(rows) == 1, rows
    return rows[0]


class TestReportPdfWaitsForPublishing:
    @pytest.mark.parametrize("kind", KINDS)
    @pytest.mark.parametrize("status", UNPUBLISHED)
    def test_clinician_cannot_open_an_unpublished_report(self, client, db, admin_user, kind, status):
        hospital = make_hospital(db)
        report = _report(db, kind, _case(db, kind, admin_user[0], hospital), status)
        _login_as(client, db, ["clinician"], hospital)

        r = client.get(f"{KINDS[kind][3]}/{report.id}/pdf")

        assert r.status_code == 403, r.text

    @pytest.mark.parametrize("kind", KINDS)
    @pytest.mark.parametrize("role", ["hospital", "register"])
    def test_other_clinician_facing_roles_are_gated_too(self, client, db, admin_user, kind, role):
        hospital = make_hospital(db)
        report = _report(db, kind, _case(db, kind, admin_user[0], hospital), "PENDING_APPROVAL")
        _login_as(client, db, [role], hospital)

        assert client.get(f"{KINDS[kind][3]}/{report.id}/pdf").status_code == 403

    @pytest.mark.parametrize("kind", KINDS)
    def test_clinician_still_opens_a_published_report(self, client, db, admin_user, kind):
        hospital = make_hospital(db)
        report = _report(db, kind, _case(db, kind, admin_user[0], hospital), "PUBLISHED")
        _login_as(client, db, ["clinician"], hospital)

        r = client.get(f"{KINDS[kind][3]}/{report.id}/pdf")

        assert r.status_code == 200, r.text
        assert r.headers["content-type"] == "application/pdf"

    @pytest.mark.parametrize("kind", KINDS)
    def test_lab_staff_still_preview_a_draft(self, client, db, admin_user, kind):
        hospital = make_hospital(db)
        report = _report(db, kind, _case(db, kind, admin_user[0], hospital), "DRAFT")
        _login_as(client, db, ["pathologist"], hospital)

        assert client.get(f"{KINDS[kind][3]}/{report.id}/pdf").status_code == 200


class TestArchiveShowsPublishedResultsOnly:
    def test_unreviewed_pap_call_is_hidden_from_the_hospital(self, client, db, admin_user):
        hospital = make_hospital(db)
        case = _case(db, "gyne", admin_user[0], hospital)
        _report(
            db, "gyne", case, "PENDING_APPROVAL",
            adequacy_text="Satisfactory", category_1_text="HSIL", interpretation="HSIL, CIN 2",
        )

        _login_as(client, db, ["hospital"], hospital)
        row = _archive_row(client, "gyne", case)

        assert row["status"] == "in_progress"
        assert row["id"] == case.id  # not the pending report's id
        assert row["category_1_text"] is None
        assert row["adequacy_text"] is None
        assert row["interpretation"] is None

    def test_register_is_gated_like_the_referring_side(self, client, db, admin_user):
        hospital = make_hospital(db)
        case = _case(db, "gyne", admin_user[0], hospital)
        _report(db, "gyne", case, "DRAFT", category_1_text="LSIL")

        _login_as(client, db, ["register"], hospital)

        assert _archive_row(client, "gyne", case)["category_1_text"] is None

    def test_lab_staff_still_see_the_case_in_progress(self, client, db, admin_user):
        hospital = make_hospital(db)
        case = _case(db, "gyne", admin_user[0], hospital)
        report = _report(db, "gyne", case, "PENDING_APPROVAL", category_1_text="HSIL")

        _login_as(client, db, ["pathologist"], hospital)
        row = _archive_row(client, "gyne", case)

        assert (row["status"], row["id"], row["category_1_text"]) == ("pending", report.id, "HSIL")

    def test_published_report_shows_while_a_revision_is_in_progress(self, client, db, admin_user):
        hospital = make_hospital(db)
        case = _case(db, "surgical", admin_user[0], hospital)
        v1 = _report(db, "surgical", case, "PUBLISHED", version_no=1)
        _report(db, "surgical", case, "DRAFT", version_no=2)

        _login_as(client, db, ["clinician"], hospital)
        row = _archive_row(client, "surgical", case)

        assert (row["status"], row["id"]) == ("published", v1.id)

    def test_surgical_draft_id_is_not_handed_out(self, client, db, admin_user):
        hospital = make_hospital(db)
        case = _case(db, "surgical", admin_user[0], hospital)
        _report(db, "surgical", case, "DRAFT", version_no=1)

        _login_as(client, db, ["clinician"], hospital)
        row = _archive_row(client, "surgical", case)

        assert (row["status"], row["id"]) == ("in_progress", case.id)

    def test_malignancy_flag_awaiting_approval_is_hidden(self, client, db, admin_user):
        hospital = make_hospital(db)
        case = _case(db, "nongyne", admin_user[0], hospital)
        _report(db, "nongyne", case, "PENDING_APPROVAL", has_malignancy=True)

        _login_as(client, db, ["clinician"], hospital)
        row = _archive_row(client, "nongyne", case)

        assert row["status"] == "in_progress"
        assert row["has_malignancy"] is None

    def test_case_without_a_report_is_not_shown_as_negative(self, client, db, admin_user):
        hospital = make_hospital(db)
        case = _case(db, "nongyne", admin_user[0], hospital)

        _login_as(client, db, ["clinician"], hospital)

        assert _archive_row(client, "nongyne", case)["has_malignancy"] is None


class TestSearchPublicAllPendingReason:
    def _search(self, client, case):
        r = client.get("/surgical-cases/search-public-all", params={"q": case.accession_no})
        assert r.status_code == 200, r.text
        rows = [i for i in r.json()["items"] if i["accession_no"] == case.accession_no]
        assert len(rows) == 1, rows
        return rows[0]

    def test_draft_pending_reason_is_not_returned(self, client, db, admin_user):
        hospital = make_hospital(db)
        case = _case(db, "surgical", admin_user[0], hospital)
        case.is_pending = True
        case.pending_reason = "Awaiting IHC, favour lymphoma"
        db.commit()

        _login_as(client, db, ["clinician"], hospital)
        row = self._search(client, case)

        assert (row["is_pending"], row["pending_reason"]) == (False, None)

    def test_published_preliminary_report_still_shows_its_reason(self, client, db, admin_user):
        hospital = make_hospital(db)
        case = _case(db, "surgical", admin_user[0], hospital)
        _report(db, "surgical", case, "PUBLISHED", is_pending=True, pending_reason="IHC to follow")
        case.pending_reason = "edited since, in a draft"
        db.commit()

        _login_as(client, db, ["clinician"], hospital)
        row = self._search(client, case)

        assert (row["is_pending"], row["pending_reason"]) == (True, "IHC to follow")


# Routes that only ever serve work before sign-out. The gate runs before the
# route, so placeholder ids are enough.
UNRELEASED_WORK_ROUTES = [
    ("get", "/surgical-reports/pending-cosign"),
    ("post", "/surgical-reports/cases/1/preview-pdf"),
    ("post", "/surgical-reports/cases/1/preview-data"),
    ("get", "/surgical-diagnoses/specimen/1"),
    ("get", "/surgical-diagnoses/case/1"),
    ("get", "/surgical-diagnoses/patient/1"),
    ("get", "/gyne-cyto-reports/pending-cosign"),
    ("post", "/gyne-cyto-reports/cases/1/preview-data"),
    ("get", "/gyne-cyto-reports/cases/1/preview-pdf"),
    ("get", "/gyne-diagnosis/case/1"),
    ("get", "/gyne-diagnosis/case/1/history"),
    ("get", "/nongyne-cyto-reports/pending-cosign"),
    ("post", "/nongyne-cyto-reports/cases/1/preview-data"),
    ("get", "/nongyne-cyto-reports/cases/1/preview-pdf"),
    ("get", "/nongyne-diagnosis/case/1"),
    ("get", "/nongyne-diagnosis/case/1/preview-pdf"),
    ("get", "/nongyne-diagnosis/1/pdf"),
    ("get", "/tumor-registries/1/suggest-preview"),
    ("post", "/tumor-registries/1/suggest"),
    ("get", "/tumor-registries/1"),
    # Correlations: pathologists' QA records, with diagnosis snapshots taken
    # before sign-out; surgical-context returns each cyto case's current
    # diagnosis, signed out or not.
    ("get", "/cyto-histo-correlations"),
    ("get", "/cyto-histo-correlations/summary"),
    ("get", "/cyto-histo-correlations/summary/cases"),
    ("get", "/cyto-histo-correlations/hsil-discordant?result=agree"),
    ("get", "/cyto-histo-correlations/by-nongyne-case/1"),
    ("get", "/cyto-histo-correlations/by-gyne-case/1"),
    ("get", "/cyto-histo-correlations/surgical-context/1?surgical_accession=S26-1"),
    ("get", "/surgical-case-correlations"),
    ("get", "/surgical-case-correlations/by-case/1"),
]


@pytest.fixture
def tumor_registry_on(db):
    """Switched off, the tumor-registry routes refuse everyone with their own
    403, which would hide whether the gate refused register."""
    from app.crud.system_setting import get_master_settings
    from app.models.system_setting import SystemSetting

    setting = get_master_settings(db)
    created = setting is None
    if created:
        setting = SystemSetting()
        db.add(setting)
    was = setting.tumor_registry_enabled
    setting.tumor_registry_enabled = True
    db.commit()
    yield
    if created:
        db.delete(setting)
    else:
        setting.tumor_registry_enabled = was
    db.commit()


class TestRegisterSeesOnlyReleasedWork:
    @pytest.mark.parametrize("method,url", UNRELEASED_WORK_ROUTES)
    def test_register_is_refused_work_before_sign_out(self, client, db, tumor_registry_on, method, url):
        _login_as(client, db, ["register"], make_hospital(db))

        r = client.request(method.upper(), url, json={} if method == "post" else None)

        assert r.status_code == 403, r.text
        assert r.json()["detail"] == "Access denied."

    def test_lab_staff_still_read_diagnosis_entries(self, client, db, admin_user):
        hospital = make_hospital(db)
        case = _case(db, "surgical", admin_user[0], hospital)
        _login_as(client, db, ["pathologist"], hospital)

        assert client.get(f"/surgical-diagnoses/case/{case.id}").status_code == 200
        assert client.get("/surgical-reports/pending-cosign").status_code == 200
        assert client.get("/cyto-histo-correlations/summary").status_code == 200
        assert client.get(f"/surgical-case-correlations/by-case/{case.id}").status_code == 200

    def test_other_lab_staff_still_read_correlations(self, client, db):
        # The gate is about the front desk, not a new role list: histo kept
        # its Cyto-Histo Correlation tab.
        _login_as(client, db, ["histo"], make_hospital(db))

        assert client.get("/cyto-histo-correlations").status_code == 200

    @pytest.mark.parametrize("kind", KINDS)
    def test_register_cannot_read_an_unpublished_report_by_id(self, client, db, admin_user, kind):
        hospital = make_hospital(db)
        case = _case(db, kind, admin_user[0], hospital)
        draft = _report(db, kind, case, "DRAFT")
        published = _report(db, kind, case, "PUBLISHED")
        _login_as(client, db, ["register"], hospital)

        assert client.get(f"{KINDS[kind][3]}/{draft.id}").status_code == 403
        assert client.get(f"{KINDS[kind][3]}/{published.id}").status_code == 200

    @pytest.mark.parametrize("kind", KINDS)
    def test_case_report_history_lists_only_published_reports_for_register(self, client, db, admin_user, kind):
        # What the accession page's case detail lists, each with a View button.
        hospital = make_hospital(db)
        case = _case(db, kind, admin_user[0], hospital)
        published = _report(db, kind, case, "PUBLISHED", **({"version_no": 1} if kind == "surgical" else {}))
        draft = _report(db, kind, case, "DRAFT", **({"version_no": 2} if kind == "surgical" else {}))

        def history_ids():
            body = client.get(f"{KINDS[kind][3]}/cases/{case.id}").json()
            return {r["id"] for r in (body["items"] if kind == "surgical" else body)}

        _login_as(client, db, ["register"], hospital)
        assert history_ids() == {published.id}

        _login_as(client, db, ["pathologist"], hospital)
        assert history_ids() == {published.id, draft.id}

    @pytest.mark.parametrize("kind", KINDS)
    def test_report_list_gives_register_published_reports_only(self, client, db, admin_user, kind):
        hospital = make_hospital(db)
        _report(db, kind, _case(db, kind, admin_user[0], hospital), "DRAFT")
        _login_as(client, db, ["register"], hospital)

        url = "/surgical-reports/all" if kind == "surgical" else KINDS[kind][3]
        r = client.get(url, params={"status": "draft"})

        assert r.status_code == 200, r.text
        assert {i["status"] for i in r.json()["items"]} <= {"published"}
