"""Tests for app/crud/slide_storage.py — slide storage/dispose lifecycle
across Surgical (H&E/IHC/Special), Gyne, and NonGyne stains."""

from datetime import datetime

import pytest
from fastapi import HTTPException

from app.crud.slide_storage import (
    generate_slide_storage_run_number,
    get_pending_storage_slides_tree,
    get_pending_gyne_slides_tree,
    get_pending_nongyne_slides_tree,
    create_slide_storage_run_batch,
    dispose_slide_details,
    dispose_slide_runs,
    delete_slide_storage_run,
)
from app.schemas.slide_storage import SlideStorageRunCreateBatch, SlideStorageDetailCreate
from app.utils.slide_barcode import (
    KIND_GYNE,
    KIND_SURGICAL,
    legacy_slide_qr_payload,
    pad_block_code,
    slide_label_code,
)
from app.models.slide_storage import SlideStorageDetail, SlideStorageRun
from app.utils.time import local_now
from app.crud.gyne_cyto_stain import create_stain as create_gyne_stain
from app.schemas.gyne_cyto_stain import GyneStainCreate
from app.crud.nongyne_cyto_stain import create_stain as create_nongyne_stain
from app.schemas.nongyne_cyto_stain import NongyneStainCreate
from app.models.surgical_report import ReportStatus, SurgicalReport

from tests.factories import (
    make_signable_case,
    make_block,
    make_block_stain,
    make_anatomical_pathology_test,
    make_bare_gyne_case,
    make_bare_nongyne_case,
)


class TestGenerateRunNumber:
    def test_first_run_of_the_day(self, db):
        db.query(SlideStorageDetail).delete()
        db.query(SlideStorageRun).delete()
        db.commit()
        assert generate_slide_storage_run_number(db).endswith("-001")


