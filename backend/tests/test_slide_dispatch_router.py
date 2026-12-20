"""Router-level tests for app/routers/slide_dispatch.py. The crud layer
(app/crud/slide_dispatch.py) already has thorough coverage in
test_slide_dispatch.py (dispatch-no sequencing, verify-accession guard,
bulk create/delete lifecycle) — this is auth/wiring only.

Reading is any internal user; creating and deleting a dispatch run is the
Slide Dispatch page's roles (CAN_DISPATCH_SLIDES). REGRESSION TEST for a real fix: read_dispatches used to not even
require that much (no current_user param, and no router-level
dependencies=[] either) — reachable with zero login. Fixed by adding
`dependencies=[Depends(get_current_user)]` at the router level, matching
its 3 siblings in this file."""

import uuid

import pytest

from tests.conftest import _make_user
from tests.factories import make_signable_case, make_bare_case, make_block, make_block_stain


def _log_in(client, db, role):
    user, password = _make_user(db, f"u_{uuid.uuid4().hex[:10]}", "TestPass1!", [role])
    r = client.post("/auth/login", data={"username": user.username, "password": password})
    assert r.status_code == 200, r.text
    return user


class TestAuth:
    def test_bulk_create_requires_authentication(self, client):
        r = client.post("/slide-dispatches/bulk", json={"items": [], "pathologist_id": 1})
        assert r.status_code == 401

    def test_read_dispatches_requires_authentication(self, client):
        assert client.get("/slide-dispatches").status_code == 401


    @pytest.mark.parametrize("role", ["register", "pathologist", "gross"])
    def test_only_the_dispatch_page_roles_write(self, db, client, role):
        user = _log_in(client, db, role)

        payload = {"items": [], "pathologist_id": user.id}
        assert client.post("/slide-dispatches/bulk", json=payload).status_code == 403
        assert client.delete("/slide-dispatches/999999").status_code == 403
        assert client.get("/slide-dispatches").status_code == 200

    def test_histo_dispatches(self, db, client, admin_user, pathologist_user):
        case = make_bare_case(db, registrar_id=admin_user[0].id)
        _log_in(client, db, "histo")

        r = client.post(
            "/slide-dispatches/bulk",
            json={
                "items": [{"case_id": case.id, "case_type": "SURGICAL"}],
                "pathologist_id": pathologist_user[0].id,
            },
        )
        assert r.status_code == 200
        assert client.delete(f"/slide-dispatches/{r.json()['id']}").status_code == 204


class TestVerifyAccession:
    def test_not_yet_stained_raises_400(self, db, pathologist_client, admin_user):
        registrar, _ = admin_user
        case, _ = make_signable_case(db, registrar_id=registrar.id)

        r = pathologist_client.get(f"/slide-dispatches/verify/{case.accession_no}")

        assert r.status_code == 400

    def test_stained_case_passes(self, db, pathologist_client, admin_user):
        registrar, _ = admin_user
        case, _ = make_signable_case(db, registrar_id=registrar.id)
        case.status = "stained"
        db.commit()

        r = pathologist_client.get(f"/slide-dispatches/verify/{case.accession_no}")

        assert r.status_code == 200


class TestBulkCreateAndDelete:
    def test_bulk_create_and_list(self, db, admin_client, admin_user, pathologist_user):
        registrar, _ = admin_user
        pathologist, _ = pathologist_user
        case = make_bare_case(db, registrar_id=registrar.id)

        created = admin_client.post(
            "/slide-dispatches/bulk",
            json={
                "items": [{"case_id": case.id, "case_type": "surgical"}],
                "pathologist_id": pathologist.id,
            },
        )
        assert created.status_code == 200
        assert created.json()["total_cases"] == 1

        r = admin_client.get("/slide-dispatches")
        assert r.status_code == 200
        assert any(run["id"] == created.json()["id"] for run in r.json()["items"])

    def test_delete_missing_returns_404(self, admin_client):
        assert admin_client.delete("/slide-dispatches/999999").status_code == 404

    def test_delete_existing(self, db, admin_client, admin_user, pathologist_user):
        registrar, _ = admin_user
        pathologist, _ = pathologist_user
        case = make_bare_case(db, registrar_id=registrar.id)
        created = admin_client.post(
            "/slide-dispatches/bulk",
            json={"items": [{"case_id": case.id, "case_type": "surgical"}], "pathologist_id": pathologist.id},
        ).json()

        r = admin_client.delete(f"/slide-dispatches/{created['id']}")

        assert r.status_code == 204


class TestSlideCounts:
    def test_verify_create_and_list_carry_slide_counts(self, db, admin_client, admin_user, pathologist_user):
        registrar, _ = admin_user
        pathologist, _ = pathologist_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        case.status = "stained"
        db.commit()
        for block_no in (1, 2):
            block = make_block(db, specimen.id, block_no=block_no, status="stained")
            make_block_stain(db, block.id, status="stained")

        verified = admin_client.get(f"/slide-dispatches/verify/{case.accession_no}")
        assert verified.json()["slide_count"] == 2

        created = admin_client.post(
            "/slide-dispatches/bulk",
            json={
                "items": [{"case_id": case.id, "case_type": "SURGICAL"}],
                "pathologist_id": pathologist.id,
            },
        ).json()
        assert created["items"][0]["slide_count"] == 2
        assert created["total_slides"] == 2

        listed = admin_client.get("/slide-dispatches", params={"limit": 100}).json()
        run = next(r for r in listed["items"] if r["id"] == created["id"])
        assert run["items"][0]["slide_count"] == 2
        assert run["total_slides"] == 2
