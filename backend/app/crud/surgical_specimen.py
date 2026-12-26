from sqlalchemy.orm import Session
from app.utils.time import local_now
from fastapi import HTTPException
from app.models.surgical_specimen import SurgicalSpecimen
from app.schemas.surgical_specimen import SurgicalSpecimenUpdate, SurgicalSpecimenCreate
from app.enums.case_states import surgical_past
from app.crud.surgical_block import delete_block_refusal
from app.utils.surgical_labels import (
    SCHEME_NUMBER_LETTER,
    case_label_scheme,
    case_labels_fixed,
    configured_scheme,
    lock_case,
    next_specimen_label,
    resequence_case_blocks,
    scheme_of_labels,
    specimen_label_at,
)


def get_specimen(db: Session, specimen_id: int):
    return db.query(SurgicalSpecimen).filter(SurgicalSpecimen.id == specimen_id).first()


def _specimen_for_update(db: Session, specimen_id: int) -> SurgicalSpecimen | None:
    """The specimen, read after its case is locked: whoever saves the case's
    gross text (this page or the report page) takes turns."""
    case_id = (
        db.query(SurgicalSpecimen.case_id)
        .filter(SurgicalSpecimen.id == specimen_id)
        .scalar()
    )
    if case_id is None:
        return None
    lock_case(db, case_id)
    return get_specimen(db, specimen_id)


def _apply_update(db_obj: SurgicalSpecimen, obj_in: SurgicalSpecimenUpdate) -> None:
    """Put the fields that were sent on the specimen. 412 when its gross text
    is not the one the page had loaded.

    A draft's text is not in the audit log, so text written over by a page
    left open could not be brought back."""
    update_data = obj_in.model_dump(exclude_unset=True)
    base = update_data.pop("base_gross_description", None)
    if base is not None and "gross_description" in update_data:
        on_record = db_obj.gross_description or ""
        # Already the text being sent: a retry, or both typed the same.
        if on_record not in (base, update_data["gross_description"] or ""):
            raise HTTPException(
                status_code=412,
                detail=(
                    "Someone has saved newer gross text for this specimen since "
                    "you opened it. Yours was not saved."
                ),
            )
    for field, value in update_data.items():
        setattr(db_obj, field, value)


def update_specimen_gross(
    db: Session, specimen_id: int, obj_in: SurgicalSpecimenUpdate, current_user_id: int
):
    # 1. ดึง Object มาจาก DB
    db_obj = _specimen_for_update(db, specimen_id)
    if not db_obj:
        return None

    # 2. แกะข้อมูลจาก Schema และอัปเดต Audit Field
    _apply_update(db_obj, obj_in)

    # 🚩 บันทึกว่าใครเป็นคนแก้ไขล่าสุด
    db_obj.updated_by_id = current_user_id

    try:
        db.add(db_obj)
        db.flush()
        db.refresh(db_obj)

        # 3. จัดการสถานะ SurgicalCase (Logic เดิมของคุณ)
        parent_case = db_obj.case
        if parent_case:
            all_specs = parent_case.specimens

            def is_complete(desc):
                if not desc:
                    return False
                content = (
                    desc.replace("<p>", "")
                    .replace("</p>", "")
                    .replace("<br>", "")
                    .strip()
                )
                return len(content) > 0

            is_all_filled = all(is_complete(s.gross_description) for s in all_specs)

            # เคยไล่รายชื่อสถานะไว้ตรงนี้ด้วยมือ แล้วลืม "sectioned" — เคสที่ตัดสไลด์
            # ไปแล้วจึงถูกดึงสถานะกลับได้ ตอนนี้คำนวณจาก SURGICAL_SPINE ที่เดียว
            # (แทนที่ point fix ใน 2437abe ที่เติม "sectioned" เข้าเซ็ตตรง ๆ — วิธีนี้
            # ปิด "cancelled" ที่ commit นั้นระบุว่าเว้นไว้ให้ด้วยในตัว)
            already_past_gross = surgical_past(parent_case.status, "grossed")

            if is_all_filled:
                parent_case.is_grossed = True
                if not parent_case.gross_at:
                    parent_case.gross_at = local_now()
                # Only set to grossed if not already further along in workflow
                if not already_past_gross:
                    parent_case.status = "grossed"
            else:
                # Don't revert status if case is already past grossed stage
                if not already_past_gross:
                    parent_case.status = "in progress"
                    parent_case.is_grossed = False

            db.add(parent_case)

        db.commit()
        db.refresh(db_obj)
        return db_obj

    except Exception as e:
        db.rollback()
        raise e


