from typing import Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session, joinedload
from sqlalchemy import func, or_
from app.models.surgical_block_stain import (
    SurgicalStainRun,
    SurgicalStainRunDetail,
    SurgicalBlockStain,
)
from app.schemas.surgical_block_stain import StainCreate, StainUpdate
from app.models.surgical_block import SurgicalBlock
from app.models.surgical_specimen import SurgicalSpecimen
from app.models.surgical_case import SurgicalCase
from app.models.patient import Patient
from app.models.anatomical_pathology_test import AnatomicalPathologyTest

from app.models.surgical_block_stain import (
    SurgicalOutlabRun,
    SurgicalOutlabRunDetail,
)
from app.models.nongyne_cyto_stain import NongyneCytologyStain
from app.models.nongyne_cyto_case import NongyneCytologyCase
from app.utils.block_workflow import stage_filter
from app.utils.stain_filters import is_keyable_stain, is_not_he_base_test
from app.enums.case_states import (
    SURGICAL_CONTENT_LOCKED,
    SURGICAL_STAIN_HOLDS,
    surgical_at_or_past,
)
from app.utils.patient_name import full_patient_name
from app.utils.slide_undo_guard import (
    outlab_run_delete_refusal,
    stain_order_delete_refusal,
    staining_run_delete_refusal,
)
from app.utils.time import local_now
from app.schemas.surgical_block_stain import OutlabRunCreate
from app.crud import stain_signoff
from app.crud.stain_signoff import track_ready
from app.services.his_hospital import get_his_hospital_id


def _signoff_stains_query(db: Session, case_id: int, *entities):
    """The case's additional stains a sign-off can report: everything but the
    routine H&E, recuts and Molecular orders (which report through their own
    M- case). Shared by mark_case_stains_reported and the sign-off page's list
    (get_case_signoff_stains), so the page shows exactly what signing stamps.
    """
    return (
        db.query(*(entities or (SurgicalBlockStain,)))
        .join(SurgicalBlock, SurgicalBlock.id == SurgicalBlockStain.block_id)
        .join(SurgicalSpecimen, SurgicalSpecimen.id == SurgicalBlock.specimen_id)
        .join(
            AnatomicalPathologyTest,
            AnatomicalPathologyTest.id == SurgicalBlockStain.test_id,
        )
        .filter(
            SurgicalSpecimen.case_id == case_id,
            SurgicalBlockStain.is_recut.isnot(True),
            is_not_he_base_test(),
            func.lower(func.coalesce(AnatomicalPathologyTest.category, "")) != "molecular",
        )
    )


def get_case_signoff_stains(db: Session, case_id: int) -> list[dict]:
    """Every stain the sign-off page needs to talk about, with its status and
    reported_at, in block order. The page splits it into slides this sign-off
    will record ("stained", not yet reported) and slides not back yet
    ("pending" / "sent")."""
    stains = (
        _signoff_stains_query(db, case_id)
        .options(
            joinedload(SurgicalBlockStain.test),
            joinedload(SurgicalBlockStain.block).joinedload(SurgicalBlock.specimen),
        )
        .order_by(SurgicalBlock.id, SurgicalBlockStain.slide_no, SurgicalBlockStain.id)
        .all()
    )
    return [
        {
            "stain_id": s.id,
            "block_code": s.block_code,
            "test_name": s.test_name,
            "category": s.test_category,
            "status": s.status,
            "is_external": bool(s.test and s.test.is_external),
            "reported_at": s.reported_at,
        }
        for s in stains
    ]


def mark_case_stains_reported(
    db: Session, case_id: int, at, include_unreviewed: bool
) -> int:
    """Stamp reported_at on the case's additional stains that went out with
    the report the pathologist is signing right now. Does not commit.

    This is the "result is out" cut-off. It deliberately does not depend on
    the IHC panel: some pathologists type IHC results straight into the
    diagnosis text, which left those slides at "stained" forever.

    * include_unreviewed=True (signed as complete) — every slide that is ready
      to read counts: "stained" (back from the outlab / stain run logged) or
      "completed". Ready slides move to "completed".
    * include_unreviewed=False (signed as "No, Pending") — only slides already
      "completed" (panel result / Mark Reviewed) count; the rest stay open
      for the next sign-off.

    Slides still "pending" or "sent" are never touched — they get stamped by
    the Addendum that carries them. A slide that already has reported_at keeps
    it (first time out wins). Routine H&E, recuts and Molecular orders (which
    report through their own M- case) are excluded. The backfill in alembic
    revision 54bbe1c9fc1f applies the same rule to stains signed out before
    this existed.

    Returns the number of stains stamped. The rule itself lives in
    crud.stain_signoff.mark_reported, shared with non-gyne.
    """
    return stain_signoff.mark_reported(
        db, SurgicalBlockStain, _signoff_stains_query(db, case_id, SurgicalBlockStain.id),
        at, include_unreviewed,
    )


def mark_case_stains_released(db: Session, case_id: int, at) -> int:
    """The signed report was published (straight away with the approve system
    off, else on approval): every stain it carried — reported, not yet
    released — reaches the clinician now. Does not commit."""
    return stain_signoff.mark_released(
        db, SurgicalBlockStain, _signoff_stains_query(db, case_id, SurgicalBlockStain.id), at
    )


