"""Router-level tests for app/routers/nongyne_cyto_stain.py. Mirrors
test_gyne_cyto_stain_router.py exactly, including the same fix for "no
authentication at all on most endpoints" — see that file's module
docstring for the full rationale (confirmed independently below for this
router too, since it's a separate APIRouter instance, not shared code)."""

from tests.factories import (
    make_bare_nongyne_case,
    make_anatomical_pathology_test,
    make_system_setting,
    make_hospital,
)


class TestNowRequireAuthentication:
    def test_registered_queue_requires_authentication(self, client):
        assert client.get("/nongyne-stains/registered-queue").status_code == 401

    def test_pending_print_requires_authentication(self, client):
        assert client.get("/nongyne-stains/pending-print").status_code == 401

    def test_runs_listing_requires_authentication(self, client):
        assert client.get("/nongyne-stains/runs").status_code == 401

    def test_create_stain_requires_authentication(self, client):
        r = client.post("/nongyne-stains", json={"case_id": 1, "test_id": 1, "slide_no": 1})
        assert r.status_code == 401

    def test_pathologist_can_reach_all_of_the_above(self, db, pathologist_client, admin_user):
        registrar, _ = admin_user
        case = make_bare_nongyne_case(db, registrar_id=registrar.id)
        ap_test = make_anatomical_pathology_test(db)

        assert pathologist_client.get("/nongyne-stains/registered-queue").status_code == 200
        assert pathologist_client.get("/nongyne-stains/pending-print").status_code == 200
        assert pathologist_client.get("/nongyne-stains/runs").status_code == 200

        r = pathologist_client.post(
            "/nongyne-stains", json={"case_id": case.id, "test_id": ap_test.id, "slide_no": 1}
        )
        assert r.status_code == 200


class TestCrudWiring:
    def test_create_and_read_by_case(self, db, pathologist_client, admin_user):
        registrar, _ = admin_user
        case = make_bare_nongyne_case(db, registrar_id=registrar.id)
        ap_test = make_anatomical_pathology_test(db)

        created = pathologist_client.post(
            "/nongyne-stains", json={"case_id": case.id, "test_id": ap_test.id, "slide_no": 1}
        ).json()

        r = pathologist_client.get(f"/nongyne-stains/case/{case.id}")
        assert r.status_code == 200
        assert any(s["id"] == created["id"] for s in r.json())

    def test_update_missing_stain_returns_404(self, pathologist_client):
        r = pathologist_client.patch("/nongyne-stains/999999", json={"status": "stained"})
        assert r.status_code == 404

    def test_update_existing_stain(self, db, pathologist_client, admin_user):
        registrar, _ = admin_user
        case = make_bare_nongyne_case(db, registrar_id=registrar.id)
        ap_test = make_anatomical_pathology_test(db)
        created = pathologist_client.post(
            "/nongyne-stains", json={"case_id": case.id, "test_id": ap_test.id, "slide_no": 1}
        ).json()

        r = pathologist_client.patch(f"/nongyne-stains/{created['id']}", json={"status": "stained"})

        assert r.status_code == 200
        assert r.json()["status"] == "stained"


