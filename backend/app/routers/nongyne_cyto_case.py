import os
import uuid
from fastapi import APIRouter, Depends, HTTPException, status, Query, UploadFile, File, Form
from app.utils import storage_paths
from app.utils.case_lock import assert_request_file_deletable
from app.utils.file_handler import validate_and_sanitize
from app.utils.storage_paths import resolve_stored_file
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from typing import Any, List, Optional
from datetime import datetime, date, time

from app.db.database import get_db
from app.schemas.nongyne_cyto_case import (
    NongyneCytologyCaseCreate,
    NongyneCytologyCaseUpdate,
    NongyneCytologyCaseResponse,
    NongyneCytologyListResponse,
    NongyneCaseCancelRequest,
    NongyneDisposalCandidateList,
    NongyneDisposalCandidateResponse,
    NongyneSpecimenStorageBulkUpdate,
)
from app.crud import nongyne_cyto_case as crud
from app.crud.consult_pdf import save_consult_pdf, clear_consult_pdf
from app.schemas.cyto_path_correlation import SendToPathologistRequest
from app.core.roles import (
    CAN_UPLOAD_OUTLAB_RESULT,
    CAN_CANCEL_CASE,
    CAN_DELETE_CASE,
    CAN_MANAGE_NONGYNE_SPECIMEN_STORAGE,
    CAN_READ_CYTO_STATISTICS,
    CAN_WRITE_NONGYNE_CYTO_REPORT,
)
from app.crud import nongyne_specimen_disposal_batch as disposal_crud
from app.dependencies.auth import get_current_user, assert_hospital_scoped_access, get_scoped_hospital_ids
from app.models.nongyne_request_file import NongyneRequestFile
from app.models.nongyne_cyto_case import NongyneCytologyCase
from app.models.user import User
from app.utils.report_release import add_first_out_at

router = APIRouter(prefix="/nongyne-cytology", tags=["Nongyne Cytology"])