def unmark_unreleased_stains(db: Session, case_id: int) -> int:
    """The approver sent the report back: the sign-off it carried didn't go
    out, so stains signed but not yet released lose reported_at and wait for
    the next sign-off to stamp them again. Status is left alone — a slide the
    sign-off moved to "completed" still counts as reviewed. Does not commit."""
    return stain_signoff.unmark_unreleased(
        db, SurgicalBlockStain, _signoff_stains_query(db, case_id, SurgicalBlockStain.id)
    )


def count_unkeyed_internal_stains(db: Session) -> int:
    """In-house stains still waiting to be keyed into HosXP for billing.
    Mirrors isKeyableStain in the frontend's pages/Stain/stainFilters.ts."""
    return (
        db.query(func.count(SurgicalBlockStain.id))
        .join(
            AnatomicalPathologyTest,
            AnatomicalPathologyTest.id == SurgicalBlockStain.test_id,
        )
        .filter(is_keyable_stain(), SurgicalBlockStain.is_hosxp_keyed.is_(False))
        .scalar()
        or 0
    )


def _update_case_status_from_block_stains(db: Session, case_id: int) -> None:
    """Re-derive case status from remaining pending non-HE block stains.
    A case that is closed or waiting for the approver keeps its status."""
    case = db.get(SurgicalCase, case_id)
    if not case or case.status in SURGICAL_CONTENT_LOCKED:
        return

    rows = (
        db.query(AnatomicalPathologyTest.category)
        .join(SurgicalBlockStain, SurgicalBlockStain.test_id == AnatomicalPathologyTest.id)
        .join(SurgicalBlock, SurgicalBlock.id == SurgicalBlockStain.block_id)
        .join(SurgicalSpecimen, SurgicalSpecimen.id == SurgicalBlock.specimen_id)
        .filter(
            SurgicalSpecimen.case_id == case_id,
            SurgicalBlockStain.status == "pending",
        )
        .all()
    )
    categories = {r.category for r in rows}
    # ติดธงได้เฉพาะเคสที่เลยขั้น "stained" มาแล้ว — เหตุผลเดียวกับใน create_stain
    can_flag = surgical_at_or_past(case.status, "stained")
    if can_flag and "IHC" in categories:
        case.status = "pending immuno"
    elif can_flag and "Histochem" in categories:
        case.status = "pending special stains"
    elif case.status in SURGICAL_STAIN_HOLDS:
        # No pending IHC/Histochem stains remain — clear the flag. Without
        # this, deleting the last one left the case stuck showing a pending
        # state forever (this function otherwise only ever sets the flag,
        # never clears it).
        #
        # If the case already has an assigned pathologist, it was already
        # dispatched at least once — resolve back to "pending diagnosis"
        # rather than "stained", otherwise the case would reappear in the
        # Slide Dispatch "Manual Select" list (ManualSelectModal.tsx queries
        # status == "stained") as if it had never been sent out.
        case.status = "pending diagnosis" if case.pathologist_id else "stained"


def create_stain(db: Session, obj_in: StainCreate, registrar_id: int | None = None):
    """
    สร้างรายการย้อมใหม่ (สามารถระบุเลข slide_no เองหรือให้ระบบรันต่อก็ได้)
    """
    db_obj = SurgicalBlockStain(**obj_in.model_dump(exclude={"assist_pathologist_id"}))
    db.add(db_obj)
    db.flush()

    # Update case status when a pending IHC or special stain is ordered at block level
    if obj_in.test_id and not obj_in.is_recut:
        ap_test = db.get(AnatomicalPathologyTest, obj_in.test_id)
        if ap_test and ap_test.category in ("IHC", "Histochem"):
            block = db.get(SurgicalBlock, obj_in.block_id)
            if block and block.specimen_id:
                specimen = db.get(SurgicalSpecimen, block.specimen_id)
                if specimen:
                    case = db.get(SurgicalCase, specimen.case_id)
                    # สั่งย้อมก่อนสไลด์ออก = ย้อมไปในรอบปกติ ไม่ใช่ "เคสค้างรอ
                    # ผลย้อม" — ติดธงตอนนั้นมีแต่จะลบขั้นจริงของเคสทิ้ง
                    # (ดู surgical_specimen_ap_test_service.create_specimen_test)
                    if (
                        case
                        and case.status not in SURGICAL_CONTENT_LOCKED
                        and surgical_at_or_past(case.status, "stained")
                    ):
                        if ap_test.category == "IHC":
                            case.status = "pending immuno"
                        elif ap_test.category == "Histochem" and case.status != "pending immuno":
                            case.status = "pending special stains"

        # Ordering a Molecular-category test spawns its own M26- case, with this
        # Surgical case as parent — see app/his_export/README.md-style feature docs
        # in the plan; registrar_id is required since the case needs a creator.
        if ap_test and ap_test.category == "Molecular" and registrar_id is not None:
            from app.crud.molecular_case import create_molecular_case_from_stain

            create_molecular_case_from_stain(
                db,
                stain=db_obj,
                ap_test=ap_test,
                registrar_id=registrar_id,
                assist_pathologist_id=obj_in.assist_pathologist_id,
            )

    db.commit()
    db.refresh(db_obj)
    return db_obj