class TestCreateRunAndPrintStickers:
    def test_create_run_requires_authentication(self, client):
        r = client.post("/nongyne-stains/runs", json={"stainer_id": "ST-1", "stain_ids": [1]})
        assert r.status_code == 401

    def test_create_run_with_no_stain_ids_returns_400(self, pathologist_client):
        r = pathologist_client.post("/nongyne-stains/runs", json={"stainer_id": "ST-1", "stain_ids": []})
        assert r.status_code == 400

    def test_print_stickers_generates_a_pdf(self, db, pathologist_client, admin_user):
        registrar, _ = admin_user
        case = make_bare_nongyne_case(db, registrar_id=registrar.id)
        ap_test = make_anatomical_pathology_test(db)
        make_system_setting(db)
        stain = pathologist_client.post(
            "/nongyne-stains", json={"case_id": case.id, "test_id": ap_test.id, "slide_no": 1}
        ).json()
        run = pathologist_client.post(
            "/nongyne-stains/runs", json={"stainer_id": "ST-1", "stain_ids": [stain["id"]], "run_name": "RUN-NONGYNE-1"}
        ).json()

        r = pathologist_client.get(f"/nongyne-stains/runs/{run['id']}/print-stickers")

        assert r.status_code == 200
        assert r.headers["content-type"] == "application/pdf"
        assert r.content[:4] == b"%PDF"

    def test_print_stickers_missing_run_returns_404(self, pathologist_client):
        assert pathologist_client.get("/nongyne-stains/runs/999999/print-stickers").status_code == 404

    def test_create_run_response_excludes_password_and_includes_operator(
        self, db, pathologist_client, pathologist_user, admin_user
    ):
        """Regression test for the response_model added in NongyneStainRunResponse:
        the endpoint used to return the raw ORM object, which would have leaked
        User.hashed_password once the `operator` relationship was joined in."""
        registrar, _ = admin_user
        case = make_bare_nongyne_case(db, registrar_id=registrar.id)
        ap_test = make_anatomical_pathology_test(db)
        stain = pathologist_client.post(
            "/nongyne-stains", json={"case_id": case.id, "test_id": ap_test.id, "slide_no": 1}
        ).json()

        r = pathologist_client.post(
            "/nongyne-stains/runs", json={"stainer_id": "ST-1", "stain_ids": [stain["id"]]}
        )

        assert r.status_code == 200
        body = r.json()
        assert "hashed_password" not in body
        operator = body["operator"]
        path_user, _ = pathologist_user
        assert operator["id"] == path_user.id
        assert operator["username"] == path_user.username
        assert operator["full_name"] == path_user.full_name
        assert "hashed_password" not in operator

    def test_list_runs_response_shape_and_excludes_password(
        self, db, pathologist_client, pathologist_user, admin_user
    ):
        registrar, _ = admin_user
        case = make_bare_nongyne_case(db, registrar_id=registrar.id)
        ap_test = make_anatomical_pathology_test(db)
        stain = pathologist_client.post(
            "/nongyne-stains", json={"case_id": case.id, "test_id": ap_test.id, "slide_no": 1}
        ).json()
        created = pathologist_client.post(
            "/nongyne-stains/runs", json={"stainer_id": "ST-1", "stain_ids": [stain["id"]]}
        ).json()

        r = pathologist_client.get("/nongyne-stains/runs")

        assert r.status_code == 200
        body = r.json()
        assert set(body.keys()) == {"total", "items", "skip", "limit"}
        run = next(item for item in body["items"] if item["id"] == created["id"])
        path_user, _ = pathologist_user
        assert run["operator"]["username"] == path_user.username
        assert "hashed_password" not in run["operator"]
        assert "hashed_password" not in run

    def test_sticker_uses_hospital_short_name_when_overridden(self, db, pathologist_client, admin_user, monkeypatch):
        make_system_setting(db, lab_short_name_en="MASTER-LAB")
        hospital = make_hospital(db)
        hospital.use_custom_report_header = True
        hospital.report_short_name_en = "HOSP-B"
        db.commit()
        registrar, _ = admin_user
        case = make_bare_nongyne_case(db, registrar_id=registrar.id, hospital=hospital)
        ap_test = make_anatomical_pathology_test(db)
        stain = pathologist_client.post(
            "/nongyne-stains", json={"case_id": case.id, "test_id": ap_test.id, "slide_no": 1}
        ).json()
        run = pathologist_client.post(
            "/nongyne-stains/runs", json={"stainer_id": "ST-1", "stain_ids": [stain["id"]], "run_name": "RUN-NONGYNE-HOSP"}
        ).json()

        captured = {}

        def fake_generate(print_data, **kwargs):
            captured["print_data"] = print_data
            return b"%PDF-fake"

        import app.routers.nongyne_cyto_stain as router_module
        monkeypatch.setattr(router_module, "generate_slide_sticker_pdf", fake_generate)

        r = pathologist_client.get(f"/nongyne-stains/runs/{run['id']}/print-stickers")

        assert r.status_code == 200
        assert captured["print_data"][0]["hospital_code"] == "HOSP-B"


