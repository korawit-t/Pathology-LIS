"""Router-level tests for app/routers/surgical_block_stain.py. The crud
layer (app/crud/surgical_block_stain.py) already has thorough coverage —
this focuses on logic that lives only in the router: the recut
auto-fill-test_id-from-HE_RECUT-system_code behavior, and the
print-stickers/mark-printed endpoints (which call the already-tested
generate_slide_sticker_pdf directly, so only smoke-tested here, not
re-verifying PDF layout)."""

import uuid

from app.crud.surgical_block import create_block
from app.crud.surgical_block_stain import create_outlab_run
from app.schemas.surgical_block import SurgicalBlockCreate
from app.schemas.surgical_block_stain import OutlabRunCreate

from tests.factories import (
    make_signable_case,
    make_anatomical_pathology_test,
    make_system_setting,
    make_hospital,
    make_block_stain,
)


def _make_block(db, specimen_id):
    return create_block(db, SurgicalBlockCreate(specimen_id=specimen_id, block_no=1))


class TestRbac:
    def test_clinician_cannot_list(self, clinician_client):
        assert clinician_client.get("/surgical-block-stains").status_code == 403

    def test_pathologist_can_list(self, pathologist_client):
        assert pathologist_client.get("/surgical-block-stains").status_code == 200


class TestCreateStain:
    def test_recut_with_no_test_id_auto_fills_from_he_recut_system_code(self, db, pathologist_client, admin_user):
        registrar, _ = admin_user
        _, specimen = make_signable_case(db, registrar_id=registrar.id)
        block = _make_block(db, specimen.id)
        he_recut = make_anatomical_pathology_test(db, system_code="HE_RECUT", name="H&E Recut")

        r = pathologist_client.post(
            "/surgical-block-stains",
            json={"block_id": block.id, "is_recut": True, "slide_no": 1},
        )

        assert r.status_code == 200
        assert r.json()["test_id"] == he_recut.id

    def test_non_recut_requires_an_explicit_test_id(self, db, pathologist_client, admin_user):
        registrar, _ = admin_user
        _, specimen = make_signable_case(db, registrar_id=registrar.id)
        block = _make_block(db, specimen.id)
        test = make_anatomical_pathology_test(db, category="IHC", system_code="ROUTER_STAIN_TEST")

        r = pathologist_client.post(
            "/surgical-block-stains",
            json={"block_id": block.id, "test_id": test.id, "slide_no": 1},
        )

        assert r.status_code == 200
        assert r.json()["test_id"] == test.id


class TestUpdateAndDelete:
    def test_update_missing_returns_404(self, pathologist_client):
        assert pathologist_client.put("/surgical-block-stains/999999", json={"status": "stained"}).status_code == 404

    def test_delete_missing_returns_404(self, pathologist_client):
        assert pathologist_client.delete("/surgical-block-stains/999999").status_code == 404

    def test_update_and_delete_an_existing_stain(self, db, pathologist_client, admin_user):
        registrar, _ = admin_user
        _, specimen = make_signable_case(db, registrar_id=registrar.id)
        block = _make_block(db, specimen.id)
        test = make_anatomical_pathology_test(db, category="IHC", system_code="ROUTER_STAIN_TEST_2")
        created = pathologist_client.post(
            "/surgical-block-stains", json={"block_id": block.id, "test_id": test.id, "slide_no": 1},
        ).json()

        updated = pathologist_client.put(f"/surgical-block-stains/{created['id']}", json={"status": "stained"})
        assert updated.status_code == 200
        assert updated.json()["status"] == "stained"

        # Stained: no longer an order that can be taken back.
        refused = pathologist_client.delete(f"/surgical-block-stains/{created['id']}")
        assert refused.status_code == 400
        assert "only a pending order" in refused.json()["detail"]

        fresh = pathologist_client.post(
            "/surgical-block-stains", json={"block_id": block.id, "test_id": test.id, "slide_no": 2},
        ).json()
        assert pathologist_client.delete(f"/surgical-block-stains/{fresh['id']}").status_code == 200


class TestMarkPrinted:
    def test_marks_the_given_ids_as_printed(self, db, pathologist_client, admin_user):
        registrar, _ = admin_user
        _, specimen = make_signable_case(db, registrar_id=registrar.id)
        block = _make_block(db, specimen.id)
        test = make_anatomical_pathology_test(db, category="IHC", system_code="ROUTER_STAIN_TEST_3")
        created = pathologist_client.post(
            "/surgical-block-stains", json={"block_id": block.id, "test_id": test.id, "slide_no": 1},
        ).json()

        r = pathologist_client.post("/surgical-block-stains/mark-printed", json={"stain_ids": [created["id"]]})

        assert r.status_code == 200
        assert r.json()["updated"] == 1