def update_specimen_gross_draft(
    db: Session, specimen_id: int, obj_in: SurgicalSpecimenUpdate, current_user_id: int
):
    """Save gross description as draft - does NOT change parent case status."""
    db_obj = _specimen_for_update(db, specimen_id)
    if not db_obj:
        return None

    _apply_update(db_obj, obj_in)

    db_obj.updated_by_id = current_user_id

    try:
        db.add(db_obj)
        db.commit()
        db.refresh(db_obj)
        return db_obj
    except Exception as e:
        db.rollback()
        raise e


def create_specimen(db: Session, obj_in: SurgicalSpecimenCreate, current_user_id: int):
    # 1. หา Label ถัดไป — แบบ (A, B, C หรือ 1, 2, 3) ตามชิ้นเนื้อที่เคสมีอยู่แล้ว
    # setting ใช้เฉพาะชิ้นแรกของเคส จึงสลับ setting แล้วเคสเดิมไม่เปลี่ยน
    existing_labels = [
        row[0]
        for row in db.query(SurgicalSpecimen.specimen_label)
        .filter(SurgicalSpecimen.case_id == obj_in.surgical_case_id)
        .all()
    ]
    scheme = scheme_of_labels(existing_labels) or configured_scheme(db)
    next_label = next_specimen_label(existing_labels, scheme)

    # 2. สร้าง Object พร้อม Audit Field
    db_obj = SurgicalSpecimen(
        case_id=obj_in.surgical_case_id,
        specimen_label=next_label,
        specimen_name=obj_in.specimen_name,
        updated_by_id=current_user_id,  # 🚩 ใครเป็นคนสร้าง
    )

    try:
        db.add(db_obj)
        db.commit()
        db.refresh(db_obj)
        return db_obj
    except Exception as e:
        db.rollback()
        raise e


def delete_specimen(db: Session, specimen_id: int, current_user_id: int):
    """Delete a specimen that never left the gross room.

    While the whole case is still in the gross room the specimens after it are
    re-labelled to close the gap. Once anything has left (``case_labels_fixed``)
    nothing is renamed, whatever ``surgical_block_delete_mode`` says: cassettes
    and slides of the other specimens already carry their labels, and a slide
    marked B1 must not become another specimen's B1.
    """
    db_obj = db.query(SurgicalSpecimen).get(specimen_id)
    if not db_obj:
        return None

    case_id = db_obj.case_id
    lock_case(db, case_id)
    scheme = case_label_scheme(db, case_id)
    # Checked before deleting: this specimen's block may be the only one that
    # has left the gross room.
    labels_fixed = case_labels_fixed(db, case_id)

    # Deleting a specimen deletes its blocks, so each has to be deletable itself
    for block in db_obj.blocks:
        refusal = delete_block_refusal(block)
        if refusal:
            raise HTTPException(
                status_code=400,
                detail=f"Specimen {db_obj.specimen_label} can't be deleted. {refusal}",
            )

    try:
        db.delete(db_obj)
        db.flush()

        if not labels_fixed:
            remaining_specs = (
                db.query(SurgicalSpecimen)
                .filter(SurgicalSpecimen.case_id == case_id)
                .order_by(SurgicalSpecimen.id.asc())
                .all()
            )
            for index, spec in enumerate(remaining_specs):
                spec.specimen_label = specimen_label_at(index, scheme)
                spec.updated_by_id = current_user_id  # บันทึกว่าใครเป็นคนรันเลขใหม่
                db.add(spec)

            # Case-wide block letters follow specimen order in the gross room
            if scheme == SCHEME_NUMBER_LETTER:
                resequence_case_blocks(db, case_id)

        db.commit()
        return True
    except Exception as e:
        db.rollback()
        raise e


def update_specimen(
    db: Session, specimen_id: int, obj_in: SurgicalSpecimenUpdate, current_user_id: int
):
    db_obj = _specimen_for_update(db, specimen_id)
    if not db_obj:
        return None

    _apply_update(db_obj, obj_in)

    # 🚩 บันทึก Audit Field
    db_obj.updated_by_id = current_user_id

    try:
        db.add(db_obj)
        db.commit()
        db.refresh(db_obj)
        return db_obj
    except Exception as e:
        db.rollback()
        raise e
