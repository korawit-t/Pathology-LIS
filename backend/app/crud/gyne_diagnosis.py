from sqlalchemy.orm import Session
from fastapi import HTTPException
from app.models.gyne_diagnosis import GyneDiagnosis, GyneSpecimenAdequacy, GyneDiagnosisCategory
from app.models.gyne_cyto_case import GyneCytologyCase
from app.schemas.gyne_diagnosis import GyneDiagnosisCreate, GyneDiagnosisUpdate
from app.utils.consult_lock import assert_consult_not_locked
from app.utils.diagnosis_lock import closed_case_error, is_closed, split_update_of_closed_case
from app.utils.release_guard import assert_not_cancelled
from app.crud.gyne_qc_guard import assert_not_awaiting_qc
from app.crud.system_setting import get_master_settings
from app.utils.report_text import text_changed
from app.utils.signatures import reconcile_signatures, without_signatures
from app.utils.time import local_now
from typing import Optional


# What a signature on a gyne result is given to.
_RESULT_FIELDS = (
    "adequacy_id",
    "endocervical_status_id",
    "quality_id",
    "category_1_id",
    "category_2_id",
    "adequacy",
    "category",
    "interpretation",
    "note",
)


def _verify_signers_on_save(
    db: Session, data: dict, row: Optional[GyneDiagnosis], actor_id: Optional[int]
) -> None:
    """Under 'Require All Signatures (Gyne)' a save can add only the saver's own
    signature — anyone else's signed_at stays as recorded (or is cleared), and
    goes when the save changes the result they signed. The publish gate trusts
    these saved signatures, so they must be real."""
    settings = get_master_settings(db)
    if not (settings and settings.require_all_gyne_sign):
        return
    on_record = row.signers if row else None
    if row is not None and text_changed(row, data, _RESULT_FIELDS):
        # A save that leaves the signers out would keep them as they are.
        if "signers" not in data:
            data["signers"] = without_signatures(on_record)
        on_record = None
    if data.get("signers") is None:
        return
    data["signers"] = reconcile_signatures(
        data["signers"], on_record, actor_id, local_now().isoformat()
    )


def _refuse_closed_case(db: Session, case, attempted: str, actor_id: Optional[int]) -> None:
    """Raise for a case whose diagnosis may not change. Under QC review it is
    the 409 every other way round that review gets, which also records the try."""
    assert_not_awaiting_qc(db, case, attempted=attempted, user_id=actor_id)
    raise closed_case_error(case, "Use Revise to correct it.")


# --- Master Data CRUD ---

def get_specimen_adequacies(db: Session, group_type: Optional[str] = None):
    query = db.query(GyneSpecimenAdequacy)
    if group_type:
        query = query.filter(GyneSpecimenAdequacy.group_type == group_type)
    return query.all()


def get_diagnosis_categories(db: Session, parent_id: Optional[int] = None, main_only: bool = False):
    query = db.query(GyneDiagnosisCategory)
    
    if main_only:
        query = query.filter(GyneDiagnosisCategory.parent_id == None)
    elif parent_id is not None:
        query = query.filter(GyneDiagnosisCategory.parent_id == parent_id)
        
    return query.all()


# --- Diagnosis CRUD ---

def get_diagnosis_by_id(db: Session, diag_id: int):
    return db.query(GyneDiagnosis).filter(GyneDiagnosis.id == diag_id).first()


def create_initial_diagnosis(
    db: Session, diag_in: GyneDiagnosisCreate, actor_id: Optional[int] = None
):
    case = db.query(GyneCytologyCase).filter(GyneCytologyCase.id == diag_in.case_id).first()
    assert_consult_not_locked(case)
    if is_closed(case, "gyne"):
        _refuse_closed_case(db, case, "create_diagnosis", actor_id)
    # A second one would also be "current", and which of the two the report is
    # built from would be up to the database.
    if get_current_diagnosis(db, diag_in.case_id):
        raise HTTPException(
            status_code=409,
            detail="This case already has a diagnosis. Reload the page to see it before saving again.",
        )

    data = diag_in.model_dump(mode='json')
    _verify_signers_on_save(db, data, None, actor_id)
    db_diag = GyneDiagnosis(**data)
    db.add(db_diag)
    db.commit()
    db.refresh(db_diag)
    
    # Update Case Status if needed (e.g. to 'reported' or 'screened')
    # db.query(GyneCytologyCase).filter(GyneCytologyCase.id == diag_in.case_id).update({"status": "reported"})
    # db.commit()
    
    return db_diag