class TestPrintHeQuick:
    def test_generates_a_pdf_for_the_given_stain_ids(self, db, pathologist_client, admin_user):
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        block = _make_block(db, specimen.id)
        test = make_anatomical_pathology_test(db, category="IHC", system_code="ROUTER_STAIN_TEST_4")
        make_system_setting(db)
        created = pathologist_client.post(
            "/surgical-block-stains", json={"block_id": block.id, "test_id": test.id, "slide_no": 1},
        ).json()

        r = pathologist_client.post("/surgical-block-stains/print-he-quick", json={"stain_ids": [created["id"]]})

        assert r.status_code == 200
        assert r.headers["content-type"] == "application/pdf"
        assert r.content[:4] == b"%PDF"

    def test_missing_stain_ids_returns_404(self, pathologist_client):
        r = pathologist_client.post("/surgical-block-stains/print-he-quick", json={"stain_ids": [999999]})
        assert r.status_code == 404

    def test_sticker_uses_hospital_short_name_when_overridden(self, db, pathologist_client, admin_user, monkeypatch):
        make_system_setting(db, lab_short_name_en="MASTER-LAB")
        hospital = make_hospital(db)
        hospital.use_custom_report_header = True
        hospital.report_short_name_en = "HOSP-B"
        db.commit()
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id, hospital=hospital)
        block = _make_block(db, specimen.id)
        test = make_anatomical_pathology_test(db, category="IHC", system_code="ROUTER_STAIN_TEST_HOSP")
        created = pathologist_client.post(
            "/surgical-block-stains", json={"block_id": block.id, "test_id": test.id, "slide_no": 1},
        ).json()

        captured = {}

        def fake_generate(print_data, **kwargs):
            captured["print_data"] = print_data
            return b"%PDF-fake"

        import app.routers.surgical_block_stain as router_module
        monkeypatch.setattr(router_module, "generate_slide_sticker_pdf", fake_generate)

        r = pathologist_client.post("/surgical-block-stains/print-he-quick", json={"stain_ids": [created["id"]]})

        assert r.status_code == 200
        assert captured["print_data"][0]["hospital_code"] == "HOSP-B"


class TestPendingOutlabByHn:
    """GET /outlab-runs/pending-by-hn — backs the Today's Patients tab,
    replacing an earlier client-side N+1 loop over /surgical-cases?search=."""

    def test_clinician_cannot_access(self, clinician_client):
        assert clinician_client.get("/surgical-block-stains/outlab-runs/pending-by-hn").status_code == 403

    def test_returns_unkeyed_items_grouped_by_hn(self, db, pathologist_client, admin_user):
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        case.hn = f"HN-{uuid.uuid4().hex[:8]}"
        db.commit()
        block = _make_block(db, specimen.id)
        test = make_anatomical_pathology_test(db, category="IHC", name="CK7")
        stain = make_block_stain(db, block.id, test_id=test.id, status="pending")
        create_outlab_run(
            db, OutlabRunCreate(destination_lab="Reference Lab", stain_ids=[stain.id]), user_id=registrar.id,
        )

        r = pathologist_client.get("/surgical-block-stains/outlab-runs/pending-by-hn")

        assert r.status_code == 200
        body = r.json()
        assert case.hn in body
        assert body[case.hn]["items"][0]["stain_name"] == "CK7"


def test_requires_authentication(client):
    assert client.get("/surgical-block-stains").status_code == 401


class TestInternalUnkeyedCount:
    """Badge on the Internal Stain page's HosXP Key tab. Its own endpoint so a
    page load that only shows the paginated Stain Orders tab doesn't have to
    pull the whole billing worklist."""

    def _count(self, client):
        r = client.get("/surgical-block-stains/internal-unkeyed-count")
        assert r.status_code == 200
        return r.json()["count"]

    def test_counts_only_in_house_unkeyed_non_he_stains(self, db, pathologist_client, admin_user):
        registrar, _ = admin_user
        before = self._count(pathologist_client)

        special = make_anatomical_pathology_test(
            db, category="Histochem", name=f"PAS {uuid.uuid4().hex[:8]}", is_external=False
        )
        outsourced = make_anatomical_pathology_test(
            db, category="IHC", name=f"CK7 {uuid.uuid4().hex[:8]}", is_external=True
        )
        he = make_anatomical_pathology_test(
            db, category="Histochem", name="H&E", system_code="HE_ROUTINE", is_external=False
        )
        recut_test = make_anatomical_pathology_test(
            db, category="Histochem", name="Recut", system_code="HE_RECUT", is_external=False
        )

        _, specimen = make_signable_case(db, registrar_id=registrar.id)
        block = _make_block(db, specimen.id)
        make_block_stain(db, block_id=block.id, test_id=special.id, slide_no=2)
        # None of these are billable in-house work.
        make_block_stain(db, block_id=block.id, test_id=outsourced.id, slide_no=3)
        make_block_stain(db, block_id=block.id, test_id=he.id, slide_no=4)
        make_block_stain(db, block_id=block.id, test_id=recut_test.id, slide_no=5, is_recut=True)

        assert self._count(pathologist_client) == before + 1

    def test_a_keyed_stain_drops_out_of_the_count(self, db, pathologist_client, admin_user):
        registrar, _ = admin_user
        special = make_anatomical_pathology_test(
            db, category="Special Stain", name=f"GMS {uuid.uuid4().hex[:8]}", is_external=False
        )
        _, specimen = make_signable_case(db, registrar_id=registrar.id)
        block = _make_block(db, specimen.id)
        stain = make_block_stain(db, block_id=block.id, test_id=special.id, slide_no=2)
        before = self._count(pathologist_client)

        pathologist_client.patch(
            f"/surgical-block-stains/{stain.id}/hosxp-key", json={"keyed": True}
        )

        assert self._count(pathologist_client) == before - 1

    def test_clinician_cannot_read_the_count(self, clinician_client):
        assert clinician_client.get("/surgical-block-stains/internal-unkeyed-count").status_code == 403
