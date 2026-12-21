"""Tests for app/crud/tissue_processing.py — run-number generation, the
grossed-status guard on run creation, the block_ids diff logic in update_run,
and complete_processing_run's processed/missing block handling."""

import uuid
from datetime import datetime

import pytest
from fastapi import HTTPException

from app.crud.tissue_processing import (
    generate_run_number,
    create_processing_run,
    get_pending_blocks_tree,
    update_run,
    update_run_status,
    complete_processing_run,
    create_processor_machine,
    update_processor_machine,
    delete_processor_machine,
)
from app.schemas.tissue_processing import (
    TissueProcessingRunCreate,
    TissueProcessingRunUpdate,
    TissueProcessingRunEdit,
    ProcessorMachineCreate,
    ProcessorMachineUpdate,
)
from app.models.tissue_processing import TissueProcessingRun, TissueProcessingItem
from app.models.surgical_block import SurgicalBlock

from tests.conftest import _make_user
from tests.factories import make_signable_case, make_block


class TestGenerateRunNumber:
    def test_first_run_of_the_day(self, db):
        db.query(TissueProcessingItem).delete()
        db.query(TissueProcessingRun).delete()
        db.commit()
        assert generate_run_number(db).endswith("-01")


class TestCreateProcessingRun:
    def test_rejects_blocks_not_grossed(self, db, admin_user):
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        block = make_block(db, specimen.id, status="processing")  # not "grossed"

        with pytest.raises(HTTPException) as exc:
            create_processing_run(
                db,
                TissueProcessingRunCreate(
                    processor_name="Machine-1", program_name="Program-1",
                    start_at=datetime.now(), block_ids=[block.id], created_by_id=registrar.id,
                ),
            )
        assert exc.value.status_code == 400

    def test_creates_run_items_and_marks_blocks_processing(self, db, admin_user):
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        block = make_block(db, specimen.id, status="grossed")

        run = create_processing_run(
            db,
            TissueProcessingRunCreate(
                processor_name="Machine-1", program_name="Program-1",
                start_at=datetime.now(), block_ids=[block.id], created_by_id=registrar.id,
            ),
        )

        assert run.block_in_total == 1
        item = db.query(TissueProcessingItem).filter(TissueProcessingItem.run_id == run.id).first()
        assert item.block_id == block.id
        assert item.status == "in_machine"
        db.refresh(block)
        assert block.status == "processing"


class TestPendingBlocksTree:
    def test_only_grossed_blocks_included(self, db, admin_user):
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        grossed = make_block(db, specimen.id, block_no=1, status="grossed")
        processing = make_block(db, specimen.id, block_no=2, status="processing")

        tree = get_pending_blocks_tree(db)
        case_node = next((c for c in tree if c["code"] == case.accession_no), None)
        assert case_node is not None
        ids_in_tree = {child["id"] for child in case_node["children"]}
        assert grossed.id in ids_in_tree
        assert processing.id not in ids_in_tree


class TestUpdateRun:
    def test_adding_block_creates_item_and_marks_processing(self, db, admin_user):
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        block1 = make_block(db, specimen.id, block_no=1, status="grossed")
        block2 = make_block(db, specimen.id, block_no=2, status="grossed")
        run = create_processing_run(
            db,
            TissueProcessingRunCreate(
                processor_name="M1", program_name="P1", start_at=datetime.now(),
                block_ids=[block1.id], created_by_id=registrar.id,
            ),
        )

        updated = update_run(db, run.id, TissueProcessingRunEdit(block_ids=[block1.id, block2.id]))

        assert updated.block_in_total == 2
        db.refresh(block2)
        assert block2.status == "processing"
        item2 = db.query(TissueProcessingItem).filter(
            TissueProcessingItem.run_id == run.id, TissueProcessingItem.block_id == block2.id
        ).first()
        assert item2 is not None

    def test_removing_block_deletes_item_and_reverts_to_grossed(self, db, admin_user):
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        block1 = make_block(db, specimen.id, block_no=1, status="grossed")
        block2 = make_block(db, specimen.id, block_no=2, status="grossed")
        run = create_processing_run(
            db,
            TissueProcessingRunCreate(
                processor_name="M1", program_name="P1", start_at=datetime.now(),
                block_ids=[block1.id, block2.id], created_by_id=registrar.id,
            ),
        )

        update_run(db, run.id, TissueProcessingRunEdit(block_ids=[block1.id]))

        db.refresh(block2)
        assert block2.status == "grossed"
        assert db.query(TissueProcessingItem).filter(
            TissueProcessingItem.run_id == run.id, TissueProcessingItem.block_id == block2.id
        ).count() == 0

    def test_missing_run_returns_none(self, db):
        assert update_run(db, 999999, TissueProcessingRunEdit(remark="x")) is None

    def test_only_a_grossed_block_can_be_added(self, db, admin_user):
        run, _stored, _other = _completed_run(db, admin_user[0].id)
        _case_, specimen = make_signable_case(db, registrar_id=admin_user[0].id)
        waiting = make_block(db, specimen.id, block_no=1, status="grossed")
        stained = make_block(db, specimen.id, block_no=2, status="stained")
        open_run = _open_run(db, admin_user[0].id, waiting)

        with pytest.raises(HTTPException) as exc:
            update_run(db, open_run.id, TissueProcessingRunEdit(block_ids=[waiting.id, stained.id]))

        assert exc.value.status_code == 400
        db.rollback()
        db.refresh(stained)
        assert stained.status == "stained"


