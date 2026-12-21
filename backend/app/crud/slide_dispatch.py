from sqlalchemy.orm import Session, joinedload, selectinload
from fastapi import HTTPException
from app.enums.case_states import is_content_locked
from app.utils.time import local_now
from app.models.surgical_case import SurgicalCase
from app.models.surgical_specimen import SurgicalSpecimen
from app.models.surgical_block import SurgicalBlock
from app.models.surgical_block_stain import SurgicalBlockStain
from app.models.nongyne_cyto_case import NongyneCytologyCase
from app.models.nongyne_cyto_stain import NongyneCytologyStain
from app.models.slide_dispatch import SlideDispatchItem, SlideDispatchRun

# เพิ่ม Schema สำหรับรับข้อมูลแบบ Bulk
from app.schemas.slide_dispatch import SlideDispatchBulkCreate

# item.case_type → (model ของเคส, ชื่อชนิดเคสใน enums/case_states)
CASE_MODEL_MAP = {
    "SURGICAL": (SurgicalCase, "surgical"),
    "NONGYNE_CYTO": (NongyneCytologyCase, "nongyne"),
}


def _lock_cases(db: Session, items) -> dict:
    """The case behind each item, row-locked: {(case_type, case_id): case}.

    Locked (always in id order) because a dispatch writes the case status: a
    sign-out committing in between would otherwise be overwritten."""
    cases = {}
    for case_type, (model, _) in CASE_MODEL_MAP.items():
        ids = {item.case_id for item in items if item.case_type == case_type}
        if not ids:
            continue
        rows = (
            db.query(model)
            .filter(model.id.in_(ids))
            .order_by(model.id)
            .populate_existing()
            .with_for_update(of=model)
            .all()
        )
        cases.update({(case_type, case.id): case for case in rows})
    return cases


def _assert_not_cancelled(case) -> None:
    if case.is_cancelled or case.status == "cancelled":
        raise HTTPException(
            status_code=400,
            detail=f"Case {case.accession_no} has been cancelled, so its slides can't be dispatched.",
        )


def _keeps_its_status(case, case_type: str) -> bool:
    """Signed out / published, or with a report waiting for approval.

    Slides still go out for these (recuts and IHC finished after the sign-out),
    but the hand-over is only recorded: moving the case back to "slide sent"
    would reopen it, unlock its report images and change its pathologist."""
    return is_content_locked(case.status, CASE_MODEL_MAP[case_type][1])


def generate_dispatch_no(db: Session):
    today = local_now().strftime("%Y%m%d")  # DS20260120
    prefix = f"DS{today}"

    # หาเลขล่าสุดของวันนี้
    last_run = (
        db.query(SlideDispatchRun)
        .filter(SlideDispatchRun.dispatch_no.like(f"{prefix}%"))
        .order_by(SlideDispatchRun.dispatch_no.desc())
        .first()
    )

    if last_run:
        last_no = int(last_run.dispatch_no[-4:])
        new_no = f"{prefix}{(last_no + 1):04d}"
    else:
        new_no = f"{prefix}0001"
    return new_no


# A slide is ready to hand over once its stain is done. 'pending' slides aren't
# cut/stained yet, and outlab stains ('sent') are out of the building.
DISPATCHABLE_STAIN_STATUSES = ("stained", "completed")


def count_dispatchable_slides(db: Session, case_type: str, case_id: int):
    """Number of stained slides a case would hand over right now: one per stain
    record (routine H&E, recuts, special stains already done). None for a case
    type this module doesn't dispatch."""
    if case_type == "SURGICAL":
        return (
            db.query(SurgicalBlockStain.id)
            .join(SurgicalBlock, SurgicalBlock.id == SurgicalBlockStain.block_id)
            .join(SurgicalSpecimen, SurgicalSpecimen.id == SurgicalBlock.specimen_id)
            .filter(
                SurgicalSpecimen.case_id == case_id,
                SurgicalBlockStain.status.in_(DISPATCHABLE_STAIN_STATUSES),
            )
            .count()
        )
    if case_type == "NONGYNE_CYTO":
        return (
            db.query(NongyneCytologyStain.id)
            .filter(
                NongyneCytologyStain.case_id == case_id,
                NongyneCytologyStain.status.in_(DISPATCHABLE_STAIN_STATUSES),
            )
            .count()
        )
    return None


