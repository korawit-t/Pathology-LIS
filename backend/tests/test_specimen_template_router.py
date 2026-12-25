"""Router-level tests for app/routers/specimen_template.py — any
authenticated user; this router defines its own inline pydantic schemas and
duplicate-name / reorder logic isn't covered anywhere else (no dedicated
crud module), so it gets fuller coverage than the thinner routers."""

import uuid


def _name():
    return f"Specimen {uuid.uuid4().hex[:8]}"


class TestCreate:
    def test_creates_with_defaults(self, lab_manager_client):
        r = lab_manager_client.post("/specimen-templates", json={"name": _name()})
        assert r.status_code == 200
        body = r.json()
        assert body["category"] == "surgical"
        assert body["default_slide_count"] == 1
        assert body["slides_only"] is False

    def test_saves_slides_only(self, lab_manager_client):
        r = lab_manager_client.post(
            "/specimen-templates",
            json={"name": _name(), "category": "nongyne_cyto", "slides_only": True},
        )
        assert r.status_code == 200
        assert r.json()["slides_only"] is True

    def test_rejects_duplicate_name_within_the_same_category(self, lab_manager_client):
        name = _name()
        lab_manager_client.post("/specimen-templates", json={"name": name, "category": "surgical"})
        r = lab_manager_client.post("/specimen-templates", json={"name": name, "category": "surgical"})
        assert r.status_code == 400

    def test_allows_the_same_name_in_a_different_category(self, lab_manager_client):
        name = _name()
        r1 = lab_manager_client.post("/specimen-templates", json={"name": name, "category": "surgical"})
        r2 = lab_manager_client.post("/specimen-templates", json={"name": name, "category": "gyne"})
        assert r1.status_code == 200
        assert r2.status_code == 200

    def test_appends_to_the_end_of_sort_order(self, lab_manager_client):
        cat = f"cat_{uuid.uuid4().hex[:8]}"
        first = lab_manager_client.post("/specimen-templates", json={"name": _name(), "category": cat}).json()
        second = lab_manager_client.post("/specimen-templates", json={"name": _name(), "category": cat}).json()
        assert second["sort_order"] > first["sort_order"]


class TestReorder:
    def test_persists_the_given_order(self, lab_manager_client):
        cat = f"cat_{uuid.uuid4().hex[:8]}"
        a = lab_manager_client.post("/specimen-templates", json={"name": _name(), "category": cat}).json()
        b = lab_manager_client.post("/specimen-templates", json={"name": _name(), "category": cat}).json()

        r = lab_manager_client.patch("/specimen-templates/reorder", json={"category": cat, "ids": [b["id"], a["id"]]})

        assert r.status_code == 200
        ordered = r.json()
        assert [item["id"] for item in ordered] == [b["id"], a["id"]]


class TestUpdate:
    def test_rejects_a_name_already_used_by_another_template(self, lab_manager_client):
        cat = f"cat_{uuid.uuid4().hex[:8]}"
        existing_name = _name()
        lab_manager_client.post("/specimen-templates", json={"name": existing_name, "category": cat})
        target = lab_manager_client.post("/specimen-templates", json={"name": _name(), "category": cat}).json()

        r = lab_manager_client.patch(f"/specimen-templates/{target['id']}", json={"name": existing_name})

        assert r.status_code == 400

    def test_toggles_slides_only_and_leaves_it_alone_when_omitted(self, lab_manager_client):
        name = _name()
        item = lab_manager_client.post(
            "/specimen-templates", json={"name": name, "category": "nongyne_cyto"}
        ).json()

        r = lab_manager_client.patch(
            f"/specimen-templates/{item['id']}", json={"name": name, "slides_only": True}
        )
        assert r.json()["slides_only"] is True

        # The edit form always sends every field, but a partial PATCH must not
        # silently clear the flag and put the cases back into storage.
        r = lab_manager_client.patch(f"/specimen-templates/{item['id']}", json={"name": name})
        assert r.json()["slides_only"] is True

    def test_missing_id_returns_404(self, lab_manager_client):
        assert lab_manager_client.patch("/specimen-templates/999999", json={"name": _name()}).status_code == 404


class TestDelete:
    def test_deletes_existing(self, lab_manager_client):
        created = lab_manager_client.post("/specimen-templates", json={"name": _name()}).json()
        r = lab_manager_client.delete(f"/specimen-templates/{created['id']}")
        assert r.status_code == 200

    def test_missing_id_returns_404(self, lab_manager_client):
        assert lab_manager_client.delete("/specimen-templates/999999").status_code == 404


def test_requires_authentication(client):
    assert client.get("/specimen-templates").status_code == 401
