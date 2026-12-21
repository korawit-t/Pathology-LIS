"""Router-level tests for app/routers/block_storage.py. Mirrors
test_slide_storage_router.py's approach — the crud layer
(app/crud/block_storage.py) already has thorough coverage in
test_block_storage.py, so this is auth/wiring only."""

from app.utils.time import local_now
from tests.factories import make_signable_case, make_block


class TestAuth:
    def test_requires_authentication(self, client):
        assert client.get("/block-storage/runs").status_code == 401

    def test_any_lab_role_can_read(self, staff_client):
        assert staff_client.get("/block-storage/runs").status_code == 200


class TestBatchStorageAndDispose:
    def test_create_batch_store_and_dispose(self, db, staff_client, admin_user, staff_user):
        registrar, _ = admin_user
        histo, _ = staff_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        case.report_at = local_now()  # a block or slide waits for the report
        block = make_block(db, specimen.id, status="sectioned")

        created = staff_client.post(
            "/block-storage/batch",
            json={"user_id": histo.id, "items": [{"block_id": block.id}]},
        )
        assert created.status_code == 200
        run = created.json()
        assert len(run["details"]) == 1

        detail = staff_client.get(f"/block-storage/runs/{run['id']}")
        assert detail.status_code == 200

        disposed = staff_client.post("/block-storage/dispose-blocks", json={"detail_ids": [run["details"][0]["id"]]})
        assert disposed.status_code == 200
        assert disposed.json()[0]["discard_status"] is True

    def test_read_run_missing_returns_404(self, staff_client):
        assert staff_client.get("/block-storage/runs/999999").status_code == 404

    def test_search_by_accession(self, db, staff_client, admin_user, staff_user):
        registrar, _ = admin_user
        histo, _ = staff_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        block = make_block(db, specimen.id, status="sectioned")
        staff_client.post(
            "/block-storage/batch", json={"user_id": histo.id, "items": [{"block_id": block.id}]}
        )

        r = staff_client.get("/block-storage/search", params={"accession_no": case.accession_no})

        assert r.status_code == 200
        assert len(r.json()) >= 1

    def test_pending_tree_reachable(self, staff_client):
        assert staff_client.get("/block-storage/pending-tree").status_code == 200

    def test_delete_run_missing_returns_404(self, staff_client):
        assert staff_client.delete("/block-storage/runs/999999").status_code == 404