def revise_diagnosis(
    db: Session, diag_id: int, diag_in: GyneDiagnosisUpdate, actor_id: Optional[int] = None
):
    try:
        # 1. ค้นหา Record เดิมที่ยังใช้งานอยู่
        old_diag = (
            db.query(GyneDiagnosis)
            .filter(GyneDiagnosis.id == diag_id, GyneDiagnosis.is_current == True)
            .with_for_update()
            .first()
        )  # ใช้ with_for_update เพื่อ Lock row กันคนอื่นแก้พร้อมกัน

        if not old_diag:
            raise HTTPException(status_code=404, detail="Current diagnosis not found")

        case = db.query(GyneCytologyCase).filter(GyneCytologyCase.id == old_diag.case_id).first()
        assert_consult_not_locked(case)
        # Revising flips the case to "revised", which would drop it out of QC
        # review before anyone gave a verdict.
        assert_not_awaiting_qc(db, case, attempted="revise_diagnosis")
        # It would also take a cancelled case out of "cancelled".
        assert_not_cancelled(case)

        # 2. ปิดสถานะของเดิม
        old_diag.is_current = False

        # 3. เตรียมข้อมูลสำหรับเวอร์ชันใหม่
        # ดึงข้อมูลเดิมมาเป็นฐาน (Base)
        update_data = diag_in.model_dump(exclude_unset=True, mode='json')
        # A revision is a new result: nobody has signed it yet, except the
        # person saving it if they say so.
        _verify_signers_on_save(db, update_data, None, actor_id)

        # สร้าง Object ใหม่โดยคัดลอกค่าจาก old_diag
        # เราต้อง map field ใหม่ๆ ด้วย
        new_diag = GyneDiagnosis(
            case_id=old_diag.case_id,
            # Old fields
            adequacy=update_data.get("adequacy", old_diag.adequacy),
            category=update_data.get("category", old_diag.category),
            interpretation=update_data.get("interpretation", old_diag.interpretation),
            note=update_data.get("note", old_diag.note),
            
            # New fields
            adequacy_id=update_data.get("adequacy_id", old_diag.adequacy_id),
            endocervical_status_id=update_data.get("endocervical_status_id", old_diag.endocervical_status_id),
            quality_id=update_data.get("quality_id", old_diag.quality_id),
            category_1_id=update_data.get("category_1_id", old_diag.category_1_id),
            category_2_id=update_data.get("category_2_id", old_diag.category_2_id),
            
            signers=update_data.get("signers", without_signatures(old_diag.signers)),
            
            revised_reason=update_data.get("revised_reason"),
            version=old_diag.version + 1,
            is_current=True,
        )

        db.add(new_diag)

        # 4. อัปเดตสถานะเคส
        db.query(GyneCytologyCase).filter(
            GyneCytologyCase.id == old_diag.case_id
        ).update({"status": "revised"})

        db.commit()
        db.refresh(new_diag)
        return new_diag

    except Exception as e:
        db.rollback()  # ถ้ามีอะไรพลาด ให้คืนค่าทั้งหมด ป้องกัน Data Inconsistency
        raise e


def update_diagnosis(
    db: Session, diag_id: int, diag_in: GyneDiagnosisUpdate, actor_id: Optional[int] = None
):
    db_diag = db.query(GyneDiagnosis).filter(GyneDiagnosis.id == diag_id).first()
    if not db_diag:
        return None

    case = db.query(GyneCytologyCase).filter(GyneCytologyCase.id == db_diag.case_id).first()
    assert_consult_not_locked(case)

    if not db_diag.is_current:
        raise HTTPException(
            status_code=409,
            detail="This version has been replaced by a revision. Reload the page to see the current one.",
        )

    update_data = diag_in.model_dump(exclude_unset=True, mode='json')
    _verify_signers_on_save(db, update_data, db_diag, actor_id)
    if is_closed(case, "gyne"):
        update_data, refused = split_update_of_closed_case(case, db_diag, update_data)
        if refused:
            _refuse_closed_case(db, case, "update_diagnosis", actor_id)
    for key, value in update_data.items():
        setattr(db_diag, key, value)
        
    db.commit()
    db.refresh(db_diag)
    return db_diag


def get_current_diagnosis(db: Session, case_id: int):
    return (
        db.query(GyneDiagnosis)
        .filter(GyneDiagnosis.case_id == case_id, GyneDiagnosis.is_current == True)
        .first()
    )


def get_diagnosis_history(db: Session, case_id: int):
    return (
        db.query(GyneDiagnosis)
        .filter(GyneDiagnosis.case_id == case_id)
        .order_by(GyneDiagnosis.version.desc())
        .all()
    )
