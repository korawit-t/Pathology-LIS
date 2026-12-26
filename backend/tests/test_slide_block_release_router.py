"""Router-level tests for app/routers/slide_block_release.py. The crud
layer (app/crud/slide_block_release.py) already has thorough coverage in
test_slide_block_release.py (release-no sequencing, verify-accession guard,
delete's recompute-remaining-flags logic) — this is auth/wiring/the
form-pdf endpoint only.

Creating and cancelling a release take the roles that see the page
(CAN_RELEASE_SLIDE_BLOCK); reading is open to every lab account."""

import uuid

import pytest

from app.models.audit_log import AuditLog
from app.models.slide_block_release import SlideBlockRelease
from tests.conftest import _login, _make_user
from tests.factories import (
    make_bare_gyne_case,
    make_bare_nongyne_case,
    make_signable_case,
    make_system_setting,
)


def _reported_case(db, registrar_id):
    case, _ = make_signable_case(db, registrar_id=registrar_id)
    case.is_reported = True
    db.commit()
    return case


def _payload(case_id, case_type="SURGICAL", release_type="SLIDE"):
    return {
        "case_id": case_id,
        "case_type": case_type,
        "release_type": release_type,
        "recipient_name": "Dr. Somchai",
    }


def _client_as(db, client, *roles):
    user, password = _make_user(db, f"rel_{uuid.uuid4().hex[:10]}", "ReleasePass1!", list(roles))
    return _login(client, user.username, password), user


class TestAuth:
    def test_requires_authentication(self, client):
        assert client.get("/slide-block-releases").status_code == 401

    @pytest.mark.parametrize("role", ["admin", "lab_manager", "gross", "histo", "cytotechnologist"])
    def test_roles_of_the_release_page_can_create_list_and_cancel(self, db, client, admin_user, role):
        case = _reported_case(db, admin_user[0].id)
        lab, _ = _client_as(db, client, role)

        created = lab.post("/slide-block-releases", json=_payload(case.id))
        assert created.status_code == 201

        r = lab.get("/slide-block-releases")
        assert r.status_code == 200
        assert any(item["id"] == created.json()["id"] for item in r.json()["items"])
        assert lab.delete(f"/slide-block-releases/{created.json()['id']}").status_code == 204

    @pytest.mark.parametrize("role", ["register", "immuno", "pathologist", "clinician", "hospital"])
    def test_other_roles_can_neither_create_nor_cancel(self, db, client, admin_user, role):
        registrar, _ = admin_user
        case = _reported_case(db, registrar.id)
        existing = SlideBlockRelease(
            release_no=f"T-{uuid.uuid4().hex[:12]}",
            case_id=case.id,
            case_type="SURGICAL",
            release_type="SLIDE",
            recipient_name="Dr. Somchai",
            released_by_id=registrar.id,
        )
        db.add(existing)
        db.commit()
        other, _ = _client_as(db, client, role)

        assert other.post("/slide-block-releases", json=_payload(case.id)).status_code == 403
        assert other.delete(f"/slide-block-releases/{existing.id}").status_code == 403
        assert db.query(SlideBlockRelease).filter_by(case_id=case.id, case_type="SURGICAL").count() == 1


class TestOnlyAReportedCaseIsReleased:
    """The rule used to be checked on the accession lookup alone, so a request
    straight to the save released anything, including a case that isn't there."""

    FACTORIES = {
        "SURGICAL": lambda db, registrar_id: make_signable_case(db, registrar_id=registrar_id)[0],
        "GYNE_CYTO": make_bare_gyne_case,
        "NONGYNE_CYTO": make_bare_nongyne_case,
    }

    def _refused(self, db, client, case, case_type, status_code):
        r = client.post("/slide-block-releases", json=_payload(case.id, case_type))
        assert r.status_code == status_code, r.text
        # ... and the lookup says the same thing.
        lookup = client.get(f"/slide-block-releases/verify/{case.accession_no}")
        assert (lookup.status_code, lookup.json()) == (status_code, r.json())
        assert db.query(SlideBlockRelease).filter_by(case_id=case.id, case_type=case_type).count() == 0
        db.refresh(case)
        assert not case.is_slide_released

    @pytest.mark.parametrize("case_type", FACTORIES)
    def test_not_reported_yet(self, db, staff_client, admin_user, case_type):
        case = self.FACTORIES[case_type](db, registrar_id=admin_user[0].id)
        self._refused(db, staff_client, case, case_type, 400)

    @pytest.mark.parametrize("case_type", FACTORIES)
    def test_cancelled_after_it_was_reported(self, db, staff_client, admin_user, case_type):
        case = self.FACTORIES[case_type](db, registrar_id=admin_user[0].id)
        case.is_reported = True
        case.is_cancelled = True
        case.status = "cancelled"
        db.commit()
        self._refused(db, staff_client, case, case_type, 423)

    def test_no_such_case(self, db, staff_client):
        assert staff_client.post("/slide-block-releases", json=_payload(999_999_999)).status_code == 404
        assert db.query(SlideBlockRelease).filter_by(case_id=999_999_999).count() == 0


