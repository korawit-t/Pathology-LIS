"""Lab steps only move work forward.

Found in the 2026-12-25 route scan, on a signed-out case:

- an outside-lab run took a completed, reported IHC stain, set it back to
  "sent" and cleared its ready time; receiving the run made it "stained";
- /embedding/batch-add and /sectioning/batch set a stained block back to
  embedded or sectioned, and anyone signed in could embed, the front desk too.

POST /embedding/scan and POST /sectioning/runs called crud functions that do
not exist (always a 500), and no screen used either; both are gone.
"""

import uuid

import pytest

from app.crud import sectioning as sectioning_crud
from app.models.surgical_block import SurgicalBlock
from app.models.surgical_block_stain import SurgicalBlockStain
from app.models.sectioning import SectioningRun
from app.schemas.sectioning import SectioningDetailCreate
from app.utils.time import local_now
from tests.conftest import _make_user
from tests.factories import (
    make_anatomical_pathology_test,
    make_block,
    make_block_stain,
    make_signable_case,
)


def _login_as(client, db, roles):
    user, pwd = _make_user(db, f"u_{uuid.uuid4().hex[:10]}", "TestPass1!", roles)
    client.cookies.clear()
    assert client.post("/auth/login", data={"username": user.username, "password": pwd}).status_code == 200
    return user


@pytest.fixture
def specimen(db, admin_user):
    case, specimen = make_signable_case(db, registrar_id=admin_user[0].id)
    case.status = "signed out"
    db.commit()
    return specimen


@pytest.fixture
def ihc_test(db):
    return make_anatomical_pathology_test(db, category="IHC", name=f"IHC-{uuid.uuid4().hex[:6]}", is_external=True)


class TestOutlabRun:
    def test_a_reported_stain_is_not_sent_again(self, client, db, specimen, ihc_test):
        block = make_block(db, specimen.id, status="stained")
        stain = make_block_stain(db, block.id, test_id=ihc_test.id, status="completed")
        ready_at = local_now()
        stain.ready_at = ready_at
        db.commit()
        _login_as(client, db, ["gross"])

        r = client.post("/surgical-block-stains/outlab-runs",
                        json={"destination_lab": "Lab X", "stain_ids": [stain.id]})

        assert r.status_code == 409, r.text
        db.expire_all()
        stain = db.get(SurgicalBlockStain, stain.id)
        assert (stain.status, stain.ready_at) == ("completed", ready_at)

    def test_a_stain_waiting_to_go_out_is_sent(self, client, db, specimen, ihc_test):
        block = make_block(db, specimen.id, status="stained")
        stain = make_block_stain(db, block.id, test_id=ihc_test.id, status="pending")
        _login_as(client, db, ["gross"])

        r = client.post("/surgical-block-stains/outlab-runs",
                        json={"destination_lab": "Lab X", "stain_ids": [stain.id]})

        assert r.status_code == 200, r.text
        db.expire_all()
        assert db.get(SurgicalBlockStain, stain.id).status == "sent"

    def test_one_finished_stain_refuses_the_whole_run(self, client, db, specimen, ihc_test):
        block = make_block(db, specimen.id, status="stained")
        waiting = make_block_stain(db, block.id, test_id=ihc_test.id, status="pending")
        received = make_block_stain(db, block.id, test_id=ihc_test.id, slide_no=2, status="stained")
        _login_as(client, db, ["gross"])

        r = client.post("/surgical-block-stains/outlab-runs",
                        json={"destination_lab": "Lab X", "stain_ids": [waiting.id, received.id]})

        assert r.status_code == 409, r.text
        db.expire_all()
        assert db.get(SurgicalBlockStain, waiting.id).status == "pending"

    def test_an_unknown_stain(self, client, db):
        _login_as(client, db, ["gross"])

        r = client.post("/surgical-block-stains/outlab-runs",
                        json={"destination_lab": "Lab X", "stain_ids": [2_000_000_000]})

        assert r.status_code == 404, r.text


class TestEmbedding:
    def _run(self, client):
        r = client.post("/embedding/runs", json={"user_id": 0})
        assert r.status_code == 200, r.text
        return r.json()["id"]

    def test_a_stained_block_is_not_embedded_again(self, client, db, specimen):
        block = make_block(db, specimen.id, status="stained")
        _login_as(client, db, ["histo"])

        r = client.post("/embedding/batch-add", json={"run_id": self._run(client), "block_ids": [block.id]})

        assert r.status_code == 409, r.text
        db.expire_all()
        assert db.get(SurgicalBlock, block.id).status == "stained"

    def test_a_processed_block_is_embedded(self, client, db, specimen):
        block = make_block(db, specimen.id, status="processed")
        _login_as(client, db, ["histo"])

        r = client.post("/embedding/batch-add", json={"run_id": self._run(client), "block_ids": [block.id]})

        assert r.status_code == 200, r.text
        db.expire_all()
        assert db.get(SurgicalBlock, block.id).status == "embedded"

    @pytest.mark.parametrize("roles", [["register"], ["pathologist"]])
    def test_only_the_lab_embeds(self, client, db, specimen, roles):
        block = make_block(db, specimen.id, status="processed")
        _login_as(client, db, roles)

        assert client.post("/embedding/runs", json={"user_id": 0}).status_code == 403
        assert client.post("/embedding/batch-add", json={"run_id": 1, "block_ids": [block.id]}).status_code == 403
        assert client.get("/embedding/pending-tree").status_code == 403

    def test_the_scan_route_is_gone(self, client, db):
        _login_as(client, db, ["histo"])

        assert client.post("/embedding/scan", json={"run_id": 1, "block_no": "A1"}).status_code in (404, 405)


class TestSectioning:
    def _batch(self, client, block_id):
        return client.post("/sectioning/batch", json={
            "user_id": 0, "microtome_id": "M1", "items": [{"block_id": block_id, "slide_count": 1}],
        })

    @pytest.mark.parametrize("status", ["sectioned", "stained", "stored", "consult"])
    def test_a_block_past_sectioning_is_refused(self, client, db, specimen, status):
        block = make_block(db, specimen.id, status=status)
        _login_as(client, db, ["gross"])

        r = self._batch(client, block.id)

        assert r.status_code == 409, r.text
        db.expire_all()
        assert db.get(SurgicalBlock, block.id).status == status

    def test_an_embedded_block_is_sectioned(self, client, db, specimen):
        block = make_block(db, specimen.id, status="embedded")
        _login_as(client, db, ["gross"])

        r = self._batch(client, block.id)

        assert r.status_code == 200, r.text
        db.expire_all()
        assert db.get(SurgicalBlock, block.id).status == "sectioned"

    def test_the_open_run_route_is_gone(self, client, db):
        _login_as(client, db, ["gross"])

        assert client.post("/sectioning/runs", json={"user_id": 0}).status_code == 405

    def test_finishing_a_run_does_not_move_a_block_back(self, db, specimen, admin_user):
        """A block added to an open run, then stained before the run was
        finished, keeps its status."""
        early = make_block(db, specimen.id, block_no=1, status="embedded")
        later = make_block(db, specimen.id, block_no=2, status="embedded")
        run = SectioningRun(run_no=f"SR-T-{uuid.uuid4().hex[:6]}", user_id=admin_user[0].id, started_at=local_now())
        db.add(run)
        db.commit()
        sectioning_crud.batch_add_sectioning_details(
            db, run.id, [SectioningDetailCreate(block_id=early.id), SectioningDetailCreate(block_id=later.id)]
        )
        later.status = "stained"
        db.commit()

        sectioning_crud.finish_sectioning_run(db, run.id)

        db.expire_all()
        assert db.get(SurgicalBlock, early.id).status == "sectioned"
        assert db.get(SurgicalBlock, later.id).status == "stained"
