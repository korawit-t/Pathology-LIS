"""Special stains are "Histochem" on the seeded tests and "Special Stain" on
those made in Admin → master data. Counting only the first left the second out
of the workload and the pending counts, and its case off the waiting list."""

from datetime import date

import pytest

from app.crud.surgical_block_stain import create_stain, delete_stain
from app.crud.surgical_case import get_immuno_stats, get_workload_daily, get_workload_summary
from app.crud.surgical_specimen_ap_test_service import create_specimen_test, delete_specimen_test
from app.schemas.surgical_block_stain import StainCreate
from app.schemas.surgical_specimen_ap_test import SpecimenAPTestCreate
from app.utils.time import local_now

from tests.factories import (
    make_anatomical_pathology_test,
    make_block,
    make_block_stain,
    make_signable_case,
)

SPELLINGS = ["Histochem", "Special Stain", "Special stain"]


@pytest.fixture
def stained_case(db, admin_user, pathologist_user):
    case, specimen = make_signable_case(db, registrar_id=admin_user[0].id)
    case.status = "stained"
    case.pathologist_id = pathologist_user[0].id
    case.registered_at = local_now()
    db.commit()
    return case, specimen, make_block(db, specimen.id, status="stained")


@pytest.mark.parametrize("category", SPELLINGS)
def test_counted_in_the_workload_and_the_pending_list(db, stained_case, category):
    case, _specimen, block = stained_case
    today = date.today()

    def counts():
        workload = get_workload_summary(db, today, today, case.pathologist_id)
        daily = get_workload_daily(db, today, today, case.pathologist_id)
        pending = get_immuno_stats(db)
        return [
            workload["special_stain_slides"], daily[0]["special_stain_slides"],
            pending["pending_special_stain"], pending["pending_special_stain_internal"],
        ]

    before = counts()
    test = make_anatomical_pathology_test(db, category=category, name="GMS")
    make_block_stain(db, block.id, test_id=test.id, status="pending")

    assert [after - b for after, b in zip(counts(), before)] == [1, 1, 1, 1]


@pytest.mark.parametrize("category", SPELLINGS)
def test_the_case_waits_for_it(db, stained_case, category):
    case, specimen, block = stained_case
    special = make_anatomical_pathology_test(db, category=category, name="GMS")
    ihc = make_anatomical_pathology_test(db, category="IHC", name="CK7")

    create_stain(db, StainCreate(block_id=block.id, test_id=special.id))
    db.refresh(case)
    assert case.status == "pending special stains"

    # Taking an IHC order back leaves the special stain to wait for.
    ordered = create_stain(db, StainCreate(block_id=block.id, test_id=ihc.id))
    db.refresh(case)
    assert case.status == "pending immuno"
    delete_stain(db, ordered.id)
    db.refresh(case)
    assert case.status == "pending special stains"


@pytest.mark.parametrize("category", SPELLINGS)
def test_ordered_on_the_specimen_it_waits_too(db, stained_case, category):
    case, specimen, _block = stained_case
    special = make_anatomical_pathology_test(db, category=category, name="GMS")
    ihc = make_anatomical_pathology_test(db, category="IHC", name="CK7")

    create_specimen_test(db, SpecimenAPTestCreate(surgical_specimen_id=specimen.id, ap_test_id=special.id))
    db.refresh(case)
    assert case.status == "pending special stains"
    ordered = create_specimen_test(db, SpecimenAPTestCreate(surgical_specimen_id=specimen.id, ap_test_id=ihc.id))
    delete_specimen_test(db, ordered.id)
    db.refresh(case)
    assert case.status == "pending special stains"