@router.post(
    "",
    response_model=NongyneCytologyCaseResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_case(
    case_in: NongyneCytologyCaseCreate,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
):
    """
    สร้างเคส Non-Gyne Cytology ใหม่ (ระบบจะรัน Accession No. และบันทึกผู้ลงทะเบียนอัตโนมัติ)
    """
    return crud.create_nongyne_case(db=db, obj_in=case_in, registrar_id=current_user.id)


@router.get("", response_model=NongyneCytologyListResponse)
def read_cases(
    skip: int = 0,
    limit: int = 20,
    search: str = None,
    status: str = None,
    assigned_to_me: bool = False,
    signer_id: Optional[int] = Query(None),
    exclude_signed_by: Optional[int] = Query(None),
    hospital_id: Optional[int] = Query(None),
    medical_scheme_id: Optional[int] = Query(None),
    is_out_lab_consult: bool = None,
    consult_status: str = None,
    is_cell_block: bool = None,
    cell_block_status: str = None,
    is_reported: bool = None,
    patient_id: Optional[int] = Query(None),
    date_from: Optional[date] = Query(None),
    date_to: Optional[date] = Query(None),
    stain_status: Optional[str] = Query(None),
    is_screened: Optional[bool] = Query(None),
    is_pending: Optional[bool] = Query(None),
    is_express: Optional[bool] = Query(None),
    prioritize_unreported: Optional[bool] = Query(None),
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
):
    assigned_user_id = current_user.id if assigned_to_me else None

    allowed_hospital_ids = get_scoped_hospital_ids(current_user)
    if allowed_hospital_ids is not None:
        if not allowed_hospital_ids:
            raise HTTPException(status_code=403, detail="No hospital assigned to this account")
        if hospital_id is not None and hospital_id not in allowed_hospital_ids:
            raise HTTPException(status_code=403, detail="Access denied.")

    return crud.get_nongyne_cases(
        db=db,
        skip=skip,
        limit=limit,
        search=search,
        status=status,
        assigned_user_id=assigned_user_id,
        signer_id=signer_id,
        exclude_signed_by=exclude_signed_by,
        hospital_id=hospital_id,
        hospital_ids=list(allowed_hospital_ids) if (allowed_hospital_ids is not None and hospital_id is None) else None,
        medical_scheme_id=medical_scheme_id,
        is_out_lab_consult=is_out_lab_consult,
        consult_status=consult_status,
        is_cell_block=is_cell_block,
        cell_block_status=cell_block_status,
        is_reported=is_reported,
        is_screened=is_screened,
        is_pending=is_pending,
        patient_id=patient_id,
        date_from=datetime.combine(date_from, time.min) if date_from else None,
        date_to=datetime.combine(date_to, time.max) if date_to else None,
        stain_status=stain_status,
        is_express=is_express,
        prioritize_unreported=prioritize_unreported,
    )


@router.get("/statistics", dependencies=[Depends(CAN_READ_CYTO_STATISTICS)])
def read_nongyne_statistics(
    start_date: str,
    end_date: str,
    pathologist_id: int = None,
    cytotechnologist_id: int = None,
    db: Session = Depends(get_db),
):
    from datetime import date as date_type
    start = date_type.fromisoformat(start_date)
    end = date_type.fromisoformat(end_date)
    return crud.get_nongyne_statistics(db, start, end, pathologist_id, cytotechnologist_id)


@router.get("/slide-quality-stats", dependencies=[Depends(CAN_READ_CYTO_STATISTICS)])
def read_nongyne_slide_quality_stats(
    start_date: str,
    end_date: str,
    db: Session = Depends(get_db),
):
    from datetime import date as date_type
    start = date_type.fromisoformat(start_date)
    end = date_type.fromisoformat(end_date)
    return crud.get_nongyne_slide_quality_stats(db, start, end)


@router.get("/tat-stats")
def get_nongyne_tat_stats(
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    db: Session = Depends(get_db),
    _: Any = Depends(get_current_user),
):
    from collections import defaultdict
    from app.crud.system_setting import get_master_settings
    from app.utils.tat import get_holiday_dates, business_days_between

    setting = get_master_settings(db)
    target_days = (setting.non_gyne_tat_days if setting else None) or 5
    express_target_days = (setting.non_gyne_express_tat_days if setting else None) or 3
    holidays = get_holiday_dates(db)

    filters = [
        NongyneCytologyCase.registered_at.isnot(None),
    ]
    if date_from:
        filters.append(NongyneCytologyCase.registered_at >= datetime.combine(date_from, time.min))
    if date_to:
        filters.append(NongyneCytologyCase.registered_at <= datetime.combine(date_to, time.max))

    cases = (
        add_first_out_at(
            db.query(NongyneCytologyCase.id, NongyneCytologyCase.registered_at, NongyneCytologyCase.is_express),
            NongyneCytologyCase,
        )
        .filter(*filters)
        .all()
    )
    cases = [c for c in cases if c.first_out_at]

    empty_dist = {"lt3": 0, "t3_5": 0, "t5_10": 0, "gt10": 0}
    empty = {
        "avg_tat_days": 0,
        "routine_avg_days": 0,
        "express_avg_days": 0,
        "total_reported": 0,
        "on_time_count": 0,
        "on_time_pct": 0,
        "target_days": target_days,
        "express_target_days": express_target_days,
        "distribution": {**empty_dist},
        "routine_distribution": {**empty_dist},
        "express_distribution": {**empty_dist},
        "monthly": [],
    }
    if not cases:
        return empty

    monthly_map: dict = defaultdict(lambda: {"count": 0, "total_days": 0.0})
    dist = {"lt3": 0, "t3_5": 0, "t5_10": 0, "gt10": 0}
    routine_dist = {"lt3": 0, "t3_5": 0, "t5_10": 0, "gt10": 0}
    express_dist = {"lt3": 0, "t3_5": 0, "t5_10": 0, "gt10": 0}
    routine_total, routine_n = 0.0, 0
    express_total, express_n = 0.0, 0
    on_time_count = 0

    for c in cases:
        tat = business_days_between(c.registered_at, c.first_out_at, holidays)
        month_key = c.registered_at.strftime("%Y-%m")
        monthly_map[month_key]["count"] += 1
        monthly_map[month_key]["total_days"] += tat
        t = express_target_days if c.is_express else target_days
        if tat <= t:
            on_time_count += 1
        sub_dist = express_dist if c.is_express else routine_dist
        if c.is_express:
            express_total += tat; express_n += 1
        else:
            routine_total += tat; routine_n += 1
        for d in (dist, sub_dist):
            if tat < 3: d["lt3"] += 1
            elif tat < 5: d["t3_5"] += 1
            elif tat <= 10: d["t5_10"] += 1
            else: d["gt10"] += 1

    total_n = len(cases)
    grand_total = routine_total + express_total
    monthly = sorted(
        [{"month": k, "case_count": v["count"], "avg_days": round(v["total_days"] / v["count"], 1)}
         for k, v in monthly_map.items()],
        key=lambda x: x["month"],
    )
    return {
        "avg_tat_days": round(grand_total / total_n, 1),
        "routine_avg_days": round(routine_total / routine_n, 1) if routine_n else 0,
        "express_avg_days": round(express_total / express_n, 1) if express_n else 0,
        "total_reported": total_n,
        "on_time_count": on_time_count,
        "on_time_pct": round(on_time_count / total_n * 100, 1),
        "target_days": target_days,
        "express_target_days": express_target_days,
        "distribution": dist,
        "routine_distribution": routine_dist,
        "express_distribution": express_dist,
        "monthly": monthly,
    }


# =====================================================================
# Specimen Storage
# =====================================================================


@router.get("/storage/unstored", response_model=List[NongyneDisposalCandidateResponse])
def list_unstored_specimens(
    search: Optional[str] = None,
    db: Session = Depends(get_db),
    _: Any = Depends(CAN_MANAGE_NONGYNE_SPECIMEN_STORAGE),
):
    """เคสที่ยังไม่ได้ระบุที่เก็บสิ่งส่งตรวจ"""
    return crud.get_unstored_nongyne_cases(db, search=search)


@router.get("/storage/stored", response_model=NongyneDisposalCandidateList)
def list_stored_specimens(
    skip: int = 0,
    limit: int = 20,
    search: Optional[str] = None,
    db: Session = Depends(get_db),
    _: Any = Depends(CAN_MANAGE_NONGYNE_SPECIMEN_STORAGE),
):
    """เคสที่ระบุที่เก็บแล้วและยังไม่ถูกทำลาย"""
    data = crud.get_stored_nongyne_cases(db, skip=skip, limit=limit, search=search)
    data["retention_days"] = disposal_crud.get_retention_days(db)
    return data


@router.post(
    "/storage/bulk-update", response_model=List[NongyneDisposalCandidateResponse]
)
def bulk_update_storage(
    payload: NongyneSpecimenStorageBulkUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: Any = Depends(CAN_MANAGE_NONGYNE_SPECIMEN_STORAGE),
):
    """ระบุที่เก็บให้หลายเคสพร้อมกัน"""
    return crud.bulk_update_nongyne_storage_status(
        db,
        case_ids=payload.case_ids,
        container_number=payload.container_number,
        user_id=current_user.id,
    )


# =====================================================================
# Specimen Disposal
# ประกาศไว้ก่อน /{case_id} เพื่อให้อ่านเป็นชุดเดียวกับ endpoint ทำลายฝั่ง surgical
# (app/routers/surgical_case.py section "storage")
# =====================================================================


@router.get("/disposal/candidates", response_model=NongyneDisposalCandidateList)
def list_disposal_candidates(
    bucket: str = Query("due", pattern="^(due|not_due|blocked)$"),
    skip: int = 0,
    limit: int = 20,
    search: Optional[str] = None,
    db: Session = Depends(get_db),
    _: Any = Depends(CAN_MANAGE_NONGYNE_SPECIMEN_STORAGE),
):
    """เคสที่รอทิ้ง แยกตามถัง due / not_due / blocked

    retention_days ถูกส่งกลับไปด้วยเพื่อให้หน้าจอโชว์เกณฑ์ที่ backend ใช้จริง
    ไม่ต้องไปเดาเองหรือ hardcode
    """
    retention_days = disposal_crud.get_retention_days(db)
    data = crud.get_disposal_candidates(
        db,
        bucket=bucket,
        skip=skip,
        limit=limit,
        search=search,
        retention_days=retention_days,
    )
    return data


@router.get("/disposal/disposed", response_model=NongyneDisposalCandidateList)
def list_disposed_specimens(
    skip: int = 0,
    limit: int = 20,
    search: Optional[str] = None,
    db: Session = Depends(get_db),
    _: Any = Depends(CAN_MANAGE_NONGYNE_SPECIMEN_STORAGE),
):
    data = crud.get_disposed_nongyne_cases(db, skip=skip, limit=limit, search=search)
    data["retention_days"] = disposal_crud.get_retention_days(db)
    return data


@router.get("/{case_id}", response_model=NongyneCytologyCaseResponse)
def read_case(case_id: int, db: Session = Depends(get_db), current_user: Any = Depends(get_current_user)):
    db_case = crud.get_nongyne_case(db, case_id=case_id)
    if not db_case:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ไม่พบข้อมูลเคส")
    assert_hospital_scoped_access(current_user, db_case.hospital_id)
    return db_case


@router.patch("/{case_id}", response_model=NongyneCytologyCaseResponse)
def update_case_info(
    case_id: int,
    case_in: NongyneCytologyCaseUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    db_case = crud.get_nongyne_case(db, case_id=case_id)
    if not db_case:
        raise HTTPException(status_code=404, detail="Case not found")
    # A hospital-scoped account may edit only its own hospitals' cases, and
    # may not move one into a hospital outside its scope.
    assert_hospital_scoped_access(current_user, db_case.hospital_id)
    if case_in.hospital_id is not None:
        assert_hospital_scoped_access(current_user, case_in.hospital_id)
    # The diagnosis pages save these two with the case. They are part of the
    # result, so changing one takes the role that writes the report.
    for flag in ("has_malignancy", "has_critical"):
        if flag in case_in.model_fields_set and bool(getattr(case_in, flag)) != bool(getattr(db_case, flag)):
            CAN_WRITE_NONGYNE_CYTO_REPORT(current_user)

    return crud.update_nongyne_case(db=db, db_obj=db_case, obj_in=case_in, user_id=current_user.id)


@router.delete("/{case_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_case(case_id: int, db: Session = Depends(get_db), _: User = Depends(CAN_DELETE_CASE)):
    success = crud.delete_nongyne_case(db=db, case_id=case_id)
    if not success:
        raise HTTPException(
            status_code=404, detail="Case not found or cannot be deleted"
        )
    return None


@router.post("/{case_id}/cancel", response_model=NongyneCytologyCaseResponse)
def cancel_case(
    case_id: int,
    payload: NongyneCaseCancelRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(CAN_CANCEL_CASE),
):
    db_case = crud.cancel_nongyne_case(
        db, case_id=case_id, user_id=current_user.id, reason=payload.reason
    )
    if not db_case:
        raise HTTPException(status_code=404, detail="Case not found")
    return db_case


@router.post(
    "/{case_id}/send-to-pathologist",
    response_model=NongyneCytologyCaseResponse,
    dependencies=[Depends(CAN_WRITE_NONGYNE_CYTO_REPORT)],
)
def send_to_pathologist(
    case_id: int,
    payload: SendToPathologistRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """One atomic hand-off replacing the client's PATCH-then-PUT pair."""
    return crud.send_nongyne_to_pathologist(
        db,
        case_id=case_id,
        pathologist_id=payload.pathologist_id,
        current_user_id=current_user.id,
        status_override=payload.status,
        signers=payload.signers,
    )


@router.post("/{case_id}/request-files", response_model=None)
async def upload_request_file(
    case_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
):
    case = db.query(NongyneCytologyCase).filter(NongyneCytologyCase.id == case_id).first()
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")
    assert_hospital_scoped_access(current_user, case.hospital_id)

    # Validate magic bytes, enforce 30 MB cap, strip EXIF for images
    data, ext = validate_and_sanitize(file, allowed="mixed")

    unique_filename = f"{uuid.uuid4()}.{ext}"
    try:
        file_path = str(storage_paths.save(f"requests/{unique_filename}", data))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to save file: {str(e)}")

    record = NongyneRequestFile(
        case_id=case_id,
        file_path=file_path,
        file_name=file.filename,
        file_type=file.content_type,
        uploaded_by_id=current_user.id,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return {"message": "File uploaded successfully", "file_id": record.id}


@router.get("/request-files/{file_id}")
def download_request_file(
    file_id: int,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
):
    req_file = db.query(NongyneRequestFile).filter(NongyneRequestFile.id == file_id).first()
    if not req_file:
        raise HTTPException(status_code=404, detail="File not found")
    case = db.query(NongyneCytologyCase).filter(NongyneCytologyCase.id == req_file.case_id).first()
    assert_hospital_scoped_access(current_user, case.hospital_id if case else None)
    stored_file = resolve_stored_file(req_file.file_path)
    if not stored_file:
        raise HTTPException(status_code=404, detail="Physical file not found on server")
    return FileResponse(path=stored_file, filename=req_file.file_name, media_type=req_file.file_type)


@router.delete("/request-files/{file_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_request_file(
    file_id: int,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
):
    req_file = db.query(NongyneRequestFile).filter(NongyneRequestFile.id == file_id).first()
    if not req_file:
        raise HTTPException(status_code=404, detail="File not found")
    case = db.query(NongyneCytologyCase).filter(NongyneCytologyCase.id == req_file.case_id).first()
    assert_hospital_scoped_access(current_user, case.hospital_id if case else None)
    assert_request_file_deletable(db, case)
    stored_file = resolve_stored_file(req_file.file_path)
    if stored_file:
        os.remove(stored_file)
    db.delete(req_file)
    db.commit()
    return None


# --- 📂 Consult PDF Endpoints ---

@router.post("/{case_id}/consult-pdf", response_model=None)
async def upload_consult_pdf(
    case_id: int,
    file: UploadFile = File(...),
    received_at: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    current_user: Any = Depends(CAN_UPLOAD_OUTLAB_RESULT),
):
    case = db.query(NongyneCytologyCase).filter(NongyneCytologyCase.id == case_id).first()
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")
    assert_hospital_scoped_access(current_user, case.hospital_id)

    save_consult_pdf(db, case, "nongyne", file, received_at, current_user.id)

    return {"message": "Uploaded successfully"}


@router.delete("/{case_id}/consult-pdf")
def delete_consult_pdf(
    case_id: int,
    db: Session = Depends(get_db),
    current_user: Any = Depends(CAN_UPLOAD_OUTLAB_RESULT),
):
    case = db.query(NongyneCytologyCase).filter(NongyneCytologyCase.id == case_id).first()
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")
    assert_hospital_scoped_access(current_user, case.hospital_id)

    clear_consult_pdf(db, case, "nongyne")
    return {"message": "Consult PDF removed successfully"}


@router.get("/{case_id}/consult-pdf")
def download_consult_pdf(
    case_id: int,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
):
    case = db.query(NongyneCytologyCase).filter(NongyneCytologyCase.id == case_id).first()
    if not case:
        raise HTTPException(status_code=404, detail="File not found")
    assert_hospital_scoped_access(current_user, case.hospital_id)
    consult_pdf = resolve_stored_file(case.consult_pdf_path)
    if not consult_pdf:
        raise HTTPException(status_code=404, detail="File not found")

    return FileResponse(
        path=consult_pdf,
        filename=consult_pdf.name,
        media_type="application/pdf",
    )
