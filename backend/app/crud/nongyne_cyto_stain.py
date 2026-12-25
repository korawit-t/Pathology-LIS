import logging
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload
from app.crud import stain_signoff
from app.crud.stain_signoff import track_ready
from app.utils.stain_filters import SPECIAL_STAIN_CATEGORIES
from app.utils.time import local_now
from app.models.nongyne_cyto_stain import NongyneCytologyStain
from app.models.anatomical_pathology_test import AnatomicalPathologyTest
from app.schemas.nongyne_cyto_stain import NongyneStainCreate, NongyneStainUpdate
from app.crud.system_setting import get_master_settings

logger = logging.getLogger(__name__)
from app.models.nongyne_cyto_stain import NongyneStainRun, NongyneStainRunDetail
from app.models.nongyne_cyto_case import NongyneCytologyCase
from app.models.nongyne_ihc_result import NongyneIHCResult
from app.models.surgical_block_stain import SurgicalOutlabRunDetail
from app.models.patient import Patient
from app.enums.case_states import NONGYNE_CLOSED, NONGYNE_REVIEW
from app.utils.patient_name import full_patient_name
from fastapi import HTTPException


def create_stain(db: Session, obj_in: NongyneStainCreate):
    db_obj = NongyneCytologyStain(**obj_in.model_dump())
    db.add(db_obj)
    db.commit()
    db.refresh(db_obj)
    return db_obj


def delete_pending_stain(db: Session, stain_id: int) -> bool:
    """Take back a stain order nobody has started on: the delete on the
    non-gyne Stain Orders page, as the surgical page offers for its block
    stains. Returns False when there is no such stain.

    Raises ValueError once work on the slide has begun: it is past pending,
    or sits in a stain run or an outlab run. Also while the case holds an IHC
    result for the marker and this is its last slide of it: the IHC panel
    lists its markers from the slides, so the result would only drop out of
    sight. An empty result row (an option clicked on, then off) goes with
    the slide.
    """
    stain = db.get(NongyneCytologyStain, stain_id)
    if not stain:
        return False

    test_name = stain.test.name if stain.test else "This slide"
    if stain.status != "pending":
        raise ValueError(f"{test_name} is already {stain.status}; only a pending order can be removed.")
    in_stain_run = db.query(NongyneStainRunDetail.id).filter(NongyneStainRunDetail.stain_id == stain_id).first()
    in_outlab_run = (
        db.query(SurgicalOutlabRunDetail.id).filter(SurgicalOutlabRunDetail.nongyne_stain_id == stain_id).first()
    )
    if in_stain_run or in_outlab_run:
        raise ValueError(f"{test_name} is already in a stain or outlab run; it can't be removed.")

    result = None
    other_slide_of_marker = (
        db.query(NongyneCytologyStain.id)
        .filter(
            NongyneCytologyStain.case_id == stain.case_id,
            NongyneCytologyStain.test_id == stain.test_id,
            NongyneCytologyStain.id != stain_id,
        )
        .first()
    )
    if not other_slide_of_marker:
        result = (
            db.query(NongyneIHCResult)
            .filter(NongyneIHCResult.case_id == stain.case_id, NongyneIHCResult.ap_test_id == stain.test_id)
            .first()
        )
        if result and (result.selected_option or result.numeric_value is not None or result.note):
            raise ValueError(f"{test_name} already has an IHC result recorded; clear the result first.")

    if result:
        db.delete(result)
    db.delete(stain)
    db.commit()
    return True


def get_stains_by_case(db: Session, case_id: int):
    return (
        db.query(NongyneCytologyStain).filter(NongyneCytologyStain.case_id == case_id).all()
    )


def update_stain(db: Session, stain_id: int, obj_in: NongyneStainUpdate):
    db_obj = (
        db.query(NongyneCytologyStain).filter(NongyneCytologyStain.id == stain_id).first()
    )
    if not db_obj:
        return None

    update_data = obj_in.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(db_obj, field, value)
    if "status" in update_data:
        track_ready(db_obj)

    db.commit()
    db.refresh(db_obj)
    return db_obj


# Additional stains a non-gyne sign-off can report: IHC and special stains.
# The routine cytology stains (Pap, Diff-Quik…) and Molecular orders aren't
# results that "come out" on their own.
_SIGNOFF_CATEGORIES = ("ihc",) + SPECIAL_STAIN_CATEGORIES


def _signoff_stains_query(db: Session, case_id: int, *entities):
    return (
        db.query(*(entities or (NongyneCytologyStain,)))
        .join(AnatomicalPathologyTest, AnatomicalPathologyTest.id == NongyneCytologyStain.test_id)
        .filter(
            NongyneCytologyStain.case_id == case_id,
            func.lower(AnatomicalPathologyTest.category).in_(_SIGNOFF_CATEGORIES),
        )
    )