def get_stains_by_block(db: Session, block_id: int):
    """
    ดึงรายการย้อมทั้งหมดของตลับนั้นๆ
    """
    return (
        db.query(SurgicalBlockStain)
        .filter(SurgicalBlockStain.block_id == block_id)
        .all()
    )


def update_stain_status(db: Session, stain_id: int, status: str):
    """
    อัปเดตสถานะ เช่น จาก 'pending' เป็น 'stained'
    """
    db_obj = db.query(SurgicalBlockStain).get(stain_id)
    if db_obj:
        db_obj.status = status
        track_ready(db_obj)
        db.commit()
        db.refresh(db_obj)
    return db_obj


def update_stain(db: Session, stain_id: int, obj_in: StainUpdate, user_id: int | None = None):
    db_obj = db.query(SurgicalBlockStain).filter(SurgicalBlockStain.id == stain_id).first()
    if not db_obj:
        return None
    update_data = obj_in.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(db_obj, field, value)
    if update_data.get("status") == "stained" and user_id:
        db_obj.stained_by_id = user_id
    if "status" in update_data:
        track_ready(db_obj)
    db.commit()
    db.refresh(db_obj)
    return db_obj


def get_unprinted_stains(db: Session):
    """
    ดึงรายการแผ่นสไลด์ทั้งหมดที่ยังไม่ได้พิมพ์ (สำหรับหน้า Label Manager)
    """
    return (
        db.query(SurgicalBlockStain)
        .filter(SurgicalBlockStain.is_printed == False)
        .all()
    )


def delete_stain(db: Session, stain_id: int, actor_id: int | None = None) -> bool:
    """
    ลบรายการย้อมสไลด์ (Stain) ตาม ID
    """
    db_obj = (
        db.query(SurgicalBlockStain).filter(SurgicalBlockStain.id == stain_id).first()
    )
    if not db_obj:
        return False

    # If this stain had auto-spawned a Molecular case that's already been
    # reported (a signed-off clinical result), block the delete outright —
    # cancelling that side-effect-of-a-different-action is too destructive.
    # The user must explicitly cancel the Molecular case itself first.
    from app.crud.molecular_case import (
        cancel_or_delete_molecular_case_for_stain,
        get_reported_molecular_case_for_stain,
    )
    blocking_case = get_reported_molecular_case_for_stain(db, stain_id)
    if blocking_case:
        raise ValueError(
            f"Cannot delete: linked Molecular case {blocking_case.accession_no} has "
            "already been reported. Cancel that case explicitly first."
        )
    refusal = stain_order_delete_refusal(db, db_obj)
    if refusal:
        raise ValueError(refusal)

    try:
        block = db.get(SurgicalBlock, db_obj.block_id)
        case_id = None
        if block and block.specimen_id:
            specimen = db.get(SurgicalSpecimen, block.specimen_id)
            if specimen:
                case_id = specimen.case_id

        # If this stain had auto-spawned a Molecular case (category=Molecular
        # order — see create_stain above), resolve it before the stain itself
        # is gone: hard-delete if untouched, otherwise soft-cancel to keep
        # the accession/audit trail. Must run before db.delete(db_obj) since
        # MolecularCase.stain_id is ON DELETE SET NULL — the lookup below
        # would no longer find it once the stain row is actually removed.
        cancel_or_delete_molecular_case_for_stain(db, stain_id=stain_id, actor_id=actor_id)

        db.delete(db_obj)
        db.flush()

        if case_id:
            _update_case_status_from_block_stains(db, case_id)

        db.commit()
        return True
    except Exception as e:
        db.rollback()
        raise e


def get_stains(db: Session, skip: int = 0, limit: int = 100, status: str = None, is_external: bool = None, category: str = None):
    query = (
        db.query(SurgicalBlockStain)
        .options(
            joinedload(SurgicalBlockStain.test),
            joinedload(SurgicalBlockStain.block)
            .joinedload(SurgicalBlock.specimen)
            .joinedload(SurgicalSpecimen.case),
        )
    )
    if status:
        query = query.filter(SurgicalBlockStain.status == status)
    if status == "pending":
        # "pending" is the queue of slides waiting to be stained (StainRun's
        # selection list) — a slide can't be waiting on the stainer while its
        # block is still upstream in the pipeline. Same gate as get_stains_tree.
        query = query.join(SurgicalBlock).filter(stage_filter(db, "staining"))
    if is_external is not None or category is not None:
        query = query.join(AnatomicalPathologyTest, SurgicalBlockStain.test_id == AnatomicalPathologyTest.id)
        if is_external is not None:
            query = query.filter(AnatomicalPathologyTest.is_external == is_external)
        if category is not None:
            query = query.filter(AnatomicalPathologyTest.category == category)
    return query.offset(skip).limit(limit).all()