def _open_run(db, user_id, *blocks):
    return create_processing_run(
        db,
        TissueProcessingRunCreate(
            processor_name="M1", program_name="P1", start_at=datetime.now(),
            block_ids=[b.id for b in blocks], created_by_id=user_id,
        ),
    )


def _completed_run(db, user_id):
    """A completed run of two blocks that are in storage by now."""
    _case_, specimen = make_signable_case(db, registrar_id=user_id)
    blocks = [make_block(db, specimen.id, block_no=n, status="grossed") for n in (1, 2)]
    run = _open_run(db, user_id, *blocks)
    complete_processing_run(db, run.id, user_id)
    for block in blocks:
        block.status = "stored"
    db.commit()
    return run, blocks[0], blocks[1]


class TestCompletedRun:
    """Its blocks are embedded, cut or stored by now. Taking one out set it
    back to "grossed" — and a grossed block can be deleted, even from a
    signed-out case."""

    def test_block_list_is_fixed(self, db, admin_user):
        run, kept, dropped = _completed_run(db, admin_user[0].id)
        _case_, specimen = make_signable_case(db, registrar_id=admin_user[0].id)
        late = make_block(db, specimen.id, block_no=1, status="grossed")

        for block_ids in ([kept.id], [kept.id, dropped.id, late.id]):
            with pytest.raises(HTTPException) as exc:
                update_run(db, run.id, TissueProcessingRunEdit(block_ids=block_ids))
            assert exc.value.status_code == 400
            db.rollback()

        for block in (kept, dropped, late):
            db.refresh(block)
        assert [kept.status, dropped.status, late.status] == ["stored", "stored", "grossed"]

    def test_the_rest_can_still_be_corrected(self, db, admin_user):
        run, block1, block2 = _completed_run(db, admin_user[0].id)

        updated = update_run(
            db, run.id,
            TissueProcessingRunEdit(remark="Machine name fixed", processor_name="M2", block_ids=[block2.id, block1.id]),
        )

        assert (updated.remark, updated.processor_name, updated.status) == ("Machine name fixed", "M2", "completed")

    @pytest.mark.parametrize("status", ["completed", "processing"])
    def test_cannot_be_completed_again_or_reopened(self, db, admin_user, status):
        run, block1, _block2 = _completed_run(db, admin_user[0].id)

        with pytest.raises(HTTPException) as exc:
            update_run_status(db, run.id, status=status, user_id=admin_user[0].id, confirmed_block_ids=[])

        assert exc.value.status_code == 400
        db.rollback()
        db.refresh(block1)
        db.refresh(run)
        assert (block1.status, run.status) == ("stored", "completed")


class TestRunRoles:
    """The Tissue Processing page's roles write; other internal staff read."""

    def test_register_cannot_write_a_run(self, db, client, admin_user):
        user, password = _make_user(db, f"u_{uuid.uuid4().hex[:10]}", "TestPass1!", ["register"])
        client.post("/auth/login", data={"username": user.username, "password": password})
        run, _b1, _b2 = _completed_run(db, admin_user[0].id)

        assert client.patch(f"/tissue-processing/{run.id}", json={"remark": "x"}).status_code == 403
        assert client.patch(f"/tissue-processing/{run.id}/status", json={"status": "completed"}).status_code == 403
        assert client.get(f"/tissue-processing/{run.id}").status_code == 200


