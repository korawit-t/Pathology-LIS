"""
Non-gyne outlab IHC goes through External Lab like surgical: it waits in
Send to Outlab (GET /nongyne-stains/pending-outlab), travels in the same
outlab runs as surgical slides (surgical_outlab_run_details.nongyne_stain_id),
comes back through the same receive endpoints, and its round shows on the
non-gyne IHC TAT dashboard. It no longer sits in the Staining Batch queue.

Rows committed here stay in the test DB for the rest of the run, so every
assertion looks for this test's own ids rather than counting a whole list.
"""

import uuid
from datetime import datetime

import pytest
from sqlalchemy.exc import IntegrityError

from app.crud.ihc_tat import get_ihc_outstanding, get_ihc_tat
from app.crud.surgical_block import create_block
from app.models.nongyne_cyto_stain import NongyneCytologyStain
from app.models.surgical_block_stain import SurgicalBlockStain, SurgicalOutlabRun, SurgicalOutlabRunDetail
from app.schemas.surgical_block import SurgicalBlockCreate

from tests.factories import (
    make_anatomical_pathology_test,
    make_bare_nongyne_case,
    make_block_stain,
    make_patient,
    make_signable_case,
)

RUNS = "/surgical-block-stains/outlab-runs"


def _ihc(db, *, is_external=True):
    return make_anatomical_pathology_test(
        db, category="IHC", name=f"IHC-{uuid.uuid4().hex[:6]}", is_external=is_external
    )


def _nongyne_case(db, registrar_id, *, cancelled=False):
    patient = make_patient(db, name="Somchai")
    patient.ln = "Jaidee"
    case = make_bare_nongyne_case(db, registrar_id=registrar_id, patient=patient)
    case.hn = f"HN-{uuid.uuid4().hex[:8]}"
    case.is_cancelled = cancelled
    db.commit()
    return case


def _nongyne_stain(db, case, test, status="pending", slide_no=1):
    s = NongyneCytologyStain(case_id=case.id, test_id=test.id, status=status, slide_no=slide_no)
    db.add(s)
    db.commit()
    db.refresh(s)
    return s


def _surgical_stain(db, registrar_id, test):
    case, specimen = make_signable_case(db, registrar_id=registrar_id)
    case.hn = f"HN-{uuid.uuid4().hex[:8]}"
    db.commit()
    block = create_block(db, SurgicalBlockCreate(specimen_id=specimen.id, block_no=1))
    return case, make_block_stain(db, block.id, test_id=test.id, status="pending")


def _fresh(db, model, obj_id):
    db.expire_all()
    return db.get(model, obj_id)


def _run(client, run_id):
    r = client.get(RUNS, params={"limit": 500})
    assert r.status_code == 200, r.text
    return next(run for run in r.json() if run["id"] == run_id)


class TestQueues:
    def test_outlab_stain_waits_in_send_queue_not_staining_batch(self, db, admin_user, admin_client):
        registrar, _ = admin_user
        case = _nongyne_case(db, registrar.id)
        outlab = _nongyne_stain(db, case, _ihc(db))
        inhouse = _nongyne_stain(db, case, _ihc(db, is_external=False), slide_no=2)

        r = admin_client.get("/nongyne-stains/pending-outlab")
        assert r.status_code == 200, r.text
        rows = {row["id"]: row for row in r.json()}
        assert inhouse.id not in rows
        row = rows[outlab.id]
        assert row["case_id"] == case.id
        assert row["accession_no"] == case.accession_no
        assert row["hn"] == case.hn
        assert row["patient_name"] == "Somchai Jaidee"
        assert row["hospital"] == case.hospital.name
        assert row["test"]["name"] == outlab.test.name

        batch = {row["id"] for row in admin_client.get("/nongyne-stains/registered-queue").json()}
        assert inhouse.id in batch
        assert outlab.id not in batch

    def test_cancelled_case_is_left_out(self, db, admin_user, admin_client):
        registrar, _ = admin_user
        stain = _nongyne_stain(db, _nongyne_case(db, registrar.id, cancelled=True), _ihc(db))
        ids = {row["id"] for row in admin_client.get("/nongyne-stains/pending-outlab").json()}
        assert stain.id not in ids