# แถม: ฟังก์ชันสำหรับ Filter เฉพาะตัวที่ยังไม่ได้ย้อม (เพื่อเอาไปแสดงในหน้า Create Run)
def get_pending_stains(db: Session, test_id: int = None):
    query = db.query(SurgicalBlockStain).filter(SurgicalBlockStain.status == "pending")
    if test_id:
        # กรองด้วย ID ของการทดสอบแทน String
        query = query.filter(SurgicalBlockStain.test_id == test_id)
    return query.all()


def get_stains_tree(
    db: Session, status: str = "pending", test_id: int = None
):  # 🚩 1. เปลี่ยนชื่อ param
    # A pending H&E order exists from the moment the block is created at grossing
    # (create_block seeds slide 1), so this list has to be gated on the block's
    # own pipeline stage — otherwise a block that was never processed, embedded
    # or cut would still be offered for staining.
    query = (
        db.query(SurgicalBlockStain)
        .join(SurgicalBlock)
        .join(SurgicalSpecimen)
        .join(SurgicalCase)
        .filter(stage_filter(db, "staining"))
        # Nothing more is stained on a cancelled case. Signed-out ones stay:
        # slides can still be pending for an addendum.
        .filter(SurgicalCase.status.is_distinct_from("cancelled"))
        # 🚩 2. โหลดความสัมพันธ์ของ 'test' (Master Data) เพิ่มเข้ามาด้วย
        .options(
            joinedload(SurgicalBlockStain.block)
            .joinedload(SurgicalBlock.specimen)
            .joinedload(SurgicalSpecimen.case),
            joinedload(
                SurgicalBlockStain.test
            ),  # ดึงข้อมูลจากตาราง AnatomicalPathologyTest
        )
        .filter(SurgicalBlockStain.status == status)
    )

    if test_id:
        query = query.filter(SurgicalBlockStain.test_id == test_id)

    items = query.order_by(
        SurgicalCase.accession_no.desc(),
        SurgicalSpecimen.specimen_label.asc(),
        SurgicalBlock.block_no.asc(),
    ).all()

    case_map = {}

    for stain in items:
        block = stain.block
        if not block or not block.specimen or not block.specimen.case:
            continue

        spec = block.specimen
        case = spec.case
        case_id = case.id

        if case_id not in case_map:
            case_map[case_id] = {
                "key": f"case-{case_id}",
                "title": case.accession_no,
                "isCase": True,
                "children": [],
            }

        # 🚩 4. ปรับการดึงชื่อสีย้อมมาแสดงผล
        # ใช้ชื่อจาก Master Data (stain.test.name)
        stain_display_name = (
            stain.test.name if stain.test else (stain.stain_name or "Unknown")
        )

        case_map[case_id]["children"].append(
            {
                "key": f"stain-{stain.id}",  # แนะนำให้ใส่ prefix เพื่อกัน key ซ้ำใน UI
                "id": stain.id,
                "block_id": block.id,
                "block_code": block.block_code,  # สำหรับใช้ใน logic สแกนบาร์โค้ดที่ Frontend
                "title": f"{block.block_code} - {stain_display_name}",
                "test_id": stain.test_id,
                "isCase": False,
            }
        )

    return list(case_map.values())


def get_additional_stains_by_case(db: Session, pathologist_id: int = None):
    """
    Returns all non-HE stain orders (IHC / Special stain) grouped by surgical case,
    with every status so pathologist can track: pending → sent (outlab) → stained → completed.
    """
    from app.models.anatomical_pathology_test import AnatomicalPathologyTest
    from app.models.ihc_result import IHCResult

    q = (
        db.query(SurgicalBlockStain)
        .join(AnatomicalPathologyTest, SurgicalBlockStain.test_id == AnatomicalPathologyTest.id)
        .join(SurgicalBlock, SurgicalBlockStain.block_id == SurgicalBlock.id)
        .join(SurgicalSpecimen, SurgicalBlock.specimen_id == SurgicalSpecimen.id)
        .join(SurgicalCase, SurgicalSpecimen.case_id == SurgicalCase.id)
        .options(
            joinedload(SurgicalBlockStain.test),
            joinedload(SurgicalBlockStain.block)
            .joinedload(SurgicalBlock.specimen)
            .joinedload(SurgicalSpecimen.case)
            .joinedload(SurgicalCase.patient),
        )
        .filter(
            or_(
                AnatomicalPathologyTest.system_code != "HE_ROUTINE",
                AnatomicalPathologyTest.system_code.is_(None),
            )
        )
    )
    if pathologist_id is not None:
        q = q.filter(SurgicalCase.pathologist_id == pathologist_id)
    items = q.order_by(SurgicalCase.accession_no.desc(), SurgicalBlock.id.asc()).all()

    specimen_ids = {
        stain.block.specimen.id
        for stain in items
        if stain.block and stain.block.specimen
    }
    interpreted_pairs: set = set()
    if specimen_ids:
        interpreted_pairs = {
            (r.surgical_specimen_id, r.ap_test_id)
            for r in db.query(IHCResult.surgical_specimen_id, IHCResult.ap_test_id)
            .filter(
                IHCResult.surgical_specimen_id.in_(specimen_ids),
                IHCResult.selected_option.isnot(None),
            )
            .all()
        }

    case_map: dict = {}
    for stain in items:
        block = stain.block
        if not block or not block.specimen or not block.specimen.case:
            continue
        case = block.specimen.case
        cid = case.id
        if cid not in case_map:
            case_map[cid] = {
                "case_id": cid,
                "accession_no": case.accession_no or "",
                "patient_name": case.patient.name if case.patient else "Unknown",
                "patient_ln": case.patient.ln if case.patient else None,
                "case_status": case.status,
                "stains": [],
                "_ihc_total": 0,
                "_ihc_done": 0,
            }
        case_map[cid]["stains"].append({
            "stain_id": stain.id,
            "block_code": block.block_code if hasattr(block, "block_code") else str(block.id),
            "test_name": stain.test.name if stain.test else "Unknown",
            "category": stain.test.category if stain.test else "-",
            "status": stain.status,
            "is_external": stain.test.is_external if stain.test else False,
        })
        if stain.test and stain.test.category == "IHC":
            case_map[cid]["_ihc_total"] += 1
            if (block.specimen.id, stain.test_id) in interpreted_pairs:
                case_map[cid]["_ihc_done"] += 1

    result = []
    for c in case_map.values():
        total = c.pop("_ihc_total")
        done = c.pop("_ihc_done")
        c["ihc_interpreted"] = None if total == 0 else (done == total)
        result.append(c)
    return result


