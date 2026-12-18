"""Tests for app/crud/slide_block_release.py — accession verification guard
(must be reported) and the create/delete release lifecycle, including
delete_release's recompute-remaining-flags logic."""

import uuid
import pytest
from fastapi import HTTPException

from app.crud.slide_block_release import (
    generate_release_no,
    verify_accession_for_release,
    create_release,
    delete_release,
    build_release_form_data,
)
from app.schemas.slide_block_release import SlideBlockReleaseCreate
from app.models.slide_block_release import SlideBlockRelease

from app.models.gyne_cyto_stain import GyneCytologyStain
from app.models.nongyne_cyto_stain import NongyneCytologyStain
from tests.factories import (
    make_signable_case,
    make_bare_gyne_case,
    make_bare_nongyne_case,
    make_anatomical_pathology_test,
)


def _reported_nongyne(db, registrar_id, cell_block_status=None):
    """A reported non-gyne case; with cell_block_status it also has a cell block
    in that state ("pending", "ready", "failed", ...)."""
    case = make_bare_nongyne_case(db, registrar_id=registrar_id)
    case.is_reported = True
    if cell_block_status:
        case.is_cell_block = True
        case.cell_block_status = cell_block_status
    db.commit()
    return case


def _release(db, case, case_type, release_type, released_by_id, recipient="Dr. X", requester=None):
    return create_release(
        db,
        SlideBlockReleaseCreate(
            case_id=case.id,
            case_type=case_type,
            release_type=release_type,
            recipient_name=recipient,
            requester_name=requester,
        ),
        released_by_id=released_by_id,
    )


def _add_slides(db, case, stain_model, count):
    test = make_anatomical_pathology_test(db)
    for n in range(1, count + 1):
        db.add(stain_model(case_id=case.id, test_id=test.id, slide_no=n))
    db.commit()


class TestGenerateReleaseNo:
    def test_first_of_the_year(self, db):
        db.query(SlideBlockRelease).delete()
        db.commit()
        assert generate_release_no(db).endswith("-0001")


class TestVerifyAccessionForRelease:
    def test_surgical_not_reported_raises_400(self, db, admin_user):
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        with pytest.raises(HTTPException) as exc:
            verify_accession_for_release(db, case.accession_no)
        assert exc.value.status_code == 400

    def test_surgical_reported_returns_data(self, db, admin_user):
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        case.is_reported = True
        db.commit()

        result = verify_accession_for_release(db, case.accession_no)
        assert result["case_type"] == "SURGICAL"
        assert result["is_slide_released"] is False
        assert result["is_block_released"] is False

    def test_gyne_not_reported_raises_400(self, db, admin_user):
        registrar, _ = admin_user
        case = make_bare_gyne_case(db, registrar_id=registrar.id)
        with pytest.raises(HTTPException) as exc:
            verify_accession_for_release(db, case.accession_no)
        assert exc.value.status_code == 400

    def test_gyne_reported_returns_data_with_block_released_always_false(self, db, admin_user):
        registrar, _ = admin_user
        case = make_bare_gyne_case(db, registrar_id=registrar.id)
        case.is_reported = True
        db.commit()

        result = verify_accession_for_release(db, case.accession_no)
        assert result["case_type"] == "GYNE_CYTO"
        assert result["is_block_released"] is False  # always False for non-Surgical

    def test_nongyne_reported_returns_data(self, db, admin_user):
        registrar, _ = admin_user
        case = make_bare_nongyne_case(db, registrar_id=registrar.id)
        case.is_reported = True
        db.commit()

        result = verify_accession_for_release(db, case.accession_no)
        assert result["case_type"] == "NONGYNE_CYTO"
        assert result["is_block_released"] is False
        assert result["has_cell_block"] is False
        assert result["cell_block_status"] is None

    def test_nongyne_with_cell_block_can_release_it(self, db, admin_user):
        registrar, _ = admin_user
        case = _reported_nongyne(db, registrar.id, cell_block_status="ready")

        result = verify_accession_for_release(db, case.accession_no)

        assert result["has_cell_block"] is True
        assert result["cell_block_status"] == "ready"

    def test_nongyne_failed_cell_block_is_not_releasable(self, db, admin_user):
        registrar, _ = admin_user
        case = _reported_nongyne(db, registrar.id, cell_block_status="failed")

        result = verify_accession_for_release(db, case.accession_no)

        assert result["has_cell_block"] is False
        assert result["cell_block_status"] == "failed"

    def test_not_found_raises_404(self, db):
        with pytest.raises(HTTPException) as exc:
            verify_accession_for_release(db, f"NO-SUCH-{uuid.uuid4().hex[:8]}")
        assert exc.value.status_code == 404