class TestOutlabRun:
    def test_send_and_receive_a_mixed_run(self, db, admin_user, admin_client):
        registrar, _ = admin_user
        test = _ihc(db)
        s_case, s_stain = _surgical_stain(db, registrar.id, test)
        n_case = _nongyne_case(db, registrar.id)
        n_stain = _nongyne_stain(db, n_case, test)

        # One shipment carries both case types.
        r = admin_client.post(RUNS, json={
            "destination_lab": "Reference Lab",
            "stain_ids": [s_stain.id],
            "nongyne_stain_ids": [n_stain.id],
            "tracking_number": "TRK-1",
        })
        assert r.status_code == 200, r.text
        run_id = r.json()["id"]
        assert {d["case_type"] for d in r.json()["details"]} == {"surgical", "nongyne"}

        sent = _fresh(db, NongyneCytologyStain, n_stain.id)
        assert (sent.status, sent.ready_at) == ("sent", None)
        assert _fresh(db, SurgicalBlockStain, s_stain.id).status == "sent"
        queue = {row["id"] for row in admin_client.get("/nongyne-stains/pending-outlab").json()}
        assert n_stain.id not in queue

        run = _run(admin_client, run_id)
        by_type = {d["case_type"]: d for d in run["details"]}
        n_detail = by_type["nongyne"]
        assert n_detail["nongyne_stain_id"] == n_stain.id and n_detail["stain_id"] is None
        assert n_detail["accession_no"] == n_case.accession_no
        assert n_detail["hn"] == n_case.hn
        assert n_detail["patient_name"] == "Somchai Jaidee"
        assert n_detail["block_code"] is None and n_detail["block_id"] is None
        assert n_detail["stain_order"]["test"]["name"] == test.name
        # The surgical row now carries hn too (it was computed but dropped before).
        assert by_type["surgical"]["hn"] == s_case.hn
        assert by_type["surgical"]["stain_id"] == s_stain.id

        # Receiving only the non-gyne slide: readable now, run partly back.
        r = admin_client.patch(f"{RUNS}/{run_id}/receive-details", json={"detail_ids": [n_detail["id"]]})
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "partial"
        back = _fresh(db, NongyneCytologyStain, n_stain.id)
        assert back.status == "stained" and back.ready_at is not None
        assert _fresh(db, SurgicalBlockStain, s_stain.id).status == "sent"

        # A slide of it is back from the lab: the run is no longer undoable.
        r = admin_client.delete(f"{RUNS}/{run_id}")
        assert r.status_code == 409
        assert "already been received" in r.json()["detail"]
        kept = _fresh(db, NongyneCytologyStain, n_stain.id)
        assert kept.status == "stained" and kept.ready_at is not None

    def test_deleting_a_run_still_out_puts_every_slide_back_in_the_queue(
        self, db, admin_user, admin_client
    ):
        registrar, _ = admin_user
        test = _ihc(db)
        _, s_stain = _surgical_stain(db, registrar.id, test)
        n_stain = _nongyne_stain(db, _nongyne_case(db, registrar.id), test)
        run_id = admin_client.post(RUNS, json={
            "destination_lab": "Reference Lab",
            "stain_ids": [s_stain.id],
            "nongyne_stain_ids": [n_stain.id],
        }).json()["id"]

        assert admin_client.delete(f"{RUNS}/{run_id}").status_code == 200

        n_again = _fresh(db, NongyneCytologyStain, n_stain.id)
        assert (n_again.status, n_again.ready_at) == ("pending", None)
        assert _fresh(db, SurgicalBlockStain, s_stain.id).status == "pending"

    def test_empty_run_is_refused(self, admin_client):
        r = admin_client.post(RUNS, json={"destination_lab": "Reference Lab"})
        assert r.status_code == 400

    def test_unkeyed_by_hn_lists_nongyne_slides(self, db, admin_user, admin_client):
        registrar, _ = admin_user
        case = _nongyne_case(db, registrar.id)
        stain = _nongyne_stain(db, case, _ihc(db))
        r = admin_client.post(RUNS, json={"destination_lab": "Reference Lab", "nongyne_stain_ids": [stain.id]})
        assert r.status_code == 200, r.text

        body = admin_client.get(f"{RUNS}/pending-by-hn").json()
        entry = body[case.hn]
        assert entry["patient_name"] == "Somchai Jaidee"
        (item,) = entry["items"]
        assert (item["case_type"], item["accession_no"], item["block_code"]) == ("nongyne", case.accession_no, None)

        # Keying it in HosXP takes it off the list, through the shared endpoint.
        r = admin_client.patch(f"/surgical-block-stains/outlab-run-details/{item['id']}/hosxp-key", json={"keyed": True})
        assert r.status_code == 200, r.text
        assert case.hn not in admin_client.get(f"{RUNS}/pending-by-hn").json()

    @pytest.mark.parametrize("both", [False, True])
    def test_a_detail_names_exactly_one_slide(self, db, admin_user, both):
        registrar, _ = admin_user
        run = SurgicalOutlabRun(run_no=f"OUTLAB-{uuid.uuid4().hex[:8]}", destination_lab="Reference Lab")
        db.add(run)
        db.commit()
        detail = SurgicalOutlabRunDetail(outlab_run_id=run.id)
        if both:
            test = _ihc(db)
            _, s_stain = _surgical_stain(db, registrar.id, test)
            n_stain = _nongyne_stain(db, _nongyne_case(db, registrar.id), test)
            detail.stain_id, detail.nongyne_stain_id = s_stain.id, n_stain.id
        db.add(detail)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()