class TestDeletePendingStain:
    """DELETE /nongyne-stains/{id} — the non-gyne Stain Orders page takes back
    an order nobody has started on (crud.nongyne_cyto_stain.delete_pending_stain)."""

    def _order(self, db, client, admin_user, category="IHC", name="CK7"):
        registrar, _ = admin_user
        case = make_bare_nongyne_case(db, registrar_id=registrar.id)
        test = make_anatomical_pathology_test(db, category=category, name=name)
        stain = client.post(
            "/nongyne-stains", json={"case_id": case.id, "test_id": test.id, "slide_no": 2}
        ).json()
        return case, test, stain

    def test_removes_a_pending_order(self, db, pathologist_client, admin_user):
        case, _, stain = self._order(db, pathologist_client, admin_user)

        r = pathologist_client.delete(f"/nongyne-stains/{stain['id']}")

        assert r.status_code == 204
        left = pathologist_client.get(f"/nongyne-stains/case/{case.id}").json()
        assert all(s["id"] != stain["id"] for s in left)

    def test_missing_stain_is_404(self, pathologist_client):
        assert pathologist_client.delete("/nongyne-stains/999999").status_code == 404

    def test_refuses_a_slide_past_pending(self, db, pathologist_client, admin_user):
        _, _, stain = self._order(db, pathologist_client, admin_user)
        pathologist_client.patch(f"/nongyne-stains/{stain['id']}", json={"status": "stained"})

        r = pathologist_client.delete(f"/nongyne-stains/{stain['id']}")

        assert r.status_code == 400
        assert "only a pending order" in r.json()["detail"]

    def test_refuses_a_pending_slide_already_in_a_stain_run(self, db, pathologist_client, admin_user):
        from app.models.nongyne_cyto_stain import NongyneStainRun, NongyneStainRunDetail
        import uuid

        _, _, stain = self._order(db, pathologist_client, admin_user)
        run = NongyneStainRun(run_no=f"NR-{uuid.uuid4().hex[:10]}", stainer_id="ST-1")
        db.add(run)
        db.flush()
        db.add(NongyneStainRunDetail(stain_run_id=run.id, stain_id=stain["id"]))
        db.commit()

        r = pathologist_client.delete(f"/nongyne-stains/{stain['id']}")

        assert r.status_code == 400
        assert "run" in r.json()["detail"]

    def test_refuses_a_pending_slide_on_an_outlab_run(self, db, pathologist_client, admin_user):
        from app.models.surgical_block_stain import SurgicalOutlabRun, SurgicalOutlabRunDetail
        import uuid

        _, _, stain = self._order(db, pathologist_client, admin_user)
        run = SurgicalOutlabRun(run_no=f"OR-{uuid.uuid4().hex[:10]}", destination_lab="Ref Lab")
        db.add(run)
        db.flush()
        db.add(SurgicalOutlabRunDetail(outlab_run_id=run.id, nongyne_stain_id=stain["id"]))
        db.commit()

        r = pathologist_client.delete(f"/nongyne-stains/{stain['id']}")

        assert r.status_code == 400

    def test_refuses_while_the_marker_has_a_result(self, db, pathologist_client, admin_user):
        case, test, stain = self._order(db, pathologist_client, admin_user)
        pathologist_client.put(
            "/ihc/nongyne-results",
            json={"case_id": case.id, "ap_test_id": test.id, "selected_option": "positive"},
        )

        r = pathologist_client.delete(f"/nongyne-stains/{stain['id']}")

        assert r.status_code == 400
        assert "clear the result first" in r.json()["detail"]

    def test_an_emptied_result_goes_with_the_slide(self, db, pathologist_client, admin_user):
        from app.models.nongyne_ihc_result import NongyneIHCResult

        case, test, stain = self._order(db, pathologist_client, admin_user)
        pathologist_client.put(
            "/ihc/nongyne-results",
            json={"case_id": case.id, "ap_test_id": test.id, "selected_option": None},
        )

        r = pathologist_client.delete(f"/nongyne-stains/{stain['id']}")

        assert r.status_code == 204
        db.expire_all()
        assert db.query(NongyneIHCResult).filter_by(case_id=case.id, ap_test_id=test.id).first() is None

    def test_a_second_slide_of_the_marker_keeps_its_result(self, db, pathologist_client, admin_user):
        from app.models.nongyne_ihc_result import NongyneIHCResult

        case, test, stain = self._order(db, pathologist_client, admin_user)
        pathologist_client.post(
            "/nongyne-stains", json={"case_id": case.id, "test_id": test.id, "slide_no": 3}
        )
        pathologist_client.put(
            "/ihc/nongyne-results",
            json={"case_id": case.id, "ap_test_id": test.id, "selected_option": "positive"},
        )

        r = pathologist_client.delete(f"/nongyne-stains/{stain['id']}")

        assert r.status_code == 204
        db.expire_all()
        kept = db.query(NongyneIHCResult).filter_by(case_id=case.id, ap_test_id=test.id).first()
        assert kept is not None and kept.selected_option == "positive"

    def test_a_role_without_nongyne_report_write_is_refused(self, db, pathologist_client, staff_client, admin_user):
        _, _, stain = self._order(db, pathologist_client, admin_user)

        assert staff_client.delete(f"/nongyne-stains/{stain['id']}").status_code == 403

    def test_case_stains_carry_is_external(self, db, pathologist_client, admin_user):
        registrar, _ = admin_user
        case = make_bare_nongyne_case(db, registrar_id=registrar.id)
        test = make_anatomical_pathology_test(db, category="IHC", name="TTF-1", is_external=True)
        pathologist_client.post("/nongyne-stains", json={"case_id": case.id, "test_id": test.id, "slide_no": 2})

        rows = pathologist_client.get(f"/nongyne-stains/case/{case.id}").json()

        assert rows[0]["test"]["is_external"] is True
