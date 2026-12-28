"""What lab work entered late, or undone, may still change on a case.

* Recording a staining run doesn't re-open a case that is closed or waiting
  for the approver.
* A slide's record is taken back only to undo a mistake just made.
* An IHC result that went out with a report is changed by an addendum, and
  every change of one is in the audit log.
"""

import uuid
from datetime import timedelta

import pytest

from app.crud.nongyne_ihc import upsert_nongyne_result
from app.enums.case_states import SURGICAL_CONTENT_LOCKED
from app.models.audit_log import AuditLog
from app.models.ihc_marker_extra_field import IHCMarkerExtraField
from app.models.ihc_result import IHCResult
from app.models.nongyne_cyto_report import NongyneCytoReport
from app.models.nongyne_cyto_stain import NongyneCytologyStain
from app.models.nongyne_diagnosis import NongyneDiagnosis
from app.models.slide_storage import SlideStorageDetail
from app.models.surgical_block import SurgicalBlock
from app.models.surgical_block_stain import SurgicalBlockStain, SurgicalStainRun
from app.models.surgical_case import SurgicalCase
from app.models.surgical_diagnosis import SurgicalDiagnosis
from app.schemas.ihc import NongyneIHCResultUpsert
from app.utils.time import local_now

from tests.factories import (
    make_anatomical_pathology_test,
    make_bare_nongyne_case,
    make_block,
    make_block_stain,
    make_signable_case,
)

LOCKED = sorted(SURGICAL_CONTENT_LOCKED)


def _he(db):
    return make_anatomical_pathology_test(db, category="Histochem", system_code="HE_ROUTINE", name="H&E")


def _ihc(db):
    return make_anatomical_pathology_test(db, category="IHC", name=f"IHC-{uuid.uuid4().hex[:6]}")


def _slide(db, user_id, test, case_status="registered", status="pending"):
    case, specimen = make_signable_case(db, registrar_id=user_id)
    block = make_block(db, specimen.id, status="sectioned")
    stain = make_block_stain(db, block.id, test.id, status=status)
    _set_status(db, case, case_status)
    return case, specimen, block, stain


def _set_status(db, case, status):
    case.status = status
    db.commit()


def _fresh(db, model, pk):
    db.expire_all()
    return db.get(model, pk)


def _run(client, *stains):
    r = client.post("/stain-runs", json={"stain_ids": [s.id for s in stains]})
    assert r.status_code == 200, r.text
    return r.json()["id"]


class TestStainRunOnAClosedCase:
    @pytest.mark.parametrize("status", LOCKED)
    def test_the_case_keeps_its_status(self, db, admin_user, admin_client, status):
        case, _, _, stain = _slide(db, admin_user[0].id, _he(db), case_status=status)

        run_id = _run(admin_client, stain)
        r = admin_client.patch(f"/stain-runs/{run_id}/status", params={"status": "completed"})
        assert r.status_code == 200, r.text

        after = _fresh(db, SurgicalCase, case.id)
        assert after.status == status
        assert after.is_slide_prepped is True  # the milestone itself is still recorded
        assert _fresh(db, SurgicalBlockStain, stain.id).status in ("stained", "completed")

    def test_an_open_case_still_moves_on(self, db, admin_user, admin_client):
        case, _, _, stain = _slide(db, admin_user[0].id, _he(db), case_status="sectioned")
        _run(admin_client, stain)
        assert _fresh(db, SurgicalCase, case.id).status == "stained"

    @pytest.mark.parametrize("status", LOCKED)
    def test_ordering_ihc_does_not_move_it_either(self, db, admin_user, admin_client, status):
        case, _, block, _ = _slide(db, admin_user[0].id, _he(db), case_status=status, status="stained")
        r = admin_client.post(
            "/surgical-block-stains", json={"block_id": block.id, "test_id": _ihc(db).id, "slide_no": 1}
        )
        assert r.status_code == 200, r.text
        assert _fresh(db, SurgicalCase, case.id).status == status

    def test_a_cancelled_case_leaves_the_stain_queue_a_signed_out_one_stays(self, db, admin_user, admin_client):
        """Its slides can still be pending for an addendum."""
        marker = _ihc(db)
        _slide(db, admin_user[0].id, marker, case_status="cancelled")
        kept = [
            _slide(db, admin_user[0].id, marker, case_status=status)[0].accession_no
            for status in ("signed out", "sectioned")
        ]

        queue = admin_client.get("/surgical-block-stains/pending-tree", params={"test_id": marker.id}).json()

        assert sorted(case["title"] for case in queue) == sorted(kept)


