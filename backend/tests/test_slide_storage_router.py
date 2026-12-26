"""Router-level tests for app/routers/slide_storage.py. The crud layer
(app/crud/slide_storage.py) already has thorough coverage in
test_slide_storage.py (pending-tree grouping, batch storage, dispose
lifecycle across Surgical/Gyne/NonGyne) — this is auth/wiring only.

The router itself requires login (dependencies=[Depends(get_current_user)]
on the whole APIRouter) but has no role check anywhere — documented, not
fixed, see the consolidated RBAC report."""

from app.models.audit_log import AuditLog
from app.utils.time import local_now
from tests.factories import make_signable_case, make_block, make_block_stain, make_anatomical_pathology_test


def _report_case_of(db, stain):
    """A slide is only disposed of once its case is reported."""
    stain.block.specimen.case.report_at = local_now()
    db.commit()


class TestAuth:
    def test_requires_authentication(self, client):
        assert client.get("/slide-storage/runs").status_code == 401

    def test_any_lab_role_can_read(self, staff_client):
        assert staff_client.get("/slide-storage/runs").status_code == 200


class TestBatchStorageAndDispose:
    def test_create_batch_store_and_dispose(self, db, staff_client, admin_user, staff_user):
        registrar, _ = admin_user
        histo, _ = staff_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        case.report_at = local_now()  # a block or slide waits for the report
        block = make_block(db, specimen.id)
        test = make_anatomical_pathology_test(db)
        stain = make_block_stain(db, block.id, test_id=test.id, status="stained")

        created = staff_client.post(
            "/slide-storage/batch",
            json={"user_id": histo.id, "items": [{"stain_id": stain.id}]},
        )
        assert created.status_code == 200
        run = created.json()
        assert len(run["details"]) == 1

        detail = staff_client.get(f"/slide-storage/runs/{run['id']}")
        assert detail.status_code == 200

        disposed = staff_client.post("/slide-storage/dispose-runs", json={"run_ids": [run["id"]]})
        assert disposed.status_code == 200
        assert disposed.json()[0]["discard_status"] is True

    def test_read_run_missing_returns_404(self, staff_client):
        assert staff_client.get("/slide-storage/runs/999999").status_code == 404

    def test_search_by_accession(self, db, staff_client, admin_user, staff_user):
        registrar, _ = admin_user
        histo, _ = staff_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        block = make_block(db, specimen.id)
        test = make_anatomical_pathology_test(db)
        stain = make_block_stain(db, block.id, test_id=test.id, status="stained")
        staff_client.post(
            "/slide-storage/batch", json={"user_id": histo.id, "items": [{"stain_id": stain.id}]}
        )

        r = staff_client.get("/slide-storage/search", params={"accession_no": case.accession_no})

        assert r.status_code == 200
        assert len(r.json()) >= 1

    def test_pending_tree_reachable(self, staff_client):
        assert staff_client.get("/slide-storage/pending-tree").status_code == 200

    def test_delete_run_missing_returns_404(self, staff_client):
        assert staff_client.delete("/slide-storage/runs/999999").status_code == 404


