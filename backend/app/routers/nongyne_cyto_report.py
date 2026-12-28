from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from typing import List, Optional
from app.utils.report_hospital import report_hospital_id
from app.utils.released_view import released_view
from app.utils.time import local_now
import io

from app.db.database import get_db
from app.crud.system_setting import get_settings as get_system_settings
from app.crud.nongyne_cyto_report import (
    publish_nongyne_report,
    get_reports_by_case,
    get_report_by_id,
    prepare_nongyne_report_data,
    prepare_nongyne_report_pdf_data,
    get_nongyne_snapshot_pdf_data,
    get_all_reports,
    get_pending_cosign_worklist_nongyne,
)
from app.schemas.nongyne_cyto_report import (
    NongyneCytoReportResponse,
    NongyneCytoReportPagination,
    NongyneReportSignerCreate,
)
from app.dependencies.auth import (
    InternalStaffOnly,
    assert_hospital_scoped_access,
    assert_report_released,
    get_current_user,
    get_scoped_hospital_ids,
    sees_only_released_results,
)
from app.models.user import User
from app.models.nongyne_cyto_report import NongyneCytoReport
from app.core.roles import CAN_SIGN_OUT_NONGYNE_CYTO, CAN_READ_NONGYNE_CYTO_REPORT, CAN_READ_UNRELEASED_NONGYNE_CYTO
from pydantic import BaseModel
from app.crud.report_archive import get_nongyne_archive
from app.schemas.archive import ArchivePage
from app.dependencies.step_up import require_step_up

# Clinician and hospital accounts reach only the endpoints named here (what
# the results portal calls); see InternalStaffOnly before adding one.
router = APIRouter(
    prefix="/nongyne-cyto-reports",
    tags=["Nongyne Cyto Reports"],
    dependencies=[
        Depends(CAN_READ_NONGYNE_CYTO_REPORT),
        Depends(InternalStaffOnly(open_to_external={
            "read_nongyne_archive",
            "get_report_pdf",
            "mark_nongyne_report_read",
        })),
    ],
)


def build_nongyne_barcode_value(
    case, report, opd_prefix: str, ipd_prefix: str, type_code: str
) -> tuple[str, str]:
    """Barcode value for a non-gyne report, mirroring surgical's
    _build_barcode_value: visit number with the OPD prefix, else admission
    number with the IPD prefix, so HOSxP resolves every case type the same way.

    Non-gyne registration did not capture VN/AN until commit 33a1b04, so cases
    registered before it have neither and fall back to the accession number —
    unprefixed, since there is no visit for HOSxP to resolve.

    Returns (barcode_value, barcode_type_label).
    """
    vn = ((case.vn if case else "") or "").strip()
    an = ((case.an if case else "") or "").strip()
    if vn:
        return f"{opd_prefix}{type_code}{vn}", f"OPD VN: {vn}"
    if an:
        return f"{ipd_prefix}{type_code}{an}", f"IPD AN: {an}"
    return (report.accession_no or report.patient_hn or ""), "Accession No."


class PublishReportRequest(BaseModel):
    signers: Optional[List[NongyneReportSignerCreate]] = None
    is_pending: bool = False
    pending_reason: Optional[str] = None
    is_out_lab_consult: Optional[bool] = None
    consult_reason: Optional[str] = None


@router.get("", response_model=NongyneCytoReportPagination)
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
    released_only = sees_only_released_results(current_user, CAN_READ_NONGYNE_CYTO_REPORT)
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
    return released_view(current_user, reports, NongyneCytoReportPagination, CAN_READ_NONGYNE_CYTO_REPORT)