class TestUndoingAStainRun:
    def _refused(self, db, client, run_id, stain, why):
        r = client.delete(f"/surgical-block-stains/runs/{run_id}")
        assert r.status_code == 409, r.text
        assert why in r.json()["detail"]
        assert _fresh(db, SurgicalStainRun, run_id) is not None
        assert _fresh(db, SurgicalBlockStain, stain.id).status != "pending"

    def test_a_mistake_just_made_is_undone(self, db, admin_user, admin_client):
        _, _, _, stain = _slide(db, admin_user[0].id, _he(db), case_status="sectioned")
        run_id = _run(admin_client, stain)

        assert admin_client.delete(f"/surgical-block-stains/runs/{run_id}").status_code == 200

        assert _fresh(db, SurgicalStainRun, run_id) is None
        assert _fresh(db, SurgicalBlockStain, stain.id).status == "pending"

    @pytest.mark.parametrize("status", LOCKED)
    def test_not_on_a_closed_case(self, db, admin_user, admin_client, status):
        case, _, _, stain = _slide(db, admin_user[0].id, _he(db), case_status="sectioned")
        run_id = _run(admin_client, stain)
        _set_status(db, _fresh(db, SurgicalCase, case.id), status)

        self._refused(db, admin_client, run_id, stain, f"the case is {status}")

    def test_not_once_dispatched(self, db, admin_user, admin_client):
        case, _, _, stain = _slide(db, admin_user[0].id, _he(db), case_status="sectioned")
        run_id = _run(admin_client, stain)
        _set_status(db, _fresh(db, SurgicalCase, case.id), "slide sent")

        self._refused(db, admin_client, run_id, stain, "already sent to the pathologist")

    def test_a_special_stain_ordered_after_dispatch_still_is(self, db, admin_user, admin_client):
        _, _, _, stain = _slide(db, admin_user[0].id, _ihc(db), case_status="slide sent")
        run_id = _run(admin_client, stain)

        assert admin_client.delete(f"/surgical-block-stains/runs/{run_id}").status_code == 200

    def test_not_once_reported_or_filed(self, db, admin_user, admin_client):
        _, _, _, reported = _slide(db, admin_user[0].id, _ihc(db), case_status="sectioned")
        reported_run = _run(admin_client, reported)
        _fresh(db, SurgicalBlockStain, reported.id).reported_at = local_now()
        db.commit()
        self._refused(db, admin_client, reported_run, reported, "already been read")

        _, _, _, filed = _slide(db, admin_user[0].id, _ihc(db), case_status="sectioned")
        filed_run = _run(admin_client, filed)
        db.add(SlideStorageDetail(stain_id=filed.id, discard_status=True))
        db.commit()
        self._refused(db, admin_client, filed_run, filed, "filed in slide storage")


class TestRemovingAStainOrder:
    def _delete(self, client, stain):
        return client.delete(f"/surgical-block-stains/{stain.id}")

    def test_an_order_nobody_started_is_removed(self, db, admin_user, admin_client):
        _, _, _, stain = _slide(db, admin_user[0].id, _ihc(db))
        assert self._delete(admin_client, stain).status_code == 200
        assert _fresh(db, SurgicalBlockStain, stain.id) is None

    @pytest.mark.parametrize("status", ["sent", "stained", "completed"])
    def test_not_once_work_started(self, db, admin_user, admin_client, status):
        _, _, _, stain = _slide(db, admin_user[0].id, _ihc(db), status=status)
        r = self._delete(admin_client, stain)
        assert r.status_code == 400
        assert status in r.json()["detail"]
        assert _fresh(db, SurgicalBlockStain, stain.id) is not None

    def test_setting_it_back_to_pending_is_no_way_round(self, db, admin_user, admin_client):
        """PUT takes any status, so the record of the work counts too."""
        user_id = admin_user[0].id
        _, _, _, in_run = _slide(db, user_id, _ihc(db), case_status="sectioned")
        _run(admin_client, in_run)
        _, _, _, reported = _slide(db, user_id, _ihc(db))
        reported.reported_at = local_now()
        _, _, _, filed = _slide(db, user_id, _ihc(db))
        db.add(SlideStorageDetail(stain_id=filed.id))
        db.commit()

        for stain, why in ((in_run, "run"), (reported, "reported"), (filed, "storage")):
            put = admin_client.put(f"/surgical-block-stains/{stain.id}", json={"status": "pending"})
            assert put.status_code == 200, put.text
            r = self._delete(admin_client, stain)
            assert r.status_code == 400, why
            assert why in r.json()["detail"]


