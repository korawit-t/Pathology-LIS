import io
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from typing import List, Optional
from app.db.database import get_db
from app.crud.gyne_cyto_report import (
    publish_gyne_report,
    complete_gyne_review,
    get_reports_by_case,
    get_report_by_id,
    prepare_gyne_report_data,
    get_all_reports,
    get_pending_cosign_worklist_gyne,
)
from app.schemas.gyne_cyto_report import (
    GyneCytoReportResponse,
    GyneCytoReportPagination,
    GyneReportSignerCreate
)
from app.dependencies.auth import get_current_user
from app.models.user import User
from app.models.gyne_cyto_report import GyneCytoReport
from app.core.roles import (
    CAN_WRITE_GYNE_CYTO_REPORT,
    CAN_READ_GYNE_CYTO_REPORT,
    CAN_READ_UNRELEASED_GYNE_CYTO,
)
from app.dependencies.auth import (
    InternalStaffOnly,
    assert_hospital_scoped_access,
    assert_report_released,
    get_scoped_hospital_ids,
    sees_only_released_results,
)
from pydantic import BaseModel
from app.utils.report_hospital import report_hospital_id
from app.utils.released_view import released_view
from app.utils.time import local_now
from app.crud.report_archive import get_gyne_archive
from app.schemas.archive import ArchivePage
from app.dependencies.step_up import require_step_up

# Clinician and hospital accounts reach only the endpoints named here (what
# the results portal calls); see InternalStaffOnly before adding one.
router = APIRouter(
    prefix="/gyne-cyto-reports",
    tags=["Gyne Cyto Reports"],
    dependencies=[
        Depends(CAN_READ_GYNE_CYTO_REPORT),
        Depends(InternalStaffOnly(open_to_external={
            "read_gyne_archive",
            "get_report_pdf",
            "mark_gyne_report_read",
        })),
    ],
)

def build_gyne_barcode_value(case, report, opd_prefix: str, ipd_prefix: str, type_code: str) -> str:
    """Label barcode value for a gyne report, mirroring surgical's
    _build_barcode_value: visit number with the OPD prefix, else admission
    number with the IPD prefix, so HOSxP resolves every case type the same way.

    Gyne had no vn/an columns until revision cbf87c42dd0b and keyed off the HN.
    That remains the fallback, so cases registered before the columns existed —
    and any where the HIS import found no visit — keep producing exactly the
    barcode they always did.
    """
    vn = (getattr(case, "vn", "") or "").strip() if case else ""
    an = (getattr(case, "an", "") or "").strip() if case else ""
    if vn:
        return f"{opd_prefix}{type_code}{vn}"
    if an:
        return f"{ipd_prefix}{type_code}{an}"
    return f"{opd_prefix}{type_code}{report.patient_hn or report.accession_no}"


def _build_footer_barcode(db: Session, report) -> dict:
    """Barcode fields for the report footer, keyed off the report's own case.

    Empty when the case has no VN/AN: build_gyne_barcode_value falls back to the
    HN for the label sheet's benefit, but on the report that is a barcode the
    HIS cannot resolve, so the footer is left off entirely instead.

    The true mm come back with the symbol so the template can pin the <img> to
    them — see the surgical footer's comment on why CSS must not size it.
    """
    from app.models.gyne_cyto_case import GyneCytologyCase
    from app.crud.system_setting import get_master_settings
    from app.services.barcode_service import (
        generate_report_footer_barcode,
        has_scannable_visit,
    )

    case = db.query(GyneCytologyCase).filter(GyneCytologyCase.id == report.case_id).first()
    if not has_scannable_visit(case):
        return {}

    setting = get_master_settings(db)
    barcode_value = build_gyne_barcode_value(
        case,
        report,
        (setting.barcode_opd_prefix or "2") if setting else "2",
        (setting.barcode_ipd_prefix or "3") if setting else "3",
        (setting.barcode_gyne_type_code or "09") if setting else "09",
    )
    svg, width_mm, height_mm = generate_report_footer_barcode(barcode_value)
    return {
        "barcode_svg": svg,
        "barcode_value": barcode_value,
        "barcode_width_mm": width_mm,
        "barcode_height_mm": height_mm,
    }