class TestEditStoredBatch:
    """PATCH /slide-storage/runs/{id} — editing a batch after it was stored."""

    def _stained_slides(self, db, registrar_id, n):
        case, specimen = make_signable_case(db, registrar_id=registrar_id)
        block = make_block(db, specimen.id)
        test = make_anatomical_pathology_test(db)
        return [
            make_block_stain(db, block.id, test_id=test.id, slide_no=i + 1, status="stained")
            for i in range(n)
        ]

    def _store(self, client, user_id, stains, location="Drawer 1"):
        r = client.post(
            "/slide-storage/batch",
            json={
                "user_id": user_id,
                "stain_category": "HE",
                "items": [{"stain_id": s.id, "storage_location": location} for s in stains],
                "remark": "first pass",
            },
        )
        assert r.status_code == 200, r.text
        return r.json()

    def test_edits_location_remark_and_batch_remark(self, db, staff_client, staff_user, admin_user):
        registrar, _ = admin_user
        histo, _ = staff_user
        a, b = self._stained_slides(db, registrar.id, 2)
        run = self._store(staff_client, histo.id, [a, b])
        detail_a = next(d for d in run["details"] if d["stain_id"] == a.id)

        r = staff_client.patch(
            f"/slide-storage/runs/{run['id']}",
            json={
                "remark": "  moved to cabinet B ",
                "details": [{"id": detail_a["id"], "storage_location": "Cabinet B / tray 3", "remark": "cracked"}],
            },
        )

        assert r.status_code == 200, r.text
        body = r.json()
        assert body["remark"] == "moved to cabinet B"
        by_stain = {d["stain_id"]: d for d in body["details"]}
        assert by_stain[a.id]["storage_location"] == "Cabinet B / tray 3"
        assert by_stain[a.id]["remark"] == "cracked"
        # Untouched slide keeps its location, and stored_at is not reset.
        assert by_stain[b.id]["storage_location"] == "Drawer 1"
        assert by_stain[a.id]["stored_at"] == detail_a["stored_at"]

    def test_the_audit_log_keeps_where_it_was_and_who_moved_it(self, db, staff_client, staff_user, admin_user):
        histo, _ = staff_user
        a, b = self._stained_slides(db, admin_user[0].id, 2)
        run = self._store(staff_client, histo.id, [a, b])
        detail_a = next(d for d in run["details"] if d["stain_id"] == a.id)
        detail_b = next(d for d in run["details"] if d["stain_id"] == b.id)

        r = staff_client.patch(
            f"/slide-storage/runs/{run['id']}",
            json={
                "details": [{"id": detail_a["id"], "storage_location": "Cabinet B"}],
                "remove_detail_ids": [detail_b["id"]],
            },
        )
        assert r.status_code == 200, r.text

        def last_entry(detail_id):
            return (
                db.query(AuditLog)
                .filter(AuditLog.resource_type == "SlideStorageDetail", AuditLog.resource_id == detail_id)
                .order_by(AuditLog.id.desc())
                .first()
            )

        moved, removed = last_entry(detail_a["id"]), last_entry(detail_b["id"])
        assert (moved.action, moved.user_id) == ("UPDATE", histo.id)
        assert moved.old_values == {"storage_location": "Drawer 1"}
        assert moved.new_values == {"storage_location": "Cabinet B"}
        assert (removed.action, removed.user_id) == ("DELETE", histo.id)
        assert (removed.old_values["stain_id"], removed.old_values["run_id"]) == (b.id, run["id"])

        # Deleting the whole batch says where each slide was, too.
        assert staff_client.delete(f"/slide-storage/runs/{run['id']}").status_code == 204
        gone = last_entry(detail_a["id"])
        assert (gone.action, gone.old_values["storage_location"]) == ("DELETE", "Cabinet B")

    def test_a_field_left_out_is_left_as_it_is(self, db, staff_client, staff_user, admin_user):
        registrar, _ = admin_user
        histo, _ = staff_user
        (a,) = self._stained_slides(db, registrar.id, 1)
        run = self._store(staff_client, histo.id, [a])
        detail_id = run["details"][0]["id"]

        r = staff_client.patch(
            f"/slide-storage/runs/{run['id']}",
            json={"details": [{"id": detail_id, "remark": "note"}]},
        )

        assert r.status_code == 200
        assert r.json()["remark"] == "first pass"
        assert r.json()["details"][0]["storage_location"] == "Drawer 1"

    def test_removed_slide_goes_back_to_the_pending_queue(self, db, staff_client, staff_user, admin_user):
        registrar, _ = admin_user
        histo, _ = staff_user
        a, b = self._stained_slides(db, registrar.id, 2)
        run = self._store(staff_client, histo.id, [a, b])
        detail_b = next(d for d in run["details"] if d["stain_id"] == b.id)

        r = staff_client.patch(f"/slide-storage/runs/{run['id']}", json={"remove_detail_ids": [detail_b["id"]]})

        assert r.status_code == 200, r.text
        assert [d["stain_id"] for d in r.json()["details"]] == [a.id]
        pending = staff_client.get("/slide-storage/pending-tree").json()
        pending_ids = {s["id"] for c in pending for s in c["children"]}
        assert b.id in pending_ids
        assert a.id not in pending_ids

    def test_adds_a_slide_filed_late(self, db, staff_client, staff_user, admin_user):
        registrar, _ = admin_user
        histo, _ = staff_user
        a, late = self._stained_slides(db, registrar.id, 2)
        run = self._store(staff_client, histo.id, [a])

        r = staff_client.patch(
            f"/slide-storage/runs/{run['id']}",
            json={"add_items": [{"stain_id": late.id, "storage_location": " Drawer 2 "}]},
        )

        assert r.status_code == 200, r.text
        added = next(d for d in r.json()["details"] if d["stain_id"] == late.id)
        assert added["storage_location"] == "Drawer 2"
        assert added["gyne_stain"] is None and added["nongyne_stain"] is None

    def test_refuses_a_slide_already_stored_in_another_batch(self, db, staff_client, staff_user, admin_user):
        registrar, _ = admin_user
        histo, _ = staff_user
        a, b = self._stained_slides(db, registrar.id, 2)
        run = self._store(staff_client, histo.id, [a])
        self._store(staff_client, histo.id, [b])

        r = staff_client.patch(f"/slide-storage/runs/{run['id']}", json={"add_items": [{"stain_id": b.id}]})

        assert r.status_code == 409
        assert len(staff_client.get(f"/slide-storage/runs/{run['id']}").json()["details"]) == 1

    def test_a_slide_removed_and_added_back_in_one_save_is_allowed(
        self, db, staff_client, staff_user, admin_user
    ):
        registrar, _ = admin_user
        histo, _ = staff_user
        (a,) = self._stained_slides(db, registrar.id, 1)
        run = self._store(staff_client, histo.id, [a])

        r = staff_client.patch(
            f"/slide-storage/runs/{run['id']}",
            json={"remove_detail_ids": [run["details"][0]["id"]], "add_items": [{"stain_id": a.id}]},
        )

        assert r.status_code == 200, r.text
        assert [d["stain_id"] for d in r.json()["details"]] == [a.id]

    def test_refuses_a_slide_record_from_another_batch(self, db, staff_client, staff_user, admin_user):
        registrar, _ = admin_user
        histo, _ = staff_user
        a, b = self._stained_slides(db, registrar.id, 2)
        run = self._store(staff_client, histo.id, [a])
        other = self._store(staff_client, histo.id, [b])

        r = staff_client.patch(
            f"/slide-storage/runs/{run['id']}",
            json={"remove_detail_ids": [other["details"][0]["id"]]},
        )

        assert r.status_code == 400
        assert len(staff_client.get(f"/slide-storage/runs/{other['id']}").json()["details"]) == 1

    def test_refuses_to_empty_the_batch(self, db, staff_client, staff_user, admin_user):
        registrar, _ = admin_user
        histo, _ = staff_user
        (a,) = self._stained_slides(db, registrar.id, 1)
        run = self._store(staff_client, histo.id, [a])

        r = staff_client.patch(
            f"/slide-storage/runs/{run['id']}", json={"remove_detail_ids": [run["details"][0]["id"]]}
        )

        assert r.status_code == 400

    def test_disposed_batch_cannot_be_edited(self, db, staff_client, staff_user, admin_user):
        registrar, _ = admin_user
        histo, _ = staff_user
        (a,) = self._stained_slides(db, registrar.id, 1)
        run = self._store(staff_client, histo.id, [a])
        _report_case_of(db, a)
        r = staff_client.post("/slide-storage/dispose-runs", json={"run_ids": [run["id"]]})
        assert r.status_code == 200, r.text

        r = staff_client.patch(f"/slide-storage/runs/{run['id']}", json={"remark": "x"})

        assert r.status_code == 409

    def test_disposed_slide_cannot_be_moved_or_removed(self, db, staff_client, staff_user, admin_user):
        registrar, _ = admin_user
        histo, _ = staff_user
        a, b = self._stained_slides(db, registrar.id, 2)
        run = self._store(staff_client, histo.id, [a, b])
        detail_a = next(d for d in run["details"] if d["stain_id"] == a.id)
        _report_case_of(db, a)
        r = staff_client.post("/slide-storage/dispose-slides", json={"detail_ids": [detail_a["id"]]})
        assert r.status_code == 200, r.text

        moved = staff_client.patch(
            f"/slide-storage/runs/{run['id']}",
            json={"details": [{"id": detail_a["id"], "storage_location": "elsewhere"}]},
        )
        removed = staff_client.patch(
            f"/slide-storage/runs/{run['id']}", json={"remove_detail_ids": [detail_a["id"]]}
        )

        assert moved.status_code == 409
        assert removed.status_code == 409

    def test_gyne_batch_adds_into_the_gyne_column(self, db, staff_client, staff_user, admin_user):
        from app.crud.gyne_cyto_stain import create_stain as create_gyne_stain
        from app.schemas.gyne_cyto_stain import GyneStainCreate
        from tests.factories import make_bare_gyne_case

        registrar, _ = admin_user
        histo, _ = staff_user
        case = make_bare_gyne_case(db, registrar_id=registrar.id)
        ap_test = make_anatomical_pathology_test(db)
        first = create_gyne_stain(db, GyneStainCreate(case_id=case.id, test_id=ap_test.id))
        late = create_gyne_stain(db, GyneStainCreate(case_id=case.id, test_id=ap_test.id))
        run = staff_client.post(
            "/slide-storage/batch",
            json={"user_id": histo.id, "stain_category": "Gyne", "items": [{"stain_id": first.id}]},
        ).json()

        r = staff_client.patch(f"/slide-storage/runs/{run['id']}", json={"add_items": [{"stain_id": late.id}]})

        assert r.status_code == 200, r.text
        gyne_ids = sorted(d["gyne_stain"]["id"] for d in r.json()["details"])
        assert gyne_ids == sorted([first.id, late.id])
        assert all(d["stain_id"] is None for d in r.json()["details"])

    def test_missing_batch_returns_404(self, staff_client):
        assert staff_client.patch("/slide-storage/runs/999999", json={"remark": "x"}).status_code == 404

    def test_roles_outside_the_slide_storage_page_are_refused(self, pathologist_client):
        assert pathologist_client.patch("/slide-storage/runs/999999", json={"remark": "x"}).status_code == 403


def test_batch_slides_come_back_in_filing_order_after_an_edit(db, staff_client, staff_user, admin_user):
    registrar, _ = admin_user
    histo, _ = staff_user
    case, specimen = make_signable_case(db, registrar_id=registrar.id)
    block = make_block(db, specimen.id)
    test = make_anatomical_pathology_test(db)
    stains = [make_block_stain(db, block.id, test_id=test.id, slide_no=i + 1, status="stained") for i in range(3)]
    run = staff_client.post(
        "/slide-storage/batch",
        json={"user_id": histo.id, "items": [{"stain_id": s.id} for s in stains]},
    ).json()
    first_id = run["details"][0]["id"]

    # Updating a row moves it physically in Postgres; the list must not follow.
    edited = staff_client.patch(
        f"/slide-storage/runs/{run['id']}",
        json={"details": [{"id": first_id, "storage_location": "moved"}]},
    ).json()

    ids = [d["id"] for d in edited["details"]]
    assert ids == sorted(ids)