def verify_accession_for_dispatch(db: Session, accession_no: str):
    """
    🚩 ตรวจสอบ Accession No. ก่อนนำเข้าตารางสแกนใน Frontend
    เช็คว่ามีเคสอยู่จริง และสถานะต้องเป็น 'stained' (Surgical) หรือสถานะที่เหมาะสม (Gyne)
    """
    # 1. ลองหาใน Surgical Case ก่อน
    surgical_case = (
        db.query(SurgicalCase).filter(SurgicalCase.accession_no == accession_no).first()
    )

    if surgical_case:
        _assert_not_cancelled(surgical_case)
        # Allow dispatch when H&E staining is complete (is_slide_prepped=True or status="stained")
        if not surgical_case.is_slide_prepped and surgical_case.status != "stained":
            raise HTTPException(
                status_code=400,
                detail=f"เคส {accession_no} (Surgical) อยู่ในสถานะ '{surgical_case.status}' ไม่สามารถส่งสไลด์ได้ (H&E ยังไม่เสร็จ)",
            )
        surgical_case_with_blocks = (
            db.query(SurgicalCase)
            .options(
                selectinload(SurgicalCase.specimens).selectinload(SurgicalSpecimen.blocks)
            )
            .filter(SurgicalCase.id == surgical_case.id)
            .first()
        )
        specimens_data = [
            {
                "id": spec.id,
                "blocks": [{"id": b.id, "block_code": b.block_code} for b in (spec.blocks or [])],
            }
            for spec in (surgical_case_with_blocks.specimens or [])
        ]
        return {
            "id": surgical_case.id,
            "accession_no": surgical_case.accession_no,
            "patient_name": surgical_case.patient.name,
            "case_type": "SURGICAL",
            "specimens": specimens_data,
            "slide_count": count_dispatchable_slides(db, "SURGICAL", surgical_case.id),
            "keeps_status": _keeps_its_status(surgical_case, "SURGICAL"),
        }

    # 2. ลองหาใน Non-Gyne Cytology Case
    nongyne_case = (
        db.query(NongyneCytologyCase)
        .filter(NongyneCytologyCase.accession_no == accession_no)
        .first()
    )

    if nongyne_case:
        _assert_not_cancelled(nongyne_case)
        slide_count = count_dispatchable_slides(db, "NONGYNE_CYTO", nongyne_case.id)
        if not slide_count:
            raise HTTPException(
                status_code=400,
                detail=f"เคส {accession_no} (Non-Gyne) ยังไม่ผ่านขั้นตอน Staining ไม่สามารถส่งสไลด์ได้",
            )
        return {
            "id": nongyne_case.id,
            "accession_no": nongyne_case.accession_no,
            "patient_name": nongyne_case.patient.name,
            "case_type": "NONGYNE_CYTO",
            "slide_count": slide_count,
            "keeps_status": _keeps_its_status(nongyne_case, "NONGYNE_CYTO"),
        }

    # 4. ถ้าไม่เจอเลย
    raise HTTPException(status_code=404, detail=f"ไม่พบเคส {accession_no} ในระบบ")


def create_bulk_slide_dispatch(
    db: Session, obj_in: SlideDispatchBulkCreate, sender_id: int
):
    """
    สร้างใบส่งสไลด์ (Run) และรายการเคส (Items) พร้อมกัน

    เคสที่เซ็นออกแล้วหรือรออนุมัติ: บันทึกในใบส่งอย่างเดียว ไม่แตะสถานะและ
    พยาธิแพทย์ของเคส (ดู _keeps_its_status)
    """
    cases = _lock_cases(db, obj_in.items)
    for case in cases.values():
        _assert_not_cancelled(case)

    try:
        # 1. สร้าง Header (SlideDispatchRun)
        db_run = SlideDispatchRun(
            dispatch_no=generate_dispatch_no(db),
            sender_id=sender_id,
            pathologist_id=obj_in.pathologist_id,
            remark=obj_in.remark,
            total_cases=len(obj_in.items),
        )
        db.add(db_run)
        db.flush()  # ดึง id ของ db_run มาใช้ก่อน commit

        # 2. สร้าง Items และอัปเดตสถานะในตารางเคสหลัก
        for item in obj_in.items:
            db_item = SlideDispatchItem(
                run_id=db_run.id,
                case_id=item.case_id,
                case_type=item.case_type,
                status="slide sent",
                slide_count=count_dispatchable_slides(db, item.case_type, item.case_id),
            )
            db.add(db_item)

            case = cases.get((item.case_type, item.case_id))
            if case and not _keeps_its_status(case, item.case_type):
                case.status = "slide sent"
                case.pathologist_id = obj_in.pathologist_id

        db.commit()
        db.refresh(db_run)
        return db_run

    except Exception as e:
        db.rollback()
        raise HTTPException(
            status_code=500, detail=f"Failed to create dispatch: {str(e)}"
        )


def get_slide_dispatches(db: Session, skip: int = 0, limit: int = 100, pathologist_id: int = None):
    """
    ดึงรายการใบส่งสไลด์ (Runs) แบบแบ่งหน้า
    """
    query = db.query(SlideDispatchRun)
    if pathologist_id is not None:
        query = query.filter(SlideDispatchRun.pathologist_id == pathologist_id)
    total_count = query.count()

    items = (
        query.options(
            joinedload(SlideDispatchRun.sender),
            joinedload(SlideDispatchRun.pathologist),
            # โหลด items และทะลุไปถึง SurgicalCase/Specimens/Blocks
            selectinload(SlideDispatchRun.items)
            .joinedload(SlideDispatchItem.surgical_case)
            .selectinload(SurgicalCase.specimens)
            .selectinload(SurgicalSpecimen.blocks),
            selectinload(SlideDispatchRun.items)
            .joinedload(SlideDispatchItem.nongyne_cyto_case),
        )
        .order_by(SlideDispatchRun.sent_at.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )

    return {"total": total_count, "items": items, "skip": skip, "limit": limit}


def delete_slide_dispatch(db: Session, run_id: int):
    """
    ยกเลิกทั้งใบส่งสไลด์: ลบ Run และ Items

    คืนเป็น "stained" และล้างพยาธิแพทย์เฉพาะเคสที่ยังอยู่ที่ "slide sent" เคสที่
    เดินต่อไปแล้ว (รอผลย้อม, รอวินิจฉัย, เซ็นออก, ยกเลิก) ไม่ถอยกลับตามใบส่ง
    """
    db_run = db.query(SlideDispatchRun).filter(SlideDispatchRun.id == run_id).first()
    if not db_run:
        return False

    try:
        for case in _lock_cases(db, db_run.items).values():
            if case.status == "slide sent":
                case.status = "stained"
                case.pathologist_id = None

        db.delete(db_run)
        db.commit()
        return True
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))