class TestRemovingABlock:
    def _block(self, db, user_id, **slide):
        _, specimen = make_signable_case(db, registrar_id=user_id)
        block = make_block(db, specimen.id)  # tissue workflow off: stays "grossed"
        stain = make_block_stain(db, block.id, _he(db).id, status=slide.pop("status", "pending"))
        for k, v in slide.items():
            setattr(stain, k, v)
        db.commit()
        return block

    @pytest.mark.parametrize("slide", [
        {"status": "stained"}, {"status": "sent"}, {"status": "completed"}, {"printed_at": local_now()},
    ], ids=["stained", "sent", "completed", "sticker-printed-before"])
    def test_not_with_a_slide_already_made(self, db, admin_user, admin_client, slide):
        block = self._block(db, admin_user[0].id, **slide)
        r = admin_client.delete(f"/surgical-blocks/{block.id}")
        assert r.status_code == 400, r.text
        assert _fresh(db, SurgicalBlock, block.id) is not None

    def test_with_an_untouched_slide_it_is(self, db, admin_user, admin_client):
        block = self._block(db, admin_user[0].id)
        assert admin_client.delete(f"/surgical-blocks/{block.id}").status_code == 200


# ── IHC results ───────────────────────────────────────────────────────────────


def _audit(db, resource_type, resource_id, column):
    """[(action, old, new)] for one column of one row, oldest first."""
    db.expire_all()
    rows = (
        db.query(AuditLog)
        .filter(AuditLog.resource_type == resource_type, AuditLog.resource_id == resource_id)
        .order_by(AuditLog.id)
    )
    return [(r.action, (r.old_values or {}).get(column), (r.new_values or {}).get(column)) for r in rows]


class TestSurgicalIHCResults:
    def _reported(self, db, user_id, client):
        """A saved ER result, with one extra field value."""
        marker = _ihc(db)
        case, specimen, _, _ = _slide(db, user_id, marker, case_status="pending diagnosis", status="stained")
        field = IHCMarkerExtraField(ap_test_id=marker.id, field_key="intensity", label="Intensity", field_type="text")
        db.add(field)
        db.commit()
        result = {"surgical_specimen_id": specimen.id, "ap_test_id": marker.id, "selected_option": "Positive"}
        extra = {"surgical_specimen_id": specimen.id, "field_id": field.id, "value": "Strong"}
        saved = client.put("/ihc/results", json=result)
        assert saved.status_code == 200, saved.text
        saved_extra = client.put("/ihc/result-extra-values", json=extra)
        assert saved_extra.status_code == 200, saved_extra.text
        return case, result, extra, saved.json()["id"], saved_extra.json()["id"]

    @pytest.mark.parametrize("status", LOCKED)
    def test_locked_with_the_report(self, db, admin_user, pathologist_client, status):
        case, result, extra, result_id, _ = self._reported(db, admin_user[0].id, pathologist_client)
        _set_status(db, _fresh(db, SurgicalCase, case.id), status)

        for r in (
            pathologist_client.put("/ihc/results", json={**result, "selected_option": "Negative"}),
            pathologist_client.put("/ihc/result-extra-values", json={**extra, "value": "Weak"}),
            pathologist_client.put("/ihc/result-extra-values", json={**extra, "value": None}),
            pathologist_client.delete(f"/ihc/results/{result_id}"),
        ):
            assert r.status_code == 423, r.text
            assert "IHC" in r.json()["detail"]
        kept = _fresh(db, IHCResult, result_id)
        assert kept.selected_option == "Positive"

    def test_an_addendum_draft_opens_it(self, db, admin_user, pathologist_client):
        case, result, _, result_id, _ = self._reported(db, admin_user[0].id, pathologist_client)
        _set_status(db, _fresh(db, SurgicalCase, case.id), "signed out")
        db.add(SurgicalDiagnosis(case_id=case.id, status="draft"))
        db.commit()

        r = pathologist_client.put("/ihc/results", json={**result, "selected_option": "Negative"})

        assert r.status_code == 200, r.text
        assert _fresh(db, IHCResult, result_id).selected_option == "Negative"

    def test_every_change_is_in_the_audit_log(self, db, admin_user, pathologist_client):
        _, result, extra, result_id, extra_id = self._reported(db, admin_user[0].id, pathologist_client)

        pathologist_client.put("/ihc/results", json={**result, "selected_option": "Negative"})
        pathologist_client.put("/ihc/result-extra-values", json={**extra, "value": "Weak"})
        pathologist_client.put("/ihc/result-extra-values", json={**extra, "value": ""})
        assert pathologist_client.delete(f"/ihc/results/{result_id}").status_code == 204

        assert _audit(db, "IHCResult", result_id, "selected_option") == [
            ("CREATE", None, None),  # the row first, then what was picked
            ("UPDATE", None, "Positive"),
            ("UPDATE", "Positive", "Negative"),
            ("DELETE", "Negative", None),
        ]
        assert _audit(db, "IHCResultExtraValue", extra_id, "value") == [
            ("CREATE", None, "Strong"),
            ("UPDATE", "Strong", "Weak"),
            ("DELETE", "Weak", None),
        ]

    def test_a_missing_result_is_404(self, pathologist_client):
        assert pathologist_client.delete("/ihc/results/999999999").status_code == 404
        assert pathologist_client.delete("/ihc/nongyne-results/999999999").status_code == 404