class TestCompleteProcessingRun:
    def test_all_confirmed_marks_processed(self, db, admin_user):
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        block = make_block(db, specimen.id, status="grossed")
        run = create_processing_run(
            db,
            TissueProcessingRunCreate(
                processor_name="M1", program_name="P1", start_at=datetime.now(),
                block_ids=[block.id], created_by_id=registrar.id,
            ),
        )

        result = complete_processing_run(db, run.id, user_id=registrar.id, confirmed_block_ids=[block.id])

        assert result.status == "completed"
        db.refresh(block)
        assert block.status == "processed"
        item = db.query(TissueProcessingItem).filter(TissueProcessingItem.run_id == run.id).first()
        assert item.status == "completed"
        db.refresh(case)
        assert case.is_processed is True
        assert case.status == "processed"

    def test_missing_confirmed_block_reverts_to_grossed(self, db, admin_user):
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        block = make_block(db, specimen.id, status="grossed")
        run = create_processing_run(
            db,
            TissueProcessingRunCreate(
                processor_name="M1", program_name="P1", start_at=datetime.now(),
                block_ids=[block.id], created_by_id=registrar.id,
            ),
        )

        complete_processing_run(db, run.id, user_id=registrar.id, confirmed_block_ids=[])

        db.refresh(block)
        assert block.status == "grossed"  # missing -> sent back, not "processed"
        item = db.query(TissueProcessingItem).filter(TissueProcessingItem.run_id == run.id).first()
        assert item.status == "missing"

    def test_confirmed_id_from_outside_the_run_is_ignored(self, db, admin_user):
        """A block scanned at the process-out station that isn't part of this run
        must not be promoted to "processed" — that's how blocks that never went
        into a processor turned up in the Embedding pending list."""
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        in_run = make_block(db, specimen.id, block_no=1, status="grossed")
        stranger = make_block(db, specimen.id, block_no=2, status="grossed")
        run = create_processing_run(
            db,
            TissueProcessingRunCreate(
                processor_name="M1", program_name="P1", start_at=datetime.now(),
                block_ids=[in_run.id], created_by_id=registrar.id,
            ),
        )

        complete_processing_run(
            db, run.id, user_id=registrar.id, confirmed_block_ids=[in_run.id, stranger.id]
        )

        db.refresh(in_run)
        db.refresh(stranger)
        assert in_run.status == "processed"
        assert stranger.status == "grossed"

    def test_no_confirmed_ids_treats_all_as_processed(self, db, admin_user):
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        block = make_block(db, specimen.id, status="grossed")
        run = create_processing_run(
            db,
            TissueProcessingRunCreate(
                processor_name="M1", program_name="P1", start_at=datetime.now(),
                block_ids=[block.id], created_by_id=registrar.id,
            ),
        )

        complete_processing_run(db, run.id, user_id=registrar.id)  # confirmed_block_ids=None

        db.refresh(block)
        assert block.status == "processed"

    def test_missing_run_returns_none(self, db):
        assert complete_processing_run(db, 999999) is None


class TestUpdateRunStatus:
    def test_completed_status_routes_to_complete_processing_run(self, db, admin_user):
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        block = make_block(db, specimen.id, status="grossed")
        run = create_processing_run(
            db,
            TissueProcessingRunCreate(
                processor_name="M1", program_name="P1", start_at=datetime.now(),
                block_ids=[block.id], created_by_id=registrar.id,
            ),
        )

        result = update_run_status(db, run.id, status="completed", user_id=registrar.id)

        assert result.status == "completed"
        assert result.completed_at is not None

    def test_other_status_just_sets_field(self, db, admin_user):
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        block = make_block(db, specimen.id, status="grossed")
        run = create_processing_run(
            db,
            TissueProcessingRunCreate(
                processor_name="M1", program_name="P1", start_at=datetime.now(),
                block_ids=[block.id], created_by_id=registrar.id,
            ),
        )

        result = update_run_status(db, run.id, status="paused")

        assert result.status == "paused"
        assert result.completed_at is None


class TestProcessorMachineCrud:
    def test_create_update_delete(self, db):
        machine = create_processor_machine(db, ProcessorMachineCreate(name="Leica ASP300"))
        assert machine.id is not None

        updated = update_processor_machine(db, machine.id, ProcessorMachineUpdate(is_active=False))
        assert updated.is_active is False

        assert delete_processor_machine(db, machine.id) is True
        assert delete_processor_machine(db, machine.id) is False  # already gone