class TestPendingStorageSlidesTree:
    def test_default_tree_excludes_already_stored(self, db, admin_user):
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        block = make_block(db, specimen.id)
        already_stored = make_block_stain(db, block.id, status="stained")
        still_pending = make_block_stain(db, block.id, slide_no=2, status="stained")
        not_yet_stained = make_block_stain(db, block.id, slide_no=3, status="pending")

        create_slide_storage_run_batch(
            db,
            SlideStorageRunCreateBatch(
                user_id=registrar.id, items=[SlideStorageDetailCreate(stain_id=already_stored.id)]
            ),
        )

        tree = get_pending_storage_slides_tree(db)
        case_node = next((c for c in tree if c["id"] == case.id), None)
        assert case_node is not None
        ids_in_tree = {child["id"] for child in case_node["children"]}
        assert already_stored.id not in ids_in_tree  # already stored
        assert not_yet_stained.id not in ids_in_tree  # not stained yet
        assert still_pending.id in ids_in_tree  # stained, not yet stored

    def test_he_category_filters_by_system_code(self, db, admin_user):
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        block = make_block(db, specimen.id)
        he_test = make_anatomical_pathology_test(db, system_code="HE_ROUTINE", category="Histology")
        other_test = make_anatomical_pathology_test(db, category="IHC")
        he_stain = make_block_stain(db, block.id, test_id=he_test.id, status="stained")
        ihc_stain = make_block_stain(db, block.id, test_id=other_test.id, slide_no=2, status="stained")

        tree = get_pending_storage_slides_tree(db, stain_category="HE")
        case_node = next((c for c in tree if c["id"] == case.id), None)
        ids_in_tree = {child["id"] for child in case_node["children"]}

        assert he_stain.id in ids_in_tree
        assert ihc_stain.id not in ids_in_tree

    def test_slide_carries_the_barcode_its_sticker_prints(self, db, admin_user):
        """The scan box matches on `barcodes`, so it has to hold the exact QR
        payload generate_slide_sticker_pdf draws — the slide's own id."""
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        block = make_block(db, specimen.id)
        stain = make_block_stain(db, block.id, status="stained")

        tree = get_pending_storage_slides_tree(db)
        case_node = next(c for c in tree if c["id"] == case.id)
        node = next(child for child in case_node["children"] if child["id"] == stain.id)

        assert slide_label_code(KIND_SURGICAL, stain.id) in node["barcodes"]

    def test_slide_still_accepts_the_accession_block_stickers_in_the_drawers(
        self, db, admin_user
    ):
        """Slides filed before they carried ids have an accession+block QR on
        them. Scanning one used to report "not found" because the readable
        `code` label ("S26-1 A1 (H&E #1)") never contains the printed payload
        ("S26-1A01"), and it still has to resolve."""
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        block = make_block(db, specimen.id)
        stain = make_block_stain(db, block.id, status="stained")

        tree = get_pending_storage_slides_tree(db)
        case_node = next(c for c in tree if c["id"] == case.id)
        node = next(child for child in case_node["children"] if child["id"] == stain.id)

        padded = legacy_slide_qr_payload(
            case.accession_no, pad_block_code(block.block_code)
        )
        assert padded in node["barcodes"]
        # the unpadded code older stickers went out with still scans
        assert legacy_slide_qr_payload(case.accession_no, block.block_code) in node["barcodes"]
        assert padded not in node["code"]  # why matching on the label failed

    def test_barcodes_carry_the_lab_namespace_when_one_is_set(self, db, admin_user):
        """A sticker printed by an installation with a lab_code is namespaced,
        and the bare id keeps working so renaming the lab never orphans one."""
        from app.models.system_setting import SystemSetting

        master = (
            db.query(SystemSetting)
            .filter(SystemSetting.hospital_slug == "master")
            .first()
        )
        if master is None:
            master = SystemSetting(hospital_slug="master")
            db.add(master)
        master.lab_code = "BKK01"
        db.commit()
        try:
            registrar, _ = admin_user
            case, specimen = make_signable_case(db, registrar_id=registrar.id)
            block = make_block(db, specimen.id)
            stain = make_block_stain(db, block.id, status="stained")

            tree = get_pending_storage_slides_tree(db)
            case_node = next(c for c in tree if c["id"] == case.id)
            node = next(c for c in case_node["children"] if c["id"] == stain.id)

            assert f"BKK01-SBS-{stain.id}" in node["barcodes"]
            assert f"SBS-{stain.id}" in node["barcodes"]
        finally:
            master.lab_code = None
            db.commit()

    def test_cytology_slide_barcode_is_its_own_id(self, db, admin_user):
        """A cytology slide has no block, so the composite payload could only
        ever name the case — its id is what identifies the slide."""
        registrar, _ = admin_user
        case = make_bare_gyne_case(db, registrar_id=registrar.id)
        ap_test = make_anatomical_pathology_test(db)
        stain = create_gyne_stain(
            db, GyneStainCreate(case_id=case.id, test_id=ap_test.id, status="stained")
        )

        tree = get_pending_gyne_slides_tree(db)
        case_node = next(c for c in tree if c["id"] == case.id)
        node = next(child for child in case_node["children"] if child["id"] == stain.id)

        assert slide_label_code(KIND_GYNE, stain.id) in node["barcodes"]
        assert legacy_slide_qr_payload(case.accession_no, f"#{stain.slide_no}") in node["barcodes"]

    def test_gyne_tree_only_stained_and_not_stored(self, db, admin_user):
        registrar, _ = admin_user
        case = make_bare_gyne_case(db, registrar_id=registrar.id)
        ap_test = make_anatomical_pathology_test(db)
        stained = create_gyne_stain(db, GyneStainCreate(case_id=case.id, test_id=ap_test.id, status="stained"))

        tree = get_pending_gyne_slides_tree(db)
        case_node = next((c for c in tree if c["id"] == case.id), None)
        assert case_node is not None
        assert any(child["id"] == stained.id for child in case_node["children"])

    def test_special_category_matches_the_casing_admin_saves(self, db, admin_user):
        """Admin → master data saves the category as "Special Stain", while the
        seeded tests say "Histochem". A case-sensitive IN matched neither the
        former nor anything else, so the Special tab was permanently empty."""
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        block = make_block(db, specimen.id)
        admin_made = make_anatomical_pathology_test(
            db, category="Special Stain", name="AFB"
        )
        seeded = make_anatomical_pathology_test(db, category="Histochem", name="GMS")
        admin_stain = make_block_stain(
            db, block.id, test_id=admin_made.id, status="stained"
        )
        seeded_stain = make_block_stain(
            db, block.id, test_id=seeded.id, slide_no=2, status="stained"
        )

        tree = get_pending_storage_slides_tree(db, stain_category="Special")
        case_node = next((c for c in tree if c["id"] == case.id), None)
        assert case_node is not None
        ids_in_tree = {child["id"] for child in case_node["children"]}

        assert admin_stain.id in ids_in_tree
        assert seeded_stain.id in ids_in_tree

    def test_ihc_category_match_is_case_insensitive(self, db, admin_user):
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        block = make_block(db, specimen.id)
        ihc_test = make_anatomical_pathology_test(db, category="ihc", name="CK7")
        ihc_stain = make_block_stain(
            db, block.id, test_id=ihc_test.id, status="stained"
        )

        tree = get_pending_storage_slides_tree(db, stain_category="IHC")
        case_node = next((c for c in tree if c["id"] == case.id), None)
        assert case_node is not None
        assert ihc_stain.id in {child["id"] for child in case_node["children"]}

    def test_a_stored_cytology_slide_does_not_empty_the_surgical_tree(
        self, db, admin_user
    ):
        """A cytology storage row leaves stain_id NULL, and `id NOT IN (…, NULL)`
        is NULL rather than TRUE — so one stored gyne slide used to blank out
        every surgical category at once."""
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        block = make_block(db, specimen.id)
        surgical_stain = make_block_stain(db, block.id, status="stained")

        gyne_case = make_bare_gyne_case(db, registrar_id=registrar.id)
        ap_test = make_anatomical_pathology_test(db)
        gyne_stain = create_gyne_stain(
            db,
            GyneStainCreate(
                case_id=gyne_case.id, test_id=ap_test.id, status="stained"
            ),
        )
        # A "Gyne" batch routes stain_id into gyne_stain_id, leaving the
        # surgical stain_id column NULL on that row.
        create_slide_storage_run_batch(
            db,
            SlideStorageRunCreateBatch(
                user_id=registrar.id,
                stain_category="Gyne",
                items=[SlideStorageDetailCreate(stain_id=gyne_stain.id)],
            ),
        )
        assert (
            db.query(SlideStorageDetail)
            .filter(SlideStorageDetail.gyne_stain_id == gyne_stain.id)
            .one()
            .stain_id
            is None
        )

        tree = get_pending_storage_slides_tree(db)
        case_node = next((c for c in tree if c["id"] == case.id), None)
        assert case_node is not None
        assert surgical_stain.id in {child["id"] for child in case_node["children"]}