def get_staining_runs(db: Session, skip: int = 0, limit: int = 100):
    """
    ดึงข้อมูลรอบการย้อม (Runs) และข้อมูลที่เกี่ยวข้องทั้งหมด
    เพื่อให้ @property ในระดับ Block และ Case ทำงานได้
    """
    return (
        db.query(SurgicalStainRun)
        .options(
            joinedload(SurgicalStainRun.details)
            .joinedload(SurgicalStainRunDetail.stain_order)
            .joinedload(SurgicalBlockStain.block)
            .joinedload(SurgicalBlock.specimen)
            .joinedload(SurgicalSpecimen.case),  # 🌟 หัวใจสำคัญ: โหลดให้ถึง Case
            joinedload(SurgicalStainRun.operator),
        )
        .order_by(SurgicalStainRun.started_at.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )


def delete_staining_run(db: Session, run_id: int) -> bool:
    # 1. ดึงข้อมูล Run พร้อมรายละเอียดสไลด์ข้างใน
    db_run = db.query(SurgicalStainRun).filter(SurgicalStainRun.id == run_id).first()

    if not db_run:
        return False

    refusal = staining_run_delete_refusal(
        db, [d.stain_order for d in db_run.details if d.stain_order]
    )
    if refusal:
        raise HTTPException(status_code=409, detail=refusal)

    try:
        # 2. Rollback สถานะของ Stain Orders แต่ละอันใน Run
        for detail in db_run.details:
            if detail.stain_order:
                # เปลี่ยนสถานะกลับเป็น pending เพื่อให้นำไปเข้า Run ใหม่ได้
                detail.stain_order.status = "pending"
                detail.stain_order.is_printed = False
                track_ready(detail.stain_order)

        # 3. ลบตัว Run (Relationship details จะถูกลบตามถ้าตั้ง cascade ไว้)
        db.delete(db_run)

        db.commit()
        return True
    except Exception as e:
        db.rollback()
        raise e

# --- Outlab Runs CRUD ---

def _assert_waiting_to_go_out(db: Session, obj_in: OutlabRunCreate) -> None:
    """Refuse a stain that is not waiting to go out ("pending"): the queue on
    the send-out page shows only those.

    Sending a stain again rewrote its status to "sent" and cleared ready_at,
    even for an IHC that had been read and reported on a signed-out case, and
    receiving the run then made it "stained". Unknown ids are refused too:
    each one would add a run detail pointing at nothing.
    """
    for model, ids in (
        (SurgicalBlockStain, obj_in.stain_ids),
        (NongyneCytologyStain, obj_in.nongyne_stain_ids),
    ):
        ids = list(dict.fromkeys(ids or []))
        if not ids:
            continue
        found = dict(db.query(model.id, model.status).filter(model.id.in_(ids)).all())
        missing = [i for i in ids if i not in found]
        if missing:
            raise HTTPException(status_code=404, detail=f"Stain not found: {missing}")
        not_pending = sorted(f"{i} ({status})" for i, status in found.items() if status != "pending")
        if not_pending:
            raise HTTPException(
                status_code=409,
                detail=(
                    "Only stains waiting to go out can be sent. Already sent, "
                    f"received or completed: {', '.join(not_pending)}"
                ),
            )


def create_outlab_run(db: Session, obj_in: OutlabRunCreate, user_id: int):
    import uuid
    _assert_waiting_to_go_out(db, obj_in)
    # สร้างรหัส run_no 
    run_no = f"OUTLAB-{uuid.uuid4().hex[:8].upper()}"

    db_run = SurgicalOutlabRun(
        run_no=run_no,
        destination_lab=obj_in.destination_lab,
        operator_id=user_id,
        status="sent",
        tracking_number=obj_in.tracking_number,
    )
    db.add(db_run)
    db.flush()  # เพื่อให้ได้ db_run.id

    # Surgical block stains and non-gyne stains go out in the same run (one
    # shipment to one lab); each detail points at one of the two tables.
    for model, ids, fk in (
        (SurgicalBlockStain, obj_in.stain_ids, "stain_id"),
        (NongyneCytologyStain, obj_in.nongyne_stain_ids, "nongyne_stain_id"),
    ):
        for stain_id in ids:
            # อัปเดตสถานะของสไลด์ว่าส่ง outlab แล้ว
            stain_order = db.get(model, stain_id)
            if stain_order:
                stain_order.status = "sent"
                track_ready(stain_order)  # a redo sent out again isn't readable any more

            db.add(SurgicalOutlabRunDetail(outlab_run_id=db_run.id, is_success=True, **{fk: stain_id}))

    db.commit()
    db.refresh(db_run)
    return db_run

def get_unkeyed_outlab_by_hn(db: Session) -> dict:
    """Group not-yet-HosXP-keyed outlab run details by patient HN, in one
    query — shared by the Today's Patients tab (via its own HTTP endpoint,
    replacing an earlier client-side N+1 loop over /surgical-cases?search=)
    and the scheduled_notifications worker, so both agree on what counts as
    "pending". Returns:
    {key: {"hn": str, "hospital_name": str | None, "patient_name": str,
    "items": [{"id", "accession_no", "block_code", "stain_name",
    "destination_lab"}, ...]}}.

    Both callers match the HN against the HIS, so cases known to belong to
    another hospital are left out. When the HIS's hospital isn't known every
    hospital's cases are listed, each hospital's patient on their own even if
    the HN is the same: `key` is the HN, plus the hospital for the second one.
    """
    his_hospital_id = get_his_hospital_id(db)
    by_hn: dict = {}
    keys: dict = {}

    def entry_for(case) -> Optional[dict]:
        hn = (case.hn or "").strip()
        if not hn:
            return None
        if his_hospital_id is not None and case.hospital_id not in (None, his_hospital_id):
            return None
        patient_name = full_patient_name(case.patient, default="-")
        group = (hn, case.hospital_id)
        if group not in keys:
            keys[group] = hn if hn not in by_hn else f"{hn}#{case.hospital_id or 0}"
            by_hn[keys[group]] = {
                "hn": hn,
                "hospital_name": case.hospital.name if case.hospital else None,
                "patient_name": patient_name,
                "items": [],
            }
        entry = by_hn[keys[group]]
        # Same hospital and HN but another name: one of them was keyed with a
        # wrong HN. Show both rather than file it under the first.
        if patient_name not in entry["patient_name"].split(" / "):
            entry["patient_name"] += f" / {patient_name}"
        return entry

    details = (
        db.query(SurgicalOutlabRunDetail)
        .options(
            joinedload(SurgicalOutlabRunDetail.stain_order)
            .joinedload(SurgicalBlockStain.test),
            joinedload(SurgicalOutlabRunDetail.stain_order)
            .joinedload(SurgicalBlockStain.block)
            .joinedload(SurgicalBlock.specimen)
            .joinedload(SurgicalSpecimen.case)
            .options(
                joinedload(SurgicalCase.patient).joinedload(Patient.title),
                joinedload(SurgicalCase.hospital),
            ),
            joinedload(SurgicalOutlabRunDetail.outlab_run),
        )
        .filter(SurgicalOutlabRunDetail.is_hosxp_keyed.is_(False))
        .order_by(SurgicalOutlabRunDetail.id)
        .all()
    )

    for detail in details:
        stain = detail.stain_order
        if not stain or not stain.block or not stain.block.specimen or not stain.block.specimen.case:
            continue
        case = stain.block.specimen.case
        entry = entry_for(case)
        if entry is None:
            continue
        entry["items"].append({
            "id": detail.id,
            "case_type": "surgical",
            "accession_no": case.accession_no,
            "block_code": stain.block.block_code,
            "stain_name": stain.test.name if stain.test else "Unknown",
            "destination_lab": detail.outlab_run.destination_lab if detail.outlab_run else None,
        })

    nongyne_details = (
        db.query(SurgicalOutlabRunDetail)
        .options(
            joinedload(SurgicalOutlabRunDetail.nongyne_stain_order)
            .joinedload(NongyneCytologyStain.test),
            joinedload(SurgicalOutlabRunDetail.nongyne_stain_order)
            .joinedload(NongyneCytologyStain.case)
            .options(
                joinedload(NongyneCytologyCase.patient).joinedload(Patient.title),
                joinedload(NongyneCytologyCase.hospital),
            ),
            joinedload(SurgicalOutlabRunDetail.outlab_run),
        )
        .filter(
            SurgicalOutlabRunDetail.nongyne_stain_id.isnot(None),
            SurgicalOutlabRunDetail.is_hosxp_keyed.is_(False),
        )
        .order_by(SurgicalOutlabRunDetail.id)
        .all()
    )
    for detail in nongyne_details:
        stain = detail.nongyne_stain_order
        case = stain.case if stain else None
        entry = entry_for(case) if case else None
        if entry is None:
            continue
        entry["items"].append({
            "id": detail.id,
            "case_type": "nongyne",
            "accession_no": case.accession_no,
            "block_code": None,
            "stain_name": stain.test.name if stain.test else "Unknown",
            "destination_lab": detail.outlab_run.destination_lab if detail.outlab_run else None,
        })

    return by_hn


def get_outlab_runs(db: Session, skip: int = 0, limit: int = 100):
    runs = (
        db.query(SurgicalOutlabRun)
        .options(
            joinedload(SurgicalOutlabRun.details)
            .joinedload(SurgicalOutlabRunDetail.stain_order)
            .joinedload(SurgicalBlockStain.block)
            .joinedload(SurgicalBlock.specimen)
            .joinedload(SurgicalSpecimen.case)
            .joinedload(SurgicalCase.patient),
            joinedload(SurgicalOutlabRun.details)
            .joinedload(SurgicalOutlabRunDetail.nongyne_stain_order)
            .joinedload(NongyneCytologyStain.case)
            .joinedload(NongyneCytologyCase.patient),
            joinedload(SurgicalOutlabRun.details)
            .joinedload(SurgicalOutlabRunDetail.nongyne_stain_order)
            .joinedload(NongyneCytologyStain.test),
            joinedload(SurgicalOutlabRun.operator),
            joinedload(SurgicalOutlabRun.received_by),
        )
        .order_by(SurgicalOutlabRun.sent_at.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )

    result = []
    for run in runs:
        details = []
        for detail in run.details:
            if detail.nongyne_stain_id is not None:
                details.append(_nongyne_outlab_detail(detail))
                continue
            stain = detail.stain_order
            accession_no = None
            block_code = None
            stain_dict = None
            hn = None
            hospital_id = None
            patient_name = None
            if stain:
                block = stain.block
                if block:
                    if block.specimen:
                        block_code = f"{block.specimen.specimen_label}{block.block_no}"
                        case = block.specimen.case
                        if case:
                            accession_no = case.accession_no
                            hn = case.hn
                            hospital_id = case.hospital_id
                            if case.patient:
                                patient_name = full_patient_name(case.patient) or None
                    else:
                        block_code = str(block.block_no)
                stain_dict = {
                    "id": stain.id,
                    "block_id": stain.block_id,
                    "test_id": stain.test_id,
                    "slide_no": stain.slide_no,
                    "status": stain.status,
                    "is_printed": stain.is_printed,
                    "printed_at": stain.printed_at,
                    "created_at": stain.created_at,
                    "accession_no": accession_no,
                    "block_code": block_code,
                    "block": None,
                    "test": {
                        "id": stain.test.id,
                        "name": stain.test.name,
                        "category": stain.test.category,
                        "price_tier_1": stain.test.price_tier_1,
                        "is_external": stain.test.is_external,
                    } if stain.test else None,
                }
            details.append({
                "id": detail.id,
                "stain_id": detail.stain_id,
                "nongyne_stain_id": None,
                "case_type": "surgical",
                "outlab_run_id": detail.outlab_run_id,
                "is_success": detail.is_success,
                "remark": detail.remark,
                "is_hosxp_keyed": bool(detail.is_hosxp_keyed),
                "hosxp_keyed_at": detail.hosxp_keyed_at,
                "received_at": detail.received_at,
                "received_by_id": detail.received_by_id,
                "accession_no": accession_no,
                "block_code": block_code,
                "hn": hn,
                "hospital_id": hospital_id,
                "patient_name": patient_name,
                "stain_order": stain_dict,
            })
        result.append({
            "id": run.id,
            "run_no": run.run_no,
            "destination_lab": run.destination_lab,
            "operator_id": run.operator_id,
            "sent_at": run.sent_at,
            "received_at": run.received_at,
            "received_by_id": run.received_by_id,
            "status": run.status,
            "tracking_number": run.tracking_number,
            "received_by_name": (run.received_by.full_name or run.received_by.username) if run.received_by else None,
            "details": details,
        })
    return result

def _nongyne_outlab_detail(detail) -> dict:
    """get_outlab_runs' row for a non-gyne slide: the surgical row's shape,
    with no block."""
    stain = detail.nongyne_stain_order
    case = stain.case if stain else None
    accession_no = case.accession_no if case else None
    stain_dict = None
    if stain:
        stain_dict = {
            "id": stain.id,
            "block_id": None,
            "test_id": stain.test_id,
            "slide_no": stain.slide_no,
            "status": stain.status,
            "is_printed": bool(stain.is_printed),
            "printed_at": stain.printed_at,
            "created_at": stain.created_at,
            "accession_no": accession_no,
            "block_code": None,
            "block": None,
            "test": {
                "id": stain.test.id,
                "name": stain.test.name,
                "category": stain.test.category,
                "price_tier_1": stain.test.price_tier_1,
                "is_external": stain.test.is_external,
            } if stain.test else None,
        }
    return {
        "id": detail.id,
        "stain_id": None,
        "nongyne_stain_id": detail.nongyne_stain_id,
        "case_type": "nongyne",
        "outlab_run_id": detail.outlab_run_id,
        "is_success": detail.is_success,
        "remark": detail.remark,
        "is_hosxp_keyed": bool(detail.is_hosxp_keyed),
        "hosxp_keyed_at": detail.hosxp_keyed_at,
        "received_at": detail.received_at,
        "received_by_id": detail.received_by_id,
        "accession_no": accession_no,
        "block_code": None,
        "hn": case.hn if case else None,
        "hospital_id": case.hospital_id if case else None,
        "patient_name": (full_patient_name(case.patient) or None) if case else None,
        "stain_order": stain_dict,
    }


def _recompute_outlab_run_status(db_run) -> None:
    """Derive run.status from each detail's received_at. Does not commit."""
    details = db_run.details
    if not details:
        return
    received_count = sum(1 for d in details if d.received_at is not None)
    if received_count == 0:
        db_run.status = "sent"
    elif received_count == len(details):
        if db_run.status != "received":
            db_run.status = "received"
            if db_run.received_at is None:
                db_run.received_at = local_now()
    else:
        db_run.status = "partial"


def _receive_outlab_run_details(db: Session, run_id: int, user_id: int, detail_ids=None):
    """
    Core logic: mark the given detail_ids (or ALL not-yet-received details
    when detail_ids is None) as received, flip their stain_order status
    sent -> stained, then recompute run.status. Idempotent: already-received
    detail_ids are skipped silently.
    """
    db_run = db.query(SurgicalOutlabRun).options(
        joinedload(SurgicalOutlabRun.details).joinedload(SurgicalOutlabRunDetail.stain_order),
        joinedload(SurgicalOutlabRun.details).joinedload(SurgicalOutlabRunDetail.nongyne_stain_order),
    ).filter(SurgicalOutlabRun.id == run_id).first()
    if not db_run:
        return None

    try:
        target_ids = set(detail_ids) if detail_ids is not None else None
        now = local_now()
        for detail in db_run.details:
            if target_ids is not None and detail.id not in target_ids:
                continue
            if detail.received_at is not None:
                continue
            detail.received_at = now
            detail.received_by_id = user_id
            slide = detail.slide
            if slide and slide.status == "sent":
                slide.status = "stained"
                track_ready(slide, at=now)

        _recompute_outlab_run_status(db_run)
        if db_run.status in ("partial", "received"):
            db_run.received_by_id = user_id

        db.commit()
        db.refresh(db_run)
        return db_run
    except Exception as e:
        db.rollback()
        raise e


def receive_outlab_run(db: Session, run_id: int, user_id: int):
    """Receive everything not yet received in this run."""
    return _receive_outlab_run_details(db, run_id, user_id, detail_ids=None)


def receive_outlab_run_details(db: Session, run_id: int, user_id: int, detail_ids: list[int]):
    """Receive a specific subset of details in this run."""
    if not detail_ids:
        return db.query(SurgicalOutlabRun).filter(SurgicalOutlabRun.id == run_id).first()
    return _receive_outlab_run_details(db, run_id, user_id, detail_ids=detail_ids)


def update_outlab_run(db: Session, run_id: int, obj_in):
    db_run = db.query(SurgicalOutlabRun).filter(SurgicalOutlabRun.id == run_id).first()
    if not db_run:
        return None
    if obj_in.tracking_number is not None:
        db_run.tracking_number = obj_in.tracking_number
    db.commit()
    db.refresh(db_run)
    return db_run


def toggle_stain_hosxp_keyed(db: Session, stain_id: int, keyed: bool) -> dict | None:
    """HosXP-keyed flag for an *internal* stain.

    The outlab equivalent (toggle_hosxp_keyed, below) writes to the run detail
    created when slides are dispatched. Internal stains never get one, so the
    flag lives on the stain row itself.
    """
    stain = db.query(SurgicalBlockStain).filter(SurgicalBlockStain.id == stain_id).first()
    if not stain:
        return None
    stain.is_hosxp_keyed = keyed
    stain.hosxp_keyed_at = local_now() if keyed else None
    db.commit()
    db.refresh(stain)
    return {"id": stain.id, "is_hosxp_keyed": stain.is_hosxp_keyed, "hosxp_keyed_at": stain.hosxp_keyed_at}


def toggle_hosxp_keyed(db: Session, detail_id: int, keyed: bool) -> dict | None:
    detail = db.query(SurgicalOutlabRunDetail).filter(SurgicalOutlabRunDetail.id == detail_id).first()
    if not detail:
        return None
    detail.is_hosxp_keyed = keyed
    detail.hosxp_keyed_at = local_now() if keyed else None
    db.commit()
    db.refresh(detail)
    return {"id": detail.id, "is_hosxp_keyed": detail.is_hosxp_keyed, "hosxp_keyed_at": detail.hosxp_keyed_at}


def delete_outlab_run(db: Session, run_id: int) -> bool:
    db_run = db.query(SurgicalOutlabRun).filter(SurgicalOutlabRun.id == run_id).first()
    if not db_run:
        return False

    refusal = outlab_run_delete_refusal(db_run.details)
    if refusal:
        raise HTTPException(status_code=409, detail=refusal)

    try:
        # เปลี่ยนสถานะกลับเป็น pending สำหรับ stain orders เดิม
        for detail in db_run.details:
            slide = detail.slide
            if slide:
                slide.status = "pending"
                track_ready(slide)

        db.delete(db_run)
        db.commit()
        return True
    except Exception as e:
        db.rollback()
        raise e