class PublishReportRequest(BaseModel):
    signers: Optional[List[GyneReportSignerCreate]] = None
    is_abnormal: bool = False
    is_out_lab_consult: Optional[bool] = None
    consult_reason: Optional[str] = None


@router.get(
    "",
    response_model=GyneCytoReportPagination,
    dependencies=[Depends(CAN_READ_GYNE_CYTO_REPORT)]
)
def read_all_reports(
    skip: int = 0,
    limit: int = 20,
    search: str = None,
    status: Optional[str] = None,
    is_print: Optional[bool] = None,
    unprinted_first: bool = False,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """ดึงรายงานทั้งหมด (Pagination)"""
    released_only = sees_only_released_results(current_user, CAN_READ_GYNE_CYTO_REPORT)
    if released_only:
        status = "published"  # the print queue's own filter; nothing else is theirs to see
    reports = get_all_reports(
        db,
        skip=skip,
        limit=limit,
        search=search,
        status=status,
        is_print=is_print,
        unprinted_first=unprinted_first,
        exclude_cancelled_cases=released_only,
    )
    return released_view(current_user, reports, GyneCytoReportPagination, CAN_READ_GYNE_CYTO_REPORT)


@router.get(
    "/archive",
    response_model=ArchivePage,
)
def read_gyne_archive(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    search: Optional[str] = None,
    hospital_id: Optional[int] = Query(None),
    clinician: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed_hospital_ids = get_scoped_hospital_ids(current_user)
    if allowed_hospital_ids is not None:
        if hospital_id is not None and hospital_id not in allowed_hospital_ids:
            raise HTTPException(status_code=403, detail="Access denied.")
        hospital_ids = [hospital_id] if hospital_id is not None else list(allowed_hospital_ids)
    else:
        hospital_ids = [hospital_id] if hospital_id is not None else None
    return get_gyne_archive(
        db, page=page, size=size, search=search, hospital_ids=hospital_ids, clinician=clinician,
        published_only=sees_only_released_results(current_user, CAN_READ_GYNE_CYTO_REPORT),
    )


@router.post(
    "/{case_id}/publish",
    response_model=GyneCytoReportResponse,
    # Publishing is not reversible, so it re-checks the second factor even on a
    # browser trusted at login. No-op for users without MFA.
    dependencies=[Depends(CAN_WRITE_GYNE_CYTO_REPORT), Depends(require_step_up)]
)
def publish_report(
    case_id: int, 
    payload: PublishReportRequest, 
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """สร้างและเผยแพร่รายงาน (Snapshot) ทันที"""
    signers_data = [s.model_dump() for s in payload.signers] if payload.signers else None
    result = publish_gyne_report(
        db,
        case_id=case_id,
        signers=signers_data,
        current_user_id=current_user.id,
        is_abnormal=payload.is_abnormal,
        is_out_lab_consult=payload.is_out_lab_consult,
        consult_reason=payload.consult_reason,
    )
    from app.services.notification_service import notify_signed_out
    notify_signed_out(db, {
        "hn": result.patient_hn or "-",
        "name": result.patient_name or "-",
        "accession_no": result.accession_no or "-",
        "id_case": result.accession_no or "-",
        "clinician": result.clinician_name or "-",
    })
    return result


@router.get(
    "/cases/{case_id}",
    response_model=List[GyneCytoReportResponse],
    dependencies=[Depends(CAN_READ_GYNE_CYTO_REPORT)]
)
def read_report_history(case_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """ดึงประวัติรายงานของเคส"""
    from app.models.gyne_cyto_case import GyneCytologyCase

    case = db.query(GyneCytologyCase).filter(GyneCytologyCase.id == case_id).first()
    assert_hospital_scoped_access(current_user, case.hospital_id if case else None)

    reports = get_reports_by_case(db, case_id=case_id)
    if sees_only_released_results(current_user, CAN_READ_GYNE_CYTO_REPORT):
        reports = [r for r in reports if r.status == "published" and not case.is_cancelled]
    return released_view(current_user, reports, List[GyneCytoReportResponse], CAN_READ_GYNE_CYTO_REPORT)


@router.get(
    "/pending-cosign",
    response_model=GyneCytoReportPagination,
    dependencies=[Depends(CAN_READ_GYNE_CYTO_REPORT), Depends(CAN_READ_UNRELEASED_GYNE_CYTO)],
)
def read_pending_cosign_worklist_gyne(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    search: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return get_pending_cosign_worklist_gyne(
        db, user_id=current_user.id, page=page, size=size, search=search
    )


@router.get(
    "/{report_id}",
    response_model=GyneCytoReportResponse,
    dependencies=[Depends(CAN_READ_GYNE_CYTO_REPORT)]
)
def read_report(report_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """ดึงข้อมูลรายงานฉบับเดียว"""
    report = get_report_by_id(db, report_id=report_id)
    if not report:
        raise HTTPException(status_code=404, detail="Report not found")
    assert_hospital_scoped_access(current_user, report_hospital_id(report))
    assert_report_released(current_user, report, CAN_READ_GYNE_CYTO_REPORT)
    return report


class CompleteReviewRequest(BaseModel):
    review_result: str = "agree"   # "agree" | "disagree"
    review_note: Optional[str] = None
    discrepancy_level: Optional[str] = None  # "minor" | "major"
    is_out_lab_consult: Optional[bool] = None
    consult_reason: Optional[str] = None


# Agreeing publishes the report, so it re-checks the second factor as /publish
# does.
@router.post("/cases/{case_id}/complete-review", dependencies=[Depends(require_step_up)])
def complete_review(
    case_id: int,
    payload: CompleteReviewRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Pathologist completes QC review: agree → published, disagree → back to screened.

    Reviewer eligibility (CAN_REVIEW_GYNE_QC, no self-review) is enforced inside
    complete_gyne_review rather than as a route Depends, so every refusal is
    audit-logged before the 403 is returned."""
    return complete_gyne_review(
        db,
        case_id=case_id,
        reviewer_id=current_user.id,
        review_result=payload.review_result,
        review_note=payload.review_note,
        discrepancy_level=payload.discrepancy_level,
        is_out_lab_consult=payload.is_out_lab_consult,
        consult_reason=payload.consult_reason,
    )


@router.post("/cases/{case_id}/preview-data", dependencies=[Depends(CAN_READ_GYNE_CYTO_REPORT), Depends(CAN_READ_UNRELEASED_GYNE_CYTO)])
def preview_report_data(case_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """ดูข้อมูลที่จะใช้ในรายงานก่อน Publish"""
    from app.models.gyne_cyto_case import GyneCytologyCase

    case = db.query(GyneCytologyCase).filter(GyneCytologyCase.id == case_id).first()
    assert_hospital_scoped_access(current_user, case.hospital_id if case else None)

    data = prepare_gyne_report_data(db, case_id)
    if not data:
        raise HTTPException(status_code=404, detail="Case or Diagnosis not found")
    return data
from fastapi.responses import StreamingResponse

@router.get("/{report_id}/pdf", dependencies=[Depends(CAN_READ_GYNE_CYTO_REPORT)])
def get_report_pdf(
    report_id: int,
    with_barcode: bool = Query(False),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """ดาวน์โหลดรายงาน PDF"""
    report = get_report_by_id(db, report_id=report_id)
    if not report:
        raise HTTPException(status_code=404, detail="Report not found")
    assert_hospital_scoped_access(current_user, report_hospital_id(report))
    assert_report_released(current_user, report, CAN_READ_GYNE_CYTO_REPORT)

    barcode = _build_footer_barcode(db, report) if with_barcode else None

    from app.crud.gyne_cyto_report import get_gyne_report_pdf
    pdf_blob = get_gyne_report_pdf(
        db, case_id=report.case_id, is_preview=False, report_id=report_id, barcode=barcode
    )

    return StreamingResponse(
        io.BytesIO(pdf_blob),
        media_type="application/pdf",
        headers={"Content-Disposition": f"inline; filename=report_{report.accession_no}.pdf"}
    )


@router.get("/cases/{case_id}/preview-pdf", dependencies=[Depends(CAN_READ_GYNE_CYTO_REPORT), Depends(CAN_READ_UNRELEASED_GYNE_CYTO)])
def preview_report_pdf(case_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """พรีวิวรายงาน PDF ก่อนส่งผล"""
    from app.crud.gyne_cyto_report import get_gyne_report_pdf
    from app.models.gyne_cyto_case import GyneCytologyCase

    case = db.query(GyneCytologyCase).filter(GyneCytologyCase.id == case_id).first()
    assert_hospital_scoped_access(current_user, case.hospital_id if case else None)

    pdf_blob = get_gyne_report_pdf(db, case_id=case_id, is_preview=True)
    if not pdf_blob:
        raise HTTPException(status_code=404, detail="Case or Diagnosis not found")
        
    return StreamingResponse(
        io.BytesIO(pdf_blob),
        media_type="application/pdf"
    )


@router.patch("/{report_id}/print-status", dependencies=[Depends(CAN_READ_GYNE_CYTO_REPORT)])
def update_gyne_print_status(report_id: int, payload: dict, db: Session = Depends(get_db)):
    report = db.query(GyneCytoReport).filter(GyneCytoReport.id == report_id).first()
    if not report:
        raise HTTPException(status_code=404, detail="Report not found")
    report.is_print = payload.get("is_print", True)
    db.commit()
    db.refresh(report)
    return {"message": "Print status updated successfully", "is_print": report.is_print}


@router.post("/barcode-pdf", dependencies=[Depends(CAN_READ_GYNE_CYTO_REPORT)])
def generate_gyne_barcode_pdf(payload: dict, db: Session = Depends(get_db)):
    from app.crud.system_setting import get_master_settings
    from app.services.barcode_service import generate_code39_base64_img
    from app.services.pdf_service import generate_pdf_blob

    report_ids = payload.get("report_ids", [])
    if not report_ids:
        raise HTTPException(status_code=400, detail="report_ids is required")

    from app.models.gyne_cyto_case import GyneCytologyCase

    setting = get_master_settings(db)
    type_code = (setting.barcode_gyne_type_code or "09") if setting else "09"
    opd_prefix = (setting.barcode_opd_prefix or "2") if setting else "2"
    ipd_prefix = (setting.barcode_ipd_prefix or "3") if setting else "3"

    labels = []
    for rid in report_ids:
        report = db.query(GyneCytoReport).filter(GyneCytoReport.id == rid).first()
        if not report:
            continue
        case = (
            db.query(GyneCytologyCase).filter(GyneCytologyCase.id == report.case_id).first()
            if report.case_id
            else None
        )
        barcode_value = build_gyne_barcode_value(
            case, report, opd_prefix, ipd_prefix, type_code
        )
        barcode_svg, barcode_width_mm, barcode_height_mm = generate_code39_base64_img(barcode_value)
        labels.append({
            "accession_no": report.accession_no,
            "patient_title": report.patient_title or "",
            "patient_name": report.patient_name,
            "patient_ln": report.patient_ln or "",
            "patient_hn": report.patient_hn,
            "patient_age": report.patient_age,
            "patient_age_display": str(report.patient_age) if report.patient_age else "-",
            "patient_gender": report.patient_gender,
            "hospital_name": report.hospital_name,
            "barcode_svg": barcode_svg,
            "barcode_value": barcode_value,
            "barcode_type": f"Gyne HN: {report.patient_hn}",
            "barcode_width_mm": barcode_width_mm,
            "barcode_height_mm": barcode_height_mm,
        })

    if not labels:
        raise HTTPException(status_code=404, detail="No valid reports found")

    pdf_blob = generate_pdf_blob(
        {"labels": labels},
        template_name="reports/barcode_label_template.html",
    )
    return StreamingResponse(
        io.BytesIO(pdf_blob),
        media_type="application/pdf",
        headers={"Content-Disposition": "inline; filename=gyne_barcode_labels.pdf"},
    )


@router.post("/{report_id}/mark-read")
def mark_gyne_report_read(report_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    report = db.query(GyneCytoReport).filter(GyneCytoReport.id == report_id).first()
    if not report:
        raise HTTPException(status_code=404, detail="Report not found")
    assert_hospital_scoped_access(current_user, report_hospital_id(report))
    if not report.is_read:
        report.is_read = True
        report.read_at = local_now()
        db.commit()
    return {"success": True, "report_id": report_id}