def get_case_signoff_stains(db: Session, case_id: int) -> list[dict]:
    """The non-gyne sign-off page's list: the same set a sign-off can stamp,
    in slide order (shape shared with the surgical sign-off list)."""
    stains = (
        _signoff_stains_query(db, case_id)
        .options(joinedload(NongyneCytologyStain.test))
        .order_by(NongyneCytologyStain.slide_no, NongyneCytologyStain.id)
        .all()
    )
    return [
        {
            "stain_id": s.id,
            "block_code": None,
            "test_name": s.test.name if s.test else None,
            "category": s.test.category if s.test else None,
            "status": s.status,
            "is_external": bool(s.test and s.test.is_external),
            "reported_at": s.reported_at,
        }
        for s in stains
    ]


def mark_case_stains_reported(db: Session, case_id: int, at, include_unreviewed: bool) -> int:
    """At the pathologist's sign-off (publish_nongyne_report). Rule in
    crud.stain_signoff.mark_reported. Does not commit."""
    return stain_signoff.mark_reported(
        db, NongyneCytologyStain, _signoff_stains_query(db, case_id, NongyneCytologyStain.id),
        at, include_unreviewed,
    )


def mark_case_stains_released(db: Session, case_id: int, at) -> int:
    """The signed report was published. Does not commit."""
    return stain_signoff.mark_released(
        db, NongyneCytologyStain, _signoff_stains_query(db, case_id, NongyneCytologyStain.id), at
    )


def unmark_unreleased_stains(db: Session, case_id: int) -> int:
    """The approver sent the report back. Does not commit."""
    return stain_signoff.unmark_unreleased(
        db, NongyneCytologyStain, _signoff_stains_query(db, case_id, NongyneCytologyStain.id)
    )


def get_pending_print_stains(db: Session):
    """
    ดึงรายการสไลด์ที่ยังไม่ได้พิมพ์ (is_printed = False)
    พร้อมโหลดข้อมูล Case (Accession No) มาให้ Frontend ใช้งาน
    """
    return (
        db.query(NongyneCytologyStain)
        .options(joinedload(NongyneCytologyStain.case))
        .filter(NongyneCytologyStain.is_printed == False)
        .order_by(NongyneCytologyStain.created_at.desc())
        .all()
    )


def get_registered_queue_stains(db: Session):
    """
    ดึงรายการสไลด์ลงทะเบียนใหม่ พร้อมข้อมูลชื่อการตรวจจาก Master Data

    Only what this lab stains itself: an outlab test (is_external) is sent
    out from the External Lab page instead (get_pending_outlab_stains), so
    batching it here would record an in-house stain that never happened.
    """
    return (
        db.query(NongyneCytologyStain)
        .join(AnatomicalPathologyTest, AnatomicalPathologyTest.id == NongyneCytologyStain.test_id)
        .options(
            joinedload(NongyneCytologyStain.case),
            joinedload(NongyneCytologyStain.test),
        )
        .filter(
            NongyneCytologyStain.status == "pending",
            AnatomicalPathologyTest.is_external.isnot(True),
        )
        .order_by(NongyneCytologyStain.created_at.asc())
        .all()
    )


def get_pending_outlab_stains(db: Session) -> list[dict]:
    """Non-gyne outlab slides waiting to be sent: the non-gyne half of the
    External Lab "Send to Outlab" queue (the surgical half is
    crud.surgical_block.list_blocks(has_pending_outlab=True)).

    Patient, scheme and hospital come back on each row, since the frontend's
    accession lookup (useCaseInfoByAccession) only knows surgical cases."""
    stains = (
        db.query(NongyneCytologyStain)
        .join(AnatomicalPathologyTest, AnatomicalPathologyTest.id == NongyneCytologyStain.test_id)
        .join(NongyneCytologyCase, NongyneCytologyCase.id == NongyneCytologyStain.case_id)
        .options(
            joinedload(NongyneCytologyStain.test),
            joinedload(NongyneCytologyStain.case).joinedload(NongyneCytologyCase.patient).joinedload(Patient.title),
            joinedload(NongyneCytologyStain.case).joinedload(NongyneCytologyCase.hospital),
            joinedload(NongyneCytologyStain.case).joinedload(NongyneCytologyCase.medical_scheme),
        )
        .filter(
            NongyneCytologyStain.status == "pending",
            AnatomicalPathologyTest.is_external.is_(True),
            NongyneCytologyCase.is_cancelled.isnot(True),
        )
        .order_by(NongyneCytologyStain.created_at.asc(), NongyneCytologyStain.id.asc())
        .all()
    )
    rows = []
    for s in stains:
        case = s.case
        patient = case.patient
        rows.append({
            "id": s.id,
            "case_id": case.id,
            "accession_no": case.accession_no,
            "hn": case.hn,
            "patient_name": full_patient_name(patient) or None,
            "birth_date": patient.birth_date if patient else None,
            "scheme": case.medical_scheme.name if case.medical_scheme else None,
            "hospital": case.hospital.name if case.hospital else None,
            "is_cell_block": bool(case.is_cell_block),
            "slide_no": s.slide_no,
            "status": s.status,
            "created_at": s.created_at,
            "test": s.test,
        })
    return rows