class TestTat:
    def test_nongyne_request_counts_its_outlab_round(self, db, admin_user):
        registrar, _ = admin_user
        case = _nongyne_case(db, registrar.id)
        t = _ihc(db)
        # Ordered Mon 1 Nov 2021, sent Tue 2, back Thu 4, signed and published Fri 5.
        out = _nongyne_stain(db, case, t, status="completed")
        out.created_at = datetime(2021, 11, 1, 9)
        out.ready_at = datetime(2021, 11, 4, 9)
        out.reported_at = out.released_at = datetime(2021, 11, 5, 9)
        waiting = _nongyne_stain(db, case, t, status="sent", slide_no=2)
        run = SurgicalOutlabRun(
            run_no=f"OUTLAB-{uuid.uuid4().hex[:8]}", destination_lab="Lab-TAT", sent_at=datetime(2021, 11, 2, 9)
        )
        db.add(run)
        db.flush()
        db.add(SurgicalOutlabRunDetail(
            outlab_run_id=run.id, nongyne_stain_id=out.id, received_at=datetime(2021, 11, 4, 9)
        ))
        db.add(SurgicalOutlabRunDetail(outlab_run_id=run.id, nongyne_stain_id=waiting.id))
        db.commit()

        data = get_ihc_tat(db, datetime(2021, 11, 1).date(), datetime(2021, 11, 30).date(), "nongyne")
        (req,) = [r for r in data["requests"] if r["case_id"] == case.id]
        assert (req["source"], req["lab"], req["outlab_days"]) == ("outlab", "Lab-TAT", 2.0)

        # The marker still out shows as at the outlab, with where it went.
        open_case = next(r for r in get_ihc_outstanding(db, "nongyne") if r["case_id"] == case.id)
        assert open_case["stage"] == "sent"
        assert open_case["lab"] == "Lab-TAT"