class TestNongyneIHCResults:
    def _published(self, db, user_id, **result):
        """A published case, the given result saved before its report."""
        case = make_bare_nongyne_case(db, registrar_id=user_id)
        marker = _ihc(db)
        db.add(NongyneCytologyStain(case_id=case.id, test_id=marker.id, slide_no=1, status="stained"))
        db.commit()
        saved = upsert_nongyne_result(
            db, NongyneIHCResultUpsert(case_id=case.id, ap_test_id=marker.id, **result)
        ) if result else None
        if "numeric_value" in result:
            # A number with no option beside it: rows from before saving an
            # option that takes none cleared it.
            saved.numeric_value = result["numeric_value"]
            db.commit()
        db.add(NongyneCytoReport(
            case_id=case.id, pathologist_id=user_id, status="published",
            published_at=local_now() + timedelta(milliseconds=1),
        ))
        _set_status(db, case, "published")
        return case, {"case_id": case.id, "ap_test_id": marker.id}, saved

    @pytest.mark.parametrize("result", [
        {"selected_option": "Positive"}, {"numeric_value": 0}, {"note": "Focal"},
    ], ids=["option", "zero-percent", "note"])
    def test_a_published_result_is_locked(self, db, admin_user, pathologist_client, result):
        _, key, saved = self._published(db, admin_user[0].id, **result)

        for r in (
            pathologist_client.put("/ihc/nongyne-results", json={**key, "selected_option": "Negative"}),
            pathologist_client.delete(f"/ihc/nongyne-results/{saved.id}"),
        ):
            assert r.status_code == 423, r.text
            assert "addendum" in r.json()["detail"]

    def _draft(self, db, case, created_at):
        db.add(NongyneDiagnosis(
            case_id=case.id, diagnosis="x", entry_type="Addendum", diagnosis_order=2,
            status="draft", created_at=created_at,
        ))
        db.commit()

    def test_a_draft_left_over_from_before_the_report_does_not(self, db, admin_user, pathologist_client):
        case, key, _ = self._published(db, admin_user[0].id, selected_option="Positive")
        self._draft(db, case, local_now() - timedelta(minutes=5))

        r = pathologist_client.put("/ihc/nongyne-results", json={**key, "selected_option": "Negative"})

        assert r.status_code == 423

    def test_an_addendum_draft_opens_it(self, db, admin_user, pathologist_client):
        case, key, saved = self._published(db, admin_user[0].id, selected_option="Positive")
        self._draft(db, case, local_now() + timedelta(seconds=1))

        r = pathologist_client.put("/ihc/nongyne-results", json={**key, "selected_option": "Negative"})

        assert r.status_code == 200, r.text
        assert _audit(db, "NongyneIHCResult", saved.id, "selected_option") == [
            ("CREATE", None, "Positive"),
            ("UPDATE", "Positive", "Negative"),
        ]

    def test_a_result_that_came_back_after_the_report_can_be_entered_and_corrected(
        self, db, admin_user, pathologist_client
    ):
        _, key, _ = self._published(db, admin_user[0].id)

        first = pathologist_client.put("/ihc/nongyne-results", json={**key, "selected_option": "Positive"})
        again = pathologist_client.put("/ihc/nongyne-results", json={**key, "selected_option": "Negative"})

        assert (first.status_code, again.status_code) == (200, 200), (first.text, again.text)

    @pytest.mark.parametrize("status", ["cancelled", "pending_approval"])
    def test_not_at_all_when_cancelled_or_waiting_for_approval(self, db, admin_user, pathologist_client, status):
        case, key, _ = self._published(db, admin_user[0].id)
        _set_status(db, case, status)
        r = pathologist_client.put("/ihc/nongyne-results", json={**key, "selected_option": "Positive"})
        assert r.status_code == 423