class TestCancelledReleaseLeavesATrace:
    def test_the_audit_log_says_what_was_released_and_who_cancelled(self, db, client, admin_user):
        case = _reported_case(db, admin_user[0].id)
        lab, user = _client_as(db, client, "histo")
        created = lab.post("/slide-block-releases", json=_payload(case.id, release_type="BOTH")).json()

        assert lab.delete(f"/slide-block-releases/{created['id']}").status_code == 204

        entries = (
            db.query(AuditLog)
            .filter(AuditLog.resource_type == "SlideBlockRelease", AuditLog.resource_id == created["id"])
            .order_by(AuditLog.id)
            .all()
        )
        assert [(e.action, e.user_id) for e in entries] == [("CREATE", user.id), ("DELETE", user.id)]
        kept = entries[-1].old_values
        assert kept["release_no"] == created["release_no"]
        assert kept["case_id"] == case.id
        assert (kept["release_type"], kept["recipient_name"]) == ("BOTH", "Dr. Somchai")


class TestVerifyAccession:
    def test_not_yet_reported_raises_400(self, db, pathologist_client, admin_user):
        registrar, _ = admin_user
        case, _ = make_signable_case(db, registrar_id=registrar.id)

        r = pathologist_client.get(f"/slide-block-releases/verify/{case.accession_no}")

        assert r.status_code == 400

    def test_missing_accession_returns_404(self, pathologist_client):
        r = pathologist_client.get("/slide-block-releases/verify/NONEXISTENT-123")
        assert r.status_code == 404


class TestDeleteAndPdf:
    def test_delete_missing_returns_404(self, staff_client):
        assert staff_client.delete("/slide-block-releases/999999").status_code == 404

    def test_delete_existing(self, db, staff_client, admin_user):
        registrar, _ = admin_user
        case = _reported_case(db, registrar.id)
        created = staff_client.post(
            "/slide-block-releases",
            json={
                "case_id": case.id,
                "case_type": "SURGICAL",
                "release_type": "SLIDE",
                "recipient_name": "Dr. Somchai",
            },
        ).json()

        r = staff_client.delete(f"/slide-block-releases/{created['id']}")

        assert r.status_code == 204

    def test_form_pdf_generates_real_pdf_bytes(self, db, staff_client, admin_user):
        registrar, _ = admin_user
        case = _reported_case(db, registrar.id)
        make_system_setting(db)
        created = staff_client.post(
            "/slide-block-releases",
            json={
                "case_id": case.id,
                "case_type": "SURGICAL",
                "release_type": "SLIDE",
                "recipient_name": "Dr. Somchai",
            },
        ).json()

        r = staff_client.get(f"/slide-block-releases/{created['id']}/form-pdf")

        assert r.status_code == 200
        assert r.headers["content-type"] == "application/pdf"
        assert r.content[:4] == b"%PDF"

    @pytest.mark.parametrize(
        "case_type,factory",
        [
            ("GYNE_CYTO", make_bare_gyne_case),
            ("NONGYNE_CYTO", make_bare_nongyne_case),
        ],
    )
    def test_form_pdf_generates_for_cytology_cases(
        self, db, staff_client, admin_user, case_type, factory
    ):
        """The cytology branch of build_release_form_data used to blow up on a
        string-named loader option (SQLAlchemy 2.x rejects those), so every
        cyto release printed as a 500."""
        registrar, _ = admin_user
        case = factory(db, registrar_id=registrar.id)
        case.is_reported = True
        db.commit()
        make_system_setting(db)
        created = staff_client.post(
            "/slide-block-releases",
            json={
                "case_id": case.id,
                "case_type": case_type,
                "release_type": "SLIDE",
                "recipient_name": "Dr. Somchai",
            },
        ).json()

        r = staff_client.get(f"/slide-block-releases/{created['id']}/form-pdf")

        assert r.status_code == 200
        assert r.content[:4] == b"%PDF"
