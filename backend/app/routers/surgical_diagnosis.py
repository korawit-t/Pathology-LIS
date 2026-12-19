from app.schemas.surgical_bulk import BulkSaveDraft
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List
from app.db.database import get_db

# อัปเดตการ Import Schema ให้ตรงกับชื่อใหม่
from app.schemas.surgical_diagnosis import (
    SurgicalDiagnosisCreate,
    SurgicalDiagnosisUpdate,
    SurgicalDiagnosisResponse,
)
from app.crud import surgical_diagnosis as crud
from app.crud.surgical_report import finalize_and_snapshot_orchestrator
from app.models.surgical_diagnosis import SurgicalDiagnosis
from app.dependencies.auth import (
    get_current_user,
    assert_hospital_scoped_access,
    get_scoped_hospital_ids,
)
from app.core.roles import CAN_WRITE_REPORT, CAN_READ_REPORT, CAN_READ_UNRELEASED_WORK
from app.dependencies.step_up import require_step_up
from app.models.surgical_case import SurgicalCase
from app.models.surgical_specimen import SurgicalSpecimen
from app.core.roles import CAN_MANAGE_SETTINGS

router = APIRouter(prefix="/surgical-diagnoses", tags=["Surgical Diagnoses"])


@router.post(
    "",
    response_model=SurgicalDiagnosisResponse,
    dependencies=[Depends(CAN_WRITE_REPORT)],
)
def create_diagnosis_entry(
    diag_in: SurgicalDiagnosisCreate, db: Session = Depends(get_db)
):
    # ไม่ต้องดัก Error 400 ตรงนี้แล้ว
    # ปล่อยให้ crud.create_diagnosis จัดการตามลำดับ (Order)
    return crud.create_diagnosis(db, diag_in)