class TestCreateRelease:
    def test_slide_release_sets_slide_flag_only(self, db, admin_user):
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        case.is_reported = True
        db.commit()

        create_release(
            db,
            SlideBlockReleaseCreate(
                case_id=case.id, case_type="SURGICAL", release_type="SLIDE", recipient_name="Dr. X"
            ),
            released_by_id=registrar.id,
        )

        db.refresh(case)
        assert case.is_slide_released is True
        assert case.is_block_released is False

    def test_both_release_sets_both_flags_for_surgical(self, db, admin_user):
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        case.is_reported = True
        db.commit()

        create_release(
            db,
            SlideBlockReleaseCreate(
                case_id=case.id, case_type="SURGICAL", release_type="BOTH", recipient_name="Dr. X"
            ),
            released_by_id=registrar.id,
        )

        db.refresh(case)
        assert case.is_slide_released is True
        assert case.is_block_released is True

    @pytest.mark.parametrize("release_type", ["BLOCK", "BOTH"])
    def test_block_release_on_gyne_is_refused(self, db, admin_user, release_type):
        registrar, _ = admin_user
        case = make_bare_gyne_case(db, registrar_id=registrar.id)
        case.is_reported = True
        db.commit()

        with pytest.raises(HTTPException) as exc:
            _release(db, case, "GYNE_CYTO", release_type, registrar.id)

        assert exc.value.status_code == 400
        assert db.query(SlideBlockRelease).filter_by(case_id=case.id, case_type="GYNE_CYTO").count() == 0
        db.refresh(case)
        assert case.is_slide_released is False

    def test_cell_block_release_sets_nongyne_block_flag_only(self, db, admin_user):
        registrar, _ = admin_user
        case = _reported_nongyne(db, registrar.id, cell_block_status="ready")

        _release(db, case, "NONGYNE_CYTO", "BLOCK", registrar.id)

        db.refresh(case)
        assert case.is_block_released is True
        assert case.is_slide_released is False

    def test_both_release_sets_both_flags_for_nongyne_with_cell_block(self, db, admin_user):
        registrar, _ = admin_user
        case = _reported_nongyne(db, registrar.id, cell_block_status="ready")

        _release(db, case, "NONGYNE_CYTO", "BOTH", registrar.id)

        db.refresh(case)
        assert case.is_block_released is True
        assert case.is_slide_released is True

    @pytest.mark.parametrize("cell_block_status", [None, "failed"])
    def test_block_release_on_nongyne_without_cell_block_is_refused(self, db, admin_user, cell_block_status):
        registrar, _ = admin_user
        case = _reported_nongyne(db, registrar.id, cell_block_status=cell_block_status)

        with pytest.raises(HTTPException) as exc:
            _release(db, case, "NONGYNE_CYTO", "BLOCK", registrar.id)

        assert exc.value.status_code == 400
        assert db.query(SlideBlockRelease).filter_by(case_id=case.id, case_type="NONGYNE_CYTO").count() == 0
        db.refresh(case)
        assert case.is_block_released is False

    def test_requester_name_is_saved(self, db, admin_user):
        registrar, _ = admin_user
        case = _reported_nongyne(db, registrar.id)

        release = _release(db, case, "NONGYNE_CYTO", "SLIDE", registrar.id,
                           recipient="Courier A", requester="Dr. Somchai")

        db.refresh(release)
        assert release.requester_name == "Dr. Somchai"
        assert release.recipient_name == "Courier A"

    def test_slide_release_on_nongyne_leaves_block_flag(self, db, admin_user):
        registrar, _ = admin_user
        case = _reported_nongyne(db, registrar.id, cell_block_status="ready")

        _release(db, case, "NONGYNE_CYTO", "SLIDE", registrar.id)

        db.refresh(case)
        assert case.is_slide_released is True
        assert case.is_block_released is False


class TestDeleteReleaseRecomputesFlags:
    def test_flag_stays_true_while_another_release_remains(self, db, admin_user):
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        case.is_reported = True
        db.commit()
        r1 = create_release(
            db, SlideBlockReleaseCreate(case_id=case.id, case_type="SURGICAL", release_type="SLIDE", recipient_name="A"),
            released_by_id=registrar.id,
        )
        r2 = create_release(
            db, SlideBlockReleaseCreate(case_id=case.id, case_type="SURGICAL", release_type="SLIDE", recipient_name="B"),
            released_by_id=registrar.id,
        )

        delete_release(db, r1.id)

        db.refresh(case)
        assert case.is_slide_released is True  # r2 still exists

    def test_flag_flips_false_once_last_release_deleted(self, db, admin_user):
        registrar, _ = admin_user
        case, specimen = make_signable_case(db, registrar_id=registrar.id)
        case.is_reported = True
        db.commit()
        release = create_release(
            db, SlideBlockReleaseCreate(case_id=case.id, case_type="SURGICAL", release_type="BOTH", recipient_name="A"),
            released_by_id=registrar.id,
        )

        result = delete_release(db, release.id)

        assert result is True
        db.refresh(case)
        assert case.is_slide_released is False
        assert case.is_block_released is False

    def test_nongyne_block_flag_recomputed_on_delete(self, db, admin_user):
        registrar, _ = admin_user
        case = _reported_nongyne(db, registrar.id, cell_block_status="ready")
        block = _release(db, case, "NONGYNE_CYTO", "BLOCK", registrar.id, recipient="A")
        _release(db, case, "NONGYNE_CYTO", "SLIDE", registrar.id, recipient="B")

        delete_release(db, block.id)

        db.refresh(case)
        assert case.is_block_released is False
        assert case.is_slide_released is True  # the slide release still stands

    def test_missing_release_returns_false(self, db):
        assert delete_release(db, 999999) is False