class TestCreateSlideStorageRunBatch:
    def test_surgical_batch_creates_stain_detail(self, db, admin_user):
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        block = make_block(db, specimen.id)
        stain = make_block_stain(db, block.id, status="stained")

        run = create_slide_storage_run_batch(
            db, SlideStorageRunCreateBatch(user_id=registrar.id, items=[SlideStorageDetailCreate(stain_id=stain.id)])
        )

        detail = db.query(SlideStorageDetail).filter(SlideStorageDetail.run_id == run.id).first()
        assert detail.stain_id == stain.id
        assert detail.gyne_stain_id is None
        assert detail.nongyne_stain_id is None

    def test_gyne_batch_creates_gyne_stain_detail(self, db, admin_user):
        registrar, _ = admin_user
        case = make_bare_gyne_case(db, registrar_id=registrar.id)
        ap_test = make_anatomical_pathology_test(db)
        stain = create_gyne_stain(db, GyneStainCreate(case_id=case.id, test_id=ap_test.id))

        run = create_slide_storage_run_batch(
            db,
            SlideStorageRunCreateBatch(
                user_id=registrar.id, stain_category="Gyne", items=[SlideStorageDetailCreate(stain_id=stain.id)]
            ),
        )

        detail = db.query(SlideStorageDetail).filter(SlideStorageDetail.run_id == run.id).first()
        assert detail.gyne_stain_id == stain.id
        assert detail.stain_id is None


