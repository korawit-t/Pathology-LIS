from sqlalchemy.orm import Session
from app.models.nongyne_ihc_result import NongyneIHCResult
from app.models.nongyne_cyto_stain import NongyneCytologyStain
from app.models.anatomical_pathology_test import AnatomicalPathologyTest
from app.models.ihc_marker_option import IHCMarkerOption
from app.crud.ihc import get_options_by_marker, takes_number
from app.schemas.ihc import NongyneIHCResultUpsert
from app.utils.time import local_now


def _sync_stain_status(db: Session, case_id: int, ap_test_id: int, has_result: bool) -> None:
    target_status = "completed" if has_result else "stained"
    stains = (
        db.query(NongyneCytologyStain)
        .filter(
            NongyneCytologyStain.case_id == case_id,
            NongyneCytologyStain.test_id == ap_test_id,
            NongyneCytologyStain.status.in_(["stained", "completed"]),
        )
        .all()
    )
    for stain in stains:
        stain.status = target_status


def get_ihc_panel_for_nongyne_case(db: Session, case_id: int) -> list:
    markers = (
        db.query(AnatomicalPathologyTest)
        .join(NongyneCytologyStain, NongyneCytologyStain.test_id == AnatomicalPathologyTest.id)
        .filter(
            NongyneCytologyStain.case_id == case_id,
            AnatomicalPathologyTest.category == "IHC",
        )
        .distinct()
        .all()
    )

    panel = []
    seen: set = set()
    for marker in markers:
        if marker.id in seen:
            continue
        seen.add(marker.id)
        options = (
            db.query(IHCMarkerOption)
            .filter(IHCMarkerOption.ap_test_id == marker.id)
            .order_by(IHCMarkerOption.display_order)
            .all()
        )
        result = db.query(NongyneIHCResult).filter(
            NongyneIHCResult.case_id == case_id,
            NongyneIHCResult.ap_test_id == marker.id,
        ).first()
        panel.append({
            "ap_test_id": marker.id,
            "marker_name": marker.name,
            "options": options,
            "result": result,
        })
    return panel


def get_nongyne_result(db: Session, result_id: int) -> NongyneIHCResult | None:
    return db.query(NongyneIHCResult).filter(NongyneIHCResult.id == result_id).first()


def get_nongyne_result_for_marker(db: Session, case_id: int, ap_test_id: int) -> NongyneIHCResult | None:
    return db.query(NongyneIHCResult).filter(
        NongyneIHCResult.case_id == case_id,
        NongyneIHCResult.ap_test_id == ap_test_id,
    ).first()


def upsert_nongyne_result(db: Session, obj_in: NongyneIHCResultUpsert) -> NongyneIHCResult:
    if not takes_number(get_options_by_marker(db, obj_in.ap_test_id), obj_in.selected_option):
        obj_in = obj_in.model_copy(update={"numeric_value": None})
    existing = get_nongyne_result_for_marker(db, obj_in.case_id, obj_in.ap_test_id)
    if existing:
        existing.selected_option = obj_in.selected_option
        existing.numeric_value = obj_in.numeric_value
        existing.note = obj_in.note
    else:
        existing = NongyneIHCResult(**obj_in.model_dump())
        db.add(existing)
    # Compared with the report's published_at (also local_now) to tell whether
    # this result went out with it: case_lock.assert_nongyne_ihc_result_unlocked
    existing.updated_at = local_now()

    _sync_stain_status(
        db, obj_in.case_id, obj_in.ap_test_id,
        has_result=bool(obj_in.selected_option),
    )
    db.commit()
    db.refresh(existing)
    return existing


def delete_nongyne_result(db: Session, result_id: int) -> bool:
    obj = db.query(NongyneIHCResult).filter(NongyneIHCResult.id == result_id).first()
    if not obj:
        return False
    db.delete(obj)
    db.commit()
    return True