@router.get("/archive", response_model=ArchivePage)
def read_nongyne_archive(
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
    return get_nongyne_archive(
        db, page=page, size=size, search=search, hospital_ids=hospital_ids, clinician=clinician,
        published_only=sees_only_released_results(current_user, CAN_READ_NONGYNE_CYTO_REPORT),
    )


@router.post(
    "/{case_id}/publish",
    response_model=NongyneCytoReportResponse,
    # Publishing is not reversible, so it re-checks the second factor even on a
    # browser trusted at login. No-op for users without MFA.
    dependencies=[Depends(CAN_SIGN_OUT_NONGYNE_CYTO), Depends(require_step_up)],
)
def publish_report(
    case_id: int,
    payload: PublishReportRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    signers_data = [s.model_dump() for s in payload.signers] if payload.signers else None
    result = publish_nongyne_report(
        db,
        case_id=case_id,
        signers=signers_data,
        current_user_id=current_user.id,
        is_pending=payload.is_pending,
        pending_reason=payload.pending_reason,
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


@router.get("/cases/{case_id}", response_model=List[NongyneCytoReportResponse])
def read_report_history(case_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    from app.models.nongyne_cyto_case import NongyneCytologyCase

    case = db.query(NongyneCytologyCase).filter(NongyneCytologyCase.id == case_id).first()
    assert_hospital_scoped_access(current_user, case.hospital_id if case else None)

    reports = get_reports_by_case(db, case_id=case_id)
    if sees_only_released_results(current_user, CAN_READ_NONGYNE_CYTO_REPORT):
        reports = [r for r in reports if r.status == "published" and not case.is_cancelled]
    return released_view(current_user, reports, List[NongyneCytoReportResponse], CAN_READ_NONGYNE_CYTO_REPORT)


@router.get("/pending-cosign", response_model=NongyneCytoReportPagination, dependencies=[Depends(CAN_READ_UNRELEASED_NONGYNE_CYTO)])
def read_pending_cosign_worklist_nongyne(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    search: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return get_pending_cosign_worklist_nongyne(
        db, user_id=current_user.id, page=page, size=size, search=search
    )


@router.get("/{report_id}", response_model=NongyneCytoReportResponse)
def read_report(report_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    report = get_report_by_id(db, report_id=report_id)
    if not report:
        raise HTTPException(status_code=404, detail="Report not found")
    assert_hospital_scoped_access(current_user, report_hospital_id(report))
    assert_report_released(current_user, report, CAN_READ_NONGYNE_CYTO_REPORT)
    return report


@router.post("/cases/{case_id}/preview-data", dependencies=[Depends(CAN_READ_UNRELEASED_NONGYNE_CYTO)])
def preview_report_data(case_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    from app.models.nongyne_cyto_case import NongyneCytologyCase

    case = db.query(NongyneCytologyCase).filter(NongyneCytologyCase.id == case_id).first()
    assert_hospital_scoped_access(current_user, case.hospital_id if case else None)

    data = prepare_nongyne_report_data(db, case_id)
    if not data:
        raise HTTPException(status_code=404, detail="Case or Diagnosis not found")
    return data


@router.get("/cases/{case_id}/preview-pdf", dependencies=[Depends(CAN_READ_UNRELEASED_NONGYNE_CYTO)])
def preview_report_pdf(
    case_id: int,
    db: Session = Depends(get_db),
    is_pending: bool = False,
    pending_reason: Optional[str] = None,
    current_user: User = Depends(get_current_user),
):
    from app.models.nongyne_cyto_case import NongyneCytologyCase

    case = db.query(NongyneCytologyCase).filter(NongyneCytologyCase.id == case_id).first()
    assert_hospital_scoped_access(current_user, case.hospital_id if case else None)

    data = prepare_nongyne_report_pdf_data(db, case_id)
    if not data:
        raise HTTPException(status_code=404, detail="Case or Diagnosis not found")

    if not data.get("is_draft"):
        data["is_pending"] = is_pending
        data["pending_reason"] = pending_reason if is_pending else None

    from app.services import pdf_service
    pdf_blob = pdf_service.generate_pdf_blob(
        data,
        template_name=f"reports/{get_system_settings(db).nongyne_report_template or 'nongyne_cyto_report_template.html'}",
        is_preview=True,
    )
    from app.services.consult_cover import prepend_consult_covers

    pdf_blob = prepend_consult_covers(db, pdf_blob, data, case_type="nongyne", case_id=case_id)
    return StreamingResponse(io.BytesIO(pdf_blob), media_type="application/pdf")


@router.get("/{report_id}/pdf")
def get_report_pdf(
    report_id: int,
    with_barcode: bool = Query(False),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    report = get_report_by_id(db, report_id=report_id)
    if not report:
        raise HTTPException(status_code=404, detail="Report not found")
    assert_hospital_scoped_access(current_user, report_hospital_id(report))
    assert_report_released(current_user, report, CAN_READ_NONGYNE_CYTO_REPORT)

    data = get_nongyne_snapshot_pdf_data(db, report)

    if with_barcode:
        from app.models.nongyne_cyto_case import NongyneCytologyCase
        from app.crud.system_setting import get_master_settings
        from app.services.barcode_service import (
            generate_report_footer_barcode,
            has_scannable_visit,
        )

        case = db.query(NongyneCytologyCase).filter(NongyneCytologyCase.id == report.case_id).first()
        # build_nongyne_barcode_value falls back to the accession number for the
        # label sheet's benefit; on the report that is a barcode the HIS cannot
        # resolve, so the footer is left off entirely instead.
        if has_scannable_visit(case):
            setting = get_master_settings(db)
            barcode_value, barcode_type = build_nongyne_barcode_value(
                case,
                report,
                (setting.barcode_opd_prefix or "2") if setting else "2",
                (setting.barcode_ipd_prefix or "3") if setting else "3",
                (setting.barcode_nongyne_type_code or "10") if setting else "10",
            )
            # The true mm are carried through so the template can pin the <img>
            # to them — see the surgical footer's comment on why CSS must not
            # size it.
            (
                data["barcode_svg"],
                data["barcode_width_mm"],
                data["barcode_height_mm"],
            ) = generate_report_footer_barcode(barcode_value)
            data["barcode_value"] = barcode_value
            data["barcode_type"] = barcode_type

    from app.services import pdf_service
    pdf_blob = pdf_service.generate_pdf_blob(
        data,
        template_name=f"reports/{get_system_settings(db).nongyne_report_template or 'nongyne_cyto_report_template.html'}",
        # One still awaiting approval must not print like a released report.
        is_preview=report.status != "published",
    )
    from app.services.consult_cover import prepend_consult_covers

    pdf_blob = prepend_consult_covers(db, pdf_blob, data, case_type="nongyne", case_id=report.case_id)
    return StreamingResponse(
        io.BytesIO(pdf_blob),
        media_type="application/pdf",
        headers={"Content-Disposition": f"inline; filename=report_{report.accession_no}.pdf"},
    )


@router.patch("/{report_id}/print-status", dependencies=[Depends(CAN_READ_NONGYNE_CYTO_REPORT)])
def update_nongyne_print_status(report_id: int, payload: dict, db: Session = Depends(get_db)):
    report = db.query(NongyneCytoReport).filter(NongyneCytoReport.id == report_id).first()
    if not report:
        raise HTTPException(status_code=404, detail="Report not found")
    report.is_print = payload.get("is_print", True)
    db.commit()
    db.refresh(report)
    return {"message": "Print status updated successfully", "is_print": report.is_print}


@router.post("/barcode-pdf", dependencies=[Depends(CAN_READ_NONGYNE_CYTO_REPORT)])
def generate_nongyne_barcode_pdf(payload: dict, db: Session = Depends(get_db)):
    from app.models.nongyne_cyto_case import NongyneCytologyCase
    from app.crud.system_setting import get_master_settings
    from app.services.barcode_service import generate_code39_base64_img
    from app.services.pdf_service import generate_pdf_blob

    report_ids = payload.get("report_ids", [])
    if not report_ids:
        raise HTTPException(status_code=400, detail="report_ids is required")

    setting = get_master_settings(db)
    type_code = (setting.barcode_nongyne_type_code or "10") if setting else "10"
    opd_prefix = (setting.barcode_opd_prefix or "2") if setting else "2"
    ipd_prefix = (setting.barcode_ipd_prefix or "3") if setting else "3"

    labels = []
    for rid in report_ids:
        report = db.query(NongyneCytoReport).filter(NongyneCytoReport.id == rid).first()
        if not report:
            continue
        case = db.query(NongyneCytologyCase).filter(NongyneCytologyCase.id == report.case_id).first()
        barcode_value, barcode_type = build_nongyne_barcode_value(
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
            "barcode_type": barcode_type,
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
        headers={"Content-Disposition": "inline; filename=nongyne_barcode_labels.pdf"},
    )


@router.post("/{report_id}/mark-read")
def mark_nongyne_report_read(report_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    report = db.query(NongyneCytoReport).filter(NongyneCytoReport.id == report_id).first()
    if not report:
        raise HTTPException(status_code=404, detail="Report not found")
    assert_hospital_scoped_access(current_user, report_hospital_id(report))
    if not report.is_read:
        report.is_read = True
        report.read_at = local_now()
        db.commit()
    return {"success": True, "report_id": report_id}