class TestDisposeAndDeleteSlideStorage:
    def test_dispose_marks_discarded(self, db, admin_user):
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        block = make_block(db, specimen.id)
        stain = make_block_stain(db, block.id, status="stained")
        run = create_slide_storage_run_batch(
            db, SlideStorageRunCreateBatch(user_id=registrar.id, items=[SlideStorageDetailCreate(stain_id=stain.id)])
        )
        detail = db.query(SlideStorageDetail).filter(SlideStorageDetail.run_id == run.id).first()
        case.report_at = local_now()
        db.commit()

        result = dispose_slide_details(db, [detail.id], user_id=registrar.id)

        assert result[0].discard_status is True
        assert result[0].discard_by_id == registrar.id

    def test_delete_run_removes_details(self, db, admin_user):
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        block = make_block(db, specimen.id)
        stain = make_block_stain(db, block.id, status="stained")
        run = create_slide_storage_run_batch(
            db, SlideStorageRunCreateBatch(user_id=registrar.id, items=[SlideStorageDetailCreate(stain_id=stain.id)])
        )

        result = delete_slide_storage_run(db, run.id)

        assert result is True
        assert db.query(SlideStorageRun).filter(SlideStorageRun.id == run.id).first() is None
        assert db.query(SlideStorageDetail).filter(SlideStorageDetail.run_id == run.id).count() == 0

    def test_delete_missing_run_returns_false(self, db):
        assert delete_slide_storage_run(db, 999999) is False


def _stored_slide(db, user_id, kind):
    """(case, its storage detail) for a stored slide of each kind of case."""
    test = make_anatomical_pathology_test(db)
    if kind == "H&E":
        case, specimen = make_signable_case(db, registrar_id=user_id)
        stain = make_block_stain(db, make_block(db, specimen.id).id, test_id=test.id, status="stained")
    elif kind == "Gyne":
        case = make_bare_gyne_case(db, registrar_id=user_id)
        stain = create_gyne_stain(db, GyneStainCreate(case_id=case.id, test_id=test.id, status="stained"))
    else:
        case = make_bare_nongyne_case(db, registrar_id=user_id)
        stain = create_nongyne_stain(db, NongyneStainCreate(case_id=case.id, test_id=test.id, status="stained"))
    run = create_slide_storage_run_batch(
        db,
        SlideStorageRunCreateBatch(
            user_id=user_id, stain_category=kind, items=[SlideStorageDetailCreate(stain_id=stain.id)]
        ),
    )
    return case, db.query(SlideStorageDetail).filter_by(run_id=run.id).one()


@pytest.mark.parametrize("kind", ["H&E", "Gyne", "NonGyne"])
class TestWhatMayBeDisposed:
    def test_only_once_the_report_is_out(self, db, admin_user, kind):
        user_id = admin_user[0].id
        case, detail = _stored_slide(db, user_id, kind)

        for dispose, target in ((dispose_slide_details, detail.id), (dispose_slide_runs, detail.run_id)):
            with pytest.raises(HTTPException) as exc:
                dispose(db, [target], user_id)
            assert exc.value.status_code == 400
            assert case.accession_no in exc.value.detail

        case.report_at = datetime(2026, 1, 5)
        db.commit()
        assert dispose_slide_details(db, [detail.id], user_id)[0].discard_status is True

    def test_a_run_with_a_disposed_slide_cannot_be_deleted(self, db, admin_user, kind):
        case, detail = _stored_slide(db, admin_user[0].id, kind)
        case.report_at = datetime(2026, 1, 5)
        db.commit()
        dispose_slide_details(db, [detail.id], admin_user[0].id)

        with pytest.raises(HTTPException) as exc:
            delete_slide_storage_run(db, detail.run_id)

        assert exc.value.status_code == 409
        db.refresh(detail)
        assert detail.discard_by_id == admin_user[0].id


def test_a_published_report_counts_without_report_at(db, admin_user):
    """Cases from before report_at was stamped on the case."""
    case, detail = _stored_slide(db, admin_user[0].id, "H&E")
    db.add(SurgicalReport(
        case_id=case.id, hospital_id=case.hospital_id, accession_no=case.accession_no,
        status=ReportStatus.PUBLISHED,
    ))
    db.commit()

    assert dispose_slide_details(db, [detail.id], admin_user[0].id)[0].discard_status is True