class TestBuildReleaseFormData:
    """The printed form identifies the case by HN + accession no, not just by
    patient name/CID — both used to be missing from the rendered template."""

    @pytest.mark.parametrize(
        "case_type,factory",
        [
            ("SURGICAL", lambda db, registrar_id: make_signable_case(db, registrar_id=registrar_id)[0]),
            ("GYNE_CYTO", make_bare_gyne_case),
            ("NONGYNE_CYTO", make_bare_nongyne_case),
        ],
    )
    def test_form_data_carries_hn_and_accession_no(self, db, admin_user, case_type, factory):
        registrar, _ = admin_user
        case = factory(db, registrar_id=registrar.id)
        case.hn = f"HN-{uuid.uuid4().hex[:8]}"
        case.is_reported = True
        db.commit()

        release = create_release(
            db,
            SlideBlockReleaseCreate(
                case_id=case.id, case_type=case_type, release_type="SLIDE", recipient_name="Dr. X"
            ),
            released_by_id=registrar.id,
        )

        data = build_release_form_data(db, release.id)

        assert data["patient_hn"] == case.hn
        assert data["accession_no"] == case.accession_no

    def test_nongyne_cell_block_release_fills_the_block_row(self, db, admin_user):
        registrar, _ = admin_user
        case = _reported_nongyne(db, registrar.id, cell_block_status="ready")
        release = _release(db, case, "NONGYNE_CYTO", "BOTH", registrar.id)

        data = build_release_form_data(db, release.id)

        assert data["block_nos"] == f"{case.accession_no} (Cell block)"
        assert data["block_count"] == 1
        assert data["cyto_slide_nos"] == case.accession_no

    def test_nongyne_slide_release_leaves_the_block_row_empty(self, db, admin_user):
        registrar, _ = admin_user
        case = _reported_nongyne(db, registrar.id, cell_block_status="ready")
        release = _release(db, case, "NONGYNE_CYTO", "SLIDE", registrar.id)

        data = build_release_form_data(db, release.id)

        assert data["block_nos"] == ""
        assert data["block_count"] == ""

    def test_requester_signs_the_requester_box(self, db, admin_user):
        registrar, _ = admin_user
        case = _reported_nongyne(db, registrar.id)
        release = _release(db, case, "NONGYNE_CYTO", "SLIDE", registrar.id,
                           recipient="Courier A", requester="Dr. Somchai")

        data = build_release_form_data(db, release.id)

        assert data["requester_name"] == "Dr. Somchai"
        assert data["recipient_name"] == "Courier A"

    def test_requester_box_falls_back_to_the_recipient(self, db, admin_user):
        # releases saved before requester_name was kept have only a recipient
        registrar, _ = admin_user
        case = _reported_nongyne(db, registrar.id)
        release = _release(db, case, "NONGYNE_CYTO", "SLIDE", registrar.id, recipient="Courier A")

        data = build_release_form_data(db, release.id)

        assert data["requester_name"] == "Courier A"

    @pytest.mark.parametrize(
        "case_type,factory,stain_model",
        [
            ("GYNE_CYTO", make_bare_gyne_case, GyneCytologyStain),
            ("NONGYNE_CYTO", make_bare_nongyne_case, NongyneCytologyStain),
        ],
    )
    def test_cyto_slide_count_is_the_number_of_slides(self, db, admin_user, case_type, factory, stain_model):
        # the form preview counts one slide per stain; the PDF used to print 1
        registrar, _ = admin_user
        case = factory(db, registrar_id=registrar.id)
        case.is_reported = True
        db.commit()
        _add_slides(db, case, stain_model, 3)
        release = _release(db, case, case_type, "SLIDE", registrar.id)

        data = build_release_form_data(db, release.id)

        assert data["cyto_slide_nos"] == case.accession_no
        assert data["cyto_count"] == 3

    def test_cyto_slide_count_left_blank_without_slides(self, db, admin_user):
        registrar, _ = admin_user
        case = _reported_nongyne(db, registrar.id)
        release = _release(db, case, "NONGYNE_CYTO", "SLIDE", registrar.id)

        data = build_release_form_data(db, release.id)

        assert data["cyto_count"] == ""