# --- 3. ดึงประวัติการวินิจฉัยทั้งหมดของชิ้นเนื้อ (Cumulative View) ---
@router.get(
    "/specimen/{specimen_id}",
    response_model=List[SurgicalDiagnosisResponse],
    dependencies=[Depends(CAN_READ_REPORT), Depends(CAN_READ_UNRELEASED_WORK)],
)
def get_cumulative_diagnoses(
    specimen_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    # 🔒 Object-level authz: external (hospital/clinician) users only within their hospital.
    specimen = db.query(SurgicalSpecimen).filter(SurgicalSpecimen.id == specimen_id).first()
    case = (
        db.query(SurgicalCase).filter(SurgicalCase.id == specimen.case_id).first()
        if specimen
        else None
    )
    assert_hospital_scoped_access(current_user, case.hospital_id if case else None)
    return crud.list_diagnoses_by_specimen(db, specimen_id)


@router.get(
    "/case/{case_id}",
    response_model=List[SurgicalDiagnosisResponse],
    dependencies=[Depends(CAN_READ_REPORT), Depends(CAN_READ_UNRELEASED_WORK)],
)
def get_case_diagnoses(
    case_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """
    ดึงข้อมูลการวินิจฉัยทั้งหมดที่เกี่ยวข้องกับเคสนี้
    (ใช้สำหรับหน้า Report Preview หรือ Dashboard สรุปผลของเคส)
    """
    # 🔒 Object-level authz: external (hospital/clinician) users only within their hospital.
    case = db.query(SurgicalCase).filter(SurgicalCase.id == case_id).first()
    assert_hospital_scoped_access(current_user, case.hospital_id if case else None)
    diagnoses = crud.list_diagnoses_by_case(db, case_id)
    return diagnoses


# --- 4. แก้ไขการวินิจฉัย (เฉพาะตอนเป็น Draft) ---
@router.patch(
    "/{diagnosis_id}",
    response_model=SurgicalDiagnosisResponse,
    dependencies=[Depends(CAN_WRITE_REPORT)],
)
def update_diagnosis(
    diagnosis_id: int,
    diag_update: SurgicalDiagnosisUpdate,
    db: Session = Depends(get_db),
):
    db_diag = crud.get_diagnosis(db, diagnosis_id)
    if not db_diag:
        raise HTTPException(status_code=404, detail="Diagnosis record not found")

    if db_diag.status == "signed":
        raise HTTPException(
            status_code=403,
            detail="Cannot edit signed diagnosis. Use 'Next Entry' for Addendum/Revision.",
        )

    return crud.update_diagnosis(db, diagnosis_id, diag_update)


# --- 5. ลบการวินิจฉัย (เฉพาะ Draft ล่าสุดเท่านั้น) ---
@router.delete("/{diagnosis_id}", dependencies=[Depends(CAN_MANAGE_SETTINGS)])
def delete_draft_diagnosis(diagnosis_id: int, db: Session = Depends(get_db)):
    db_diag = crud.get_diagnosis(db, diagnosis_id)
    if not db_diag:
        raise HTTPException(status_code=404, detail="Diagnosis record not found")

    if db_diag.status == "signed":
        raise HTTPException(
            status_code=400,
            detail="Signed diagnosis cannot be deleted for audit integrity.",
        )

    crud.delete_diagnosis(db, diagnosis_id)
    return {"detail": "Draft diagnosis deleted"}


@router.delete(
    "/case/{case_id}/case-level-draft",
    dependencies=[Depends(CAN_WRITE_REPORT)],  # was unguarded — unauthenticated destructive delete
)
def delete_case_level_draft(case_id: int, db: Session = Depends(get_db)):
    # 🚩 เปลี่ยนจาก models.SurgicalDiagnosis เป็น SurgicalDiagnosis เฉยๆ ตามที่ Import มา
    draft = (
        db.query(SurgicalDiagnosis)
        .filter(
            SurgicalDiagnosis.case_id == case_id,
            SurgicalDiagnosis.diagnosis_level == "CASE",
            SurgicalDiagnosis.status == "draft",
        )
        .first()
    )

    if draft:
        db.delete(draft)
        db.commit()
        return {"message": "Case-level draft deleted successfully"}

    return {"message": "No case-level draft found"}


# --- 6. ดึงประวัติการวินิจฉัยทั้งหมดของคนไข้ (Historical View) ---
@router.get(
    "/patient/{patient_id}",
    response_model=List[SurgicalDiagnosisResponse],
    dependencies=[Depends(CAN_READ_REPORT), Depends(CAN_READ_UNRELEASED_WORK)],
)
def get_patient_historical_diagnoses(
    patient_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    # 🔒 External users see only their hospital(s)' diagnoses; internal staff = all.
    allowed = get_scoped_hospital_ids(current_user)
    return crud.get_diagnoses_by_patient(db, patient_id=patient_id, hospital_ids=allowed)


@router.post(
    "/bulk-save-draft", dependencies=[Depends(CAN_WRITE_REPORT)]  # บังคับสิทธิ์เขียน Report
)
def save_bulk_draft(
    *,
    db: Session = Depends(get_db),
    data: BulkSaveDraft,
    current_user=Depends(get_current_user),
):
    """
    บันทึกร่างผลการวินิจฉัยแบบกลุ่ม (Bulk Save Draft)
    ครอบคลุมทั้งข้อมูลเคส, Gross Description และผลการวินิจฉัยรายชิ้น
    """
    try:
        # เรียกใช้ Orchestrator ที่คุณเตรียมไว้
        result = crud.bulk_save_draft_orchestrator(db, data, current_user.id)
        return result
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=400, detail=f"Could not save bulk draft: {str(e)}"
        )


@router.post(
    "/{case_id}/finalize",  # เปลี่ยนเป็น POST เพราะมีการสร้าง Snapshot
    # Signs the case out exactly as /surgical-reports/{id}/finalize-snapshot
    # does, so it asks for the second factor the same way.
    dependencies=[Depends(CAN_WRITE_REPORT), Depends(require_step_up)],
)
def finalize_case_endpoint(
    case_id: int,
    data: BulkSaveDraft,  # ใช้ Schema เดียวกับ Save Draft เพื่อรับข้อมูลล่าสุดก่อนปิดเคส
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    try:
        # 🔒 ผู้เซ็นชื่อต้องมาจากผู้ใช้ที่ยืนยันตัวตนแล้วเท่านั้น ห้ามเชื่อค่าจาก client
        report_snapshot = finalize_and_snapshot_orchestrator(
            db, case_id, data, current_user.id
        )

        if not report_snapshot:
            raise HTTPException(
                status_code=400, detail="การเซ็นชื่อยังไม่ครบถ้วน หรือไม่สามารถปิดเคสได้"
            )

        return {
            "message": "Finalized and Snapshot created successfully",
            "report_id": report_snapshot.id,
            "status": report_snapshot.status,
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))