def auto_create_default_stain(db: Session, case_id: int, count: int = 1):
    """
    สร้างสไลด์โดยดึง Stain จาก Master Data อัตโนมัติ (ใช้ System Code ถ้ามี)
    count = จำนวนสไลด์ที่จะสร้าง (slide_no วิ่งจาก 1..count)
    """
    setting = get_master_settings(db)

    test_id = None
    if setting and setting.default_non_gyne_test_id:
        test_id = setting.default_non_gyne_test_id
    else:
        pap_test = (
            db.query(AnatomicalPathologyTest)
            .filter(AnatomicalPathologyTest.system_code == "PAP_ROUTINE")
            .first()
        )
        test_id = pap_test.id if pap_test else None

    if test_id is None:
        return []

    db_objs = [
        NongyneCytologyStain(
            case_id=case_id,
            test_id=test_id,
            slide_no=slide_no,
            status="pending",
        )
        for slide_no in range(1, count + 1)
    ]
    db.add_all(db_objs)
    db.commit()
    for db_obj in db_objs:
        db.refresh(db_obj)
    return db_objs


def create_stain_run(
    db: Session, stainer_id: str, stain_ids: list[int], run_no: str, user_id: int
):
    try:
        # 1. สร้างหัว Run
        db_run = NongyneStainRun(
            run_no=run_no,
            stainer_id=stainer_id,
            operator_id=user_id,
            status="completed",
        )
        db.add(db_run)
        db.flush()

        # 2. สร้าง Details และ Update สถานะสไลด์
        # The run is saved already completed, so the slides are readable now.
        now = local_now()
        for s_id in stain_ids:
            detail = NongyneStainRunDetail(stain_run_id=db_run.id, stain_id=s_id)
            db.add(detail)

            db.query(NongyneCytologyStain).filter(NongyneCytologyStain.id == s_id).update(
                {"status": "stained", "ready_at": now}
            )

        # Update parent case status so they appear in slide dispatch manual select
        stained_case_ids = (
            db.query(NongyneCytologyStain.case_id)
            .filter(NongyneCytologyStain.id.in_(stain_ids))
            .distinct()
            .all()
        )
        for (cid,) in stained_case_ids:
            # เคสที่ออกผลไปแล้วต้องไม่ถูกดันกลับเป็น "stained" — โครงเดียวกับ
            # gyne_cyto_stain.py (non-gyne ไม่มีสถานะ "revised" จึงเท่ากับ
            # NONGYNE_TERMINAL อยู่แล้ว แต่ใช้ชื่อ CLOSED ให้อ่านคู่กันได้)
            # NONGYNE_REVIEW ก็ห้ามถอย — ย้อมเพิ่มระหว่างรออนุมัติได้ แต่ถ้าเคส
            # หลุดจาก pending_approval ผลที่เซ็นแล้วจะแก้ได้ทั้งที่ผู้อนุมัติ
            # กำลังจะออกฉบับเดิม
            db.query(NongyneCytologyCase).filter(
                NongyneCytologyCase.id == cid,
                NongyneCytologyCase.status.notin_(sorted({*NONGYNE_CLOSED, *NONGYNE_REVIEW})),
            ).update({"status": "stained"}, synchronize_session=False)

        db.commit()
        db.refresh(db_run)
        return db_run

    except Exception as e:
        db.rollback()
        logger.error("Error creating nongyne stain run: %s", e)
        raise HTTPException(
            status_code=400,
            detail="Cannot create stain run. Check if run_no is duplicate.",
        )


def get_all_stain_runs(db: Session, skip: int = 0, limit: int = 20):
    return (
        db.query(NongyneStainRun)
        .options(
            joinedload(NongyneStainRun.operator),
            joinedload(NongyneStainRun.details)
            .joinedload(NongyneStainRunDetail.stain_order)
            .joinedload(NongyneCytologyStain.case),
            joinedload(NongyneStainRun.details)
            .joinedload(NongyneStainRunDetail.stain_order)
            .joinedload(NongyneCytologyStain.test),
        )
        .order_by(NongyneStainRun.created_at.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )
