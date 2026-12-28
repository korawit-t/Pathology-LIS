import io
import json
from sqlalchemy.orm import Session, selectinload, joinedload
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy import func, or_, cast, and_, literal
from fastapi import HTTPException, status
from datetime import datetime
from app.utils.time import local_now
from app.core.config import BACKEND_DIR
from app.utils.storage_paths import file_uri, find_for_report, resolve_stored_file
from app.models.gyne_cyto_case import GyneCytologyCase  # ตรวจสอบชื่อ Model ในโปรเจกต์คุณ
from app.models.patient import Patient
from app.models.gyne_diagnosis import GyneDiagnosis
from app.models.gyne_cyto_report import GyneCytoReport, GyneReportStatus
from app.schemas.gyne_cyto_case import GyneCytologyCaseCreate, GyneCytologyCaseUpdate
from app.crud.gyne_cyto_stain import auto_create_default_stain
from app.crud.gyne_qc_guard import QC_BYPASS_BLOCKED, assert_not_awaiting_qc, deny
from app.enums.case_states import GYNE_REVIEW
from app.crud.organization import resolve_lab_header
from app.crud.system_setting import get_settings as get_system_settings
from app.crud.surgical_report_builder import get_consult_pdf_thumbnails_base64
from app.services.pdf_service import generate_consult_cover_pdf
from app.utils.case_patch_guard import take_status
from app.utils.number_lock import lock_number_series
from app.utils.report_release import add_first_out_at

try:
    from pypdf import PdfWriter
    PYPDF_AVAILABLE = True
except ImportError:
    PYPDF_AVAILABLE = False


def _darken_hex(hex_color: str, factor: float = 0.65) -> str:
    """Return a darkened version of a hex color (e.g. #0056b3 -> #003a8c)."""
    hex_color = hex_color.lstrip("#")
    r, g, b = int(hex_color[0:2], 16), int(hex_color[2:4], 16), int(hex_color[4:6], 16)
    r, g, b = int(r * factor), int(g * factor), int(b * factor)
    return f"#{r:02x}{g:02x}{b:02x}"


def _get_next_gyne_accession_no(db: Session) -> str:
    from app.crud.system_setting import get_master_settings
    current_year_short = local_now().strftime("%y")
    settings = get_master_settings(db)
    letter = (settings.gyne_accession_prefix or "C") if settings else "C"
    prefix = f"{letter}{current_year_short}-"

    # กันเลขซ้ำเมื่อกด Save พร้อมกัน: คนที่สองรอจนเคสแรก commit แล้วค่อยอ่านเลขล่าสุด
    lock_number_series(db, prefix)
    last_case = (
        db.query(GyneCytologyCase.accession_no)
        .filter(GyneCytologyCase.accession_no.like(f"{prefix}%"))
        .order_by(GyneCytologyCase.accession_no.desc())
        .first()
    )

    if last_case:
        last_no = last_case[0]
        try:
            # แยกส่วนตัวเลขหลังเครื่องหมาย "-" แล้วบวก 1
            new_run_number = int(last_no.split("-")[1]) + 1
        except (IndexError, ValueError):
            new_run_number = 1
    else:
        new_run_number = 1

    return f"{prefix}{new_run_number:05d}"


def create_gyne_case(db: Session, obj_in: GyneCytologyCaseCreate, registrar_id: int):
    try:
        new_accession_no = _get_next_gyne_accession_no(db)
        case_data = obj_in.model_dump(exclude={"accession_no", "registrar_id"})
        # Owned by the consult rows — a flag at registration opens round 1.
        flag_consult = case_data.pop("is_out_lab_consult", False)

        db_obj = GyneCytologyCase(
            **case_data,
            accession_no=new_accession_no,
            registrar_id=registrar_id,
            status="registered",
        )

        db.add(db_obj)
        if flag_consult:
            from app.crud import outlab_consult_request as consult_crud
            db.flush()
            consult_crud.open_consult(db, "gyne", db_obj, reason=None, user_id=registrar_id)
        db.commit()

        # 🚩 หัวใจสำคัญอยู่ตรงนี้ครับ:
        # แทนที่จะ refresh เฉยๆ ให้เรา Query ดึงข้อมูลใหม่พร้อมโหลดตารางที่เกี่ยวข้อง (Eager Loading)
        full_case = (
            db.query(GyneCytologyCase)
            .options(
                selectinload(GyneCytologyCase.hospital),
                selectinload(GyneCytologyCase.patient).selectinload(Patient.title),
                selectinload(GyneCytologyCase.department),
                selectinload(GyneCytologyCase.medical_scheme),
            )
            .filter(GyneCytologyCase.id == db_obj.id)
            .first()
        )

        # สร้างสไลด์อัตโนมัติ
        auto_create_default_stain(db, case_id=db_obj.id)

        return full_case  # ส่งก้อนที่ "อิ่มตัว" แล้วกลับไปให้ Frontend

    except Exception as e:
        db.rollback()
        raise e


def get_gyne_case(db: Session, case_id: int):
    """
    ดึงข้อมูลเคสเดียว พร้อมโหลดข้อมูลที่เกี่ยวข้องทั้งหมด (Eager Loading)
    """
    case = (
        db.query(GyneCytologyCase)
        .options(
            selectinload(GyneCytologyCase.patient).selectinload(Patient.title),
            selectinload(GyneCytologyCase.registerer),
            selectinload(GyneCytologyCase.cytotechnologist),
            selectinload(GyneCytologyCase.pathologist),
            selectinload(GyneCytologyCase.hospital),
            selectinload(GyneCytologyCase.department),
            selectinload(GyneCytologyCase.medical_scheme),
            selectinload(GyneCytologyCase.outlab_result_approver),
        )
        .filter(GyneCytologyCase.id == case_id)
        .first()
    )
    if case:
        # Not a stored column — computed display name for the outlab-result
        # approver, mirrors consult_pdf_approver_name on SurgicalCase.
        case.outlab_result_approver_name = (
            (case.outlab_result_approver.report_name or case.outlab_result_approver.full_name)
            if case.outlab_result_approver
            else None
        )
    return case


def get_gyne_cases(
    db: Session,
    skip: int = 0,
    limit: int = 20,
    search: str = None,
    status: str = None,
    assigned_user_id: int = None,
    signer_id: int = None,
    exclude_status: str = None,
    exclude_signed_by: int = None,
    signed_by: int = None,
    hospital_id: int = None,
    hospital_ids: list = None,
    is_out_lab_consult: bool = None,
    is_out_lab: bool = None,
    has_out_lab_result: bool = None,
    outlab_result_approved: bool = None,
    consult_status: str = None,
    exclude_consult_status: str = None,
    is_reported: bool = None,
    date_from: datetime = None,
    date_to: datetime = None,
    review_reason: str = None,
    is_reviewed: bool = None,
    is_express: bool = None,
    pathologist_id: int = None,
    pathologist_unassigned: bool = None,
):
    query = db.query(GyneCytologyCase).join(Patient)

    if is_express is not None:
        query = query.filter(GyneCytologyCase.is_express == is_express)

    # 🚩 กรองตามคนรับผิดชอบเคส (Pathologist OR Cytotechnologist)
    if assigned_user_id:
        query = query.filter(
            or_(
                GyneCytologyCase.pathologist_id == assigned_user_id,
                GyneCytologyCase.cytotechnologist_id == assigned_user_id
            )
        )

    # Pathologist only — unlike assigned_user_id, which also matches the
    # cytotechnologist. A user holding both roles would otherwise see the
    # cases they screened themselves in their own QC review queue.
    if pathologist_id:
        query = query.filter(GyneCytologyCase.pathologist_id == pathologist_id)

    # Cases registered without a pathologist. In pending_review these reach no
    # pathologist's worklist through signers, so the QC tab shows them as a
    # shared pile instead.
    if pathologist_unassigned:
        query = query.filter(GyneCytologyCase.pathologist_id.is_(None))

    # 🚩 New: Filter by Co-Signer
    if signer_id:
        # Join with GyneDiagnosis
        query = query.join(GyneDiagnosis, GyneCytologyCase.id == GyneDiagnosis.case_id)
        
        # Filter where signers list contains user_id == signer_id
        # We assume PostgreSQL and use JSONB containment
        query = query.filter(
            GyneDiagnosis.is_current.is_(True),
            # Cast existing JSON column to JSONB for operator support if needed
            # The list [{"user_id": X}] is used for containment check
            cast(GyneDiagnosis.signers, JSONB).contains([{"user_id": signer_id}])
        )

    if exclude_signed_by:
        signed_case_ids = (
            db.query(GyneDiagnosis.case_id)
            .filter(
                GyneDiagnosis.is_current.is_(True),
                func.jsonb_path_exists(
                    cast(GyneDiagnosis.signers, JSONB),
                    literal(f'$[*] ? (@.user_id == {int(exclude_signed_by)} && @.signed_at != null)')
                )
            )
        )
        query = query.filter(~GyneCytologyCase.id.in_(signed_case_ids))

    if signed_by:
        signed_case_ids = (
            db.query(GyneDiagnosis.case_id)
            .filter(
                GyneDiagnosis.is_current.is_(True),
                func.jsonb_path_exists(
                    cast(GyneDiagnosis.signers, JSONB),
                    literal(f'$[*] ? (@.user_id == {int(signed_by)} && @.signed_at != null)')
                )
            )
        )
        query = query.filter(GyneCytologyCase.id.in_(signed_case_ids))

    if status and status.upper() != "ALL":
        if status.lower() == "screened":
            query = query.filter(GyneCytologyCase.is_screened.is_(True))
        else:
            query = query.filter(GyneCytologyCase.status == status.lower())

    if exclude_status:
        query = query.filter(GyneCytologyCase.status != exclude_status.lower())

    # 3. ค้นหาแบบ Global Search (Accession No, HN, Name)
    if search:
        s = f"%{search}%"
        query = query.filter(
            or_(
                GyneCytologyCase.accession_no.ilike(s),
                GyneCytologyCase.hn.ilike(s),
                Patient.name.ilike(s),
            )
        )

    if hospital_id is not None:
        query = query.filter(GyneCytologyCase.hospital_id == hospital_id)
    elif hospital_ids is not None:
        query = query.filter(GyneCytologyCase.hospital_id.in_(hospital_ids))

    if is_out_lab_consult is not None:
        query = query.filter(GyneCytologyCase.is_out_lab_consult == is_out_lab_consult)

    if is_out_lab is not None:
        query = query.filter(GyneCytologyCase.is_out_lab == is_out_lab)

    if has_out_lab_result is not None:
        if has_out_lab_result:
            query = query.filter(GyneCytologyCase.out_lab_result_pdf_path.isnot(None))
        else:
            query = query.filter(GyneCytologyCase.out_lab_result_pdf_path.is_(None))

    if outlab_result_approved is not None:
        if outlab_result_approved:
            query = query.filter(GyneCytologyCase.outlab_result_approved_at.isnot(None))
        else:
            query = query.filter(GyneCytologyCase.outlab_result_approved_at.is_(None))

    if consult_status:
        query = query.filter(GyneCytologyCase.consult_status == consult_status)

    if exclude_consult_status:
        query = query.filter(
            or_(
                GyneCytologyCase.consult_status.is_(None),
                GyneCytologyCase.consult_status != exclude_consult_status,
            )
        )

    if is_reported is not None:
        query = query.filter(GyneCytologyCase.is_reported == is_reported)

    if date_from is not None:
        query = query.filter(GyneCytologyCase.registered_at >= date_from)
    if date_to is not None:
        query = query.filter(GyneCytologyCase.registered_at <= date_to)

    if review_reason:
        if review_reason == "any":
            query = query.filter(GyneCytologyCase.review_reason.isnot(None))
        else:
            query = query.filter(GyneCytologyCase.review_reason == review_reason)

    if is_reviewed is not None:
        if is_reviewed:
            query = query.filter(GyneCytologyCase.review_result.isnot(None))
        else:
            query = query.filter(GyneCytologyCase.review_result.is_(None))

    total = query.count()

    # 🚩 ใช้ selectinload เพื่อดึงข้อมูลที่เกี่ยวข้องมาให้ครบใน Query เดียว
    items = (
        query.options(
            selectinload(GyneCytologyCase.patient).selectinload(Patient.title),
            selectinload(GyneCytologyCase.pathologist),
            selectinload(GyneCytologyCase.cytotechnologist),
            selectinload(GyneCytologyCase.hospital),
            selectinload(GyneCytologyCase.department),
            selectinload(GyneCytologyCase.medical_scheme),
        )
        .order_by(GyneCytologyCase.id.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )

    # Attach latest published report id and is_read to each case
    if items:
        case_ids = [c.id for c in items]
        subq = (
            db.query(
                GyneCytoReport.case_id,
                func.max(GyneCytoReport.id).label("max_id"),
            )
            .filter(
                GyneCytoReport.case_id.in_(case_ids),
                GyneCytoReport.status == GyneReportStatus.PUBLISHED,
            )
            .group_by(GyneCytoReport.case_id)
            .subquery()
        )
        latest = (
            db.query(GyneCytoReport.case_id, GyneCytoReport.id, GyneCytoReport.is_read, GyneCytoReport.read_at)
            .join(subq, and_(GyneCytoReport.case_id == subq.c.case_id, GyneCytoReport.id == subq.c.max_id))
            .all()
        )
        report_map = {row.case_id: {"id": row.id, "is_read": row.is_read, "read_at": row.read_at} for row in latest}
        for c in items:
            info = report_map.get(c.id)
            c.latest_report_id = info["id"] if info else None
            c.report_is_read = info["is_read"] if info else None
            c.report_read_at = info["read_at"] if info else None

    # Attach has_correlation flag
    if items:
        from app.models.nongyne_cyto_histo_correlation import NongyneCytoHistoCorrelation
        corr_ids = set(
            row[0] for row in db.query(NongyneCytoHistoCorrelation.gyne_case_id)
            .filter(NongyneCytoHistoCorrelation.gyne_case_id.in_(case_ids))
            .distinct().all()
        )
        for c in items:
            c.has_correlation = c.id in corr_ids

    return {"items": items, "total": total}


def update_gyne_case(
    db: Session,
    db_obj: GyneCytologyCase,
    obj_in: GyneCytologyCaseUpdate,
    actor_id: int | None = None,
):
    update_data = obj_in.model_dump(exclude_unset=True)

    # pending_review and published are owned by the publish / QC-review flow
    # (gyne_cyto_report). A raw status write could otherwise move a case out of
    # QC review, or mark one published without ever going through the QC
    # routing. Re-sending the current value (the edit modal does) is fine.
    new_status = update_data.get("status")
    if new_status is not None and new_status != db_obj.status:
        assert_not_awaiting_qc(db, db_obj, attempted=f"patch_status:{new_status}", user_id=actor_id)
        if new_status in GYNE_REVIEW or new_status == "published":
            deny(
                db,
                status_code=409,
                detail=(
                    f"Status '{new_status}' can only be set by publishing the report "
                    "or completing its QC review."
                ),
                action=QC_BYPASS_BLOCKED,
                case_id=db_obj.id,
                user_id=actor_id,
                attempted=f"patch_status:{new_status}",
            )
    # Every other status is refused too, only without the QC audit entry.
    take_status(db_obj, update_data)

    readonly_fields = ["id", "accession_no", "registrar_id", "registered_at"]

    from app.crud import outlab_consult_request as consult_crud
    consult_crud.apply_case_patch(db, "gyne", db_obj, update_data, actor_id)

    for field in update_data:
        if field not in readonly_fields and hasattr(db_obj, field):
            setattr(db_obj, field, update_data[field])

    try:
        db.add(db_obj)
        db.commit()

        # 🚩 แก้จาก db.refresh เป็นการ Query ใหม่พร้อมโหลด Relationship
        full_db_obj = (
            db.query(GyneCytologyCase)
            .options(
                selectinload(GyneCytologyCase.patient).selectinload(Patient.title),
                selectinload(GyneCytologyCase.hospital),
                selectinload(GyneCytologyCase.pathologist),
                selectinload(GyneCytologyCase.cytotechnologist),
            )
            .filter(GyneCytologyCase.id == db_obj.id)
            .first()
        )

        return full_db_obj
    except Exception as e:
        db.rollback()
        raise e


def set_outlab_test_result_file(db: Session, case: GyneCytologyCase, file_path: str) -> GyneCytologyCase:
    """Point the case at a freshly uploaded outlab result PDF. The upload
    route is the only writer: out_lab_result_pdf_path is kept out of
    GyneCytologyCaseUpdate because the download and re-upload paths read and
    delete whatever file it names."""
    case.out_lab_result_pdf_path = file_path
    case.out_lab_result_uploaded_at = local_now()
    db.commit()
    return get_gyne_case(db, case.id)


def approve_outlab_test_result(db: Session, case: GyneCytologyCase, approved_by_id: int) -> None:
    case.outlab_result_approved_by_id = approved_by_id
    case.outlab_result_approved_at = local_now()
    db.commit()


def clear_outlab_result_approval(db: Session, case: GyneCytologyCase) -> None:
    """Reset sign-off on re-upload — a replaced PDF needs fresh review."""
    case.outlab_result_approved_by_id = None
    case.outlab_result_approved_at = None
    db.commit()


def get_outlab_test_result_with_cover(db: Session, case_id: int) -> bytes | None:
    """The uploaded outlab test result PDF with a lab-header + patient/
    accession cover sheet prepended — reuses the exact same template/
    rasterize/merge pipeline as the Surgical external-consult cover sheet and
    Molecular's out-lab-pdf cover sheet (consult_cover_template.html via
    generate_consult_cover_pdf/get_consult_pdf_thumbnails_base64). Also shows
    who signed off on it and when, once approved. Regenerated fresh on every
    call — no cache, mirrors those endpoints."""
    case = (
        db.query(GyneCytologyCase)
        .options(
            selectinload(GyneCytologyCase.patient).selectinload(Patient.title),
            selectinload(GyneCytologyCase.hospital),
            selectinload(GyneCytologyCase.department),
            selectinload(GyneCytologyCase.outlab_result_approver),
        )
        .filter(GyneCytologyCase.id == case_id)
        .first()
    )
    result_pdf = resolve_stored_file(case.out_lab_result_pdf_path) if case else None
    if not result_pdf:
        return None

    with open(result_pdf, "rb") as f:
        main_bytes = f.read()

    if not PYPDF_AVAILABLE:
        return main_bytes

    thumbnails = get_consult_pdf_thumbnails_base64(str(result_pdf))
    if not thumbnails:
        return main_bytes

    patient = case.patient
    title = getattr(patient, "title", None) if patient else None

    settings = get_system_settings(db)
    lab_name_en, lab_address, logo_path = resolve_lab_header(case.hospital, settings)
    logo_url = None
    if logo_path:
        full = find_for_report(logo_path, "logo")
        logo_url = file_uri(full) if full else None

    primary_color = settings.report_primary_color if settings else None
    font_path = BACKEND_DIR / "assets" / "fonts"

    approver_name = (
        (case.outlab_result_approver.report_name or case.outlab_result_approver.full_name)
        if case.outlab_result_approver else None
    )

    report_data = {
        "font_path": font_path.as_uri(),
        "primary_color": primary_color,
        "primary_color_dark": _darken_hex(primary_color) if primary_color else None,
        "report_logo_url_snapshot": logo_url,
        "lab_name_en_snapshot": lab_name_en,
        "lab_address_snapshot": lab_address,
        "patient_title": title.title if title else "",
        "patient_name": patient.name if patient else "",
        "patient_ln": patient.ln if patient else "",
        "patient_hn": case.hn,
        "patient_gender": patient.gender if patient else "",
        "patient_age_display": patient.age_display if patient else "-",
        "accession_no": case.accession_no,
        "clinician_name": case.clinician_name,
        "hospital_name": case.hospital.name if case.hospital else None,
        "department_name": case.department.name if case.department else None,
        "collect_at": case.collect_at,
        "registered_at": case.registered_at,
        "reported_at": case.report_at,
        "is_cancelled": bool(case.is_cancelled),
        "consult_pdf_thumbnail_snapshot": json.dumps(thumbnails),
        "consult_pdf_approved_by_snapshot": approver_name,
        "consult_pdf_approved_at_snapshot": case.outlab_result_approved_at,
    }

    cover_bytes = generate_consult_cover_pdf(report_data)

    writer = PdfWriter()
    writer.append(io.BytesIO(cover_bytes))
    writer.append(io.BytesIO(main_bytes))
    merged_io = io.BytesIO()
    writer.write(merged_io)
    return merged_io.getvalue()


def delete_gyne_case(db: Session, case_id: int):
    db_obj = db.query(GyneCytologyCase).filter(GyneCytologyCase.id == case_id).first()

    if not db_obj:
        return None

    # ป้องกันการลบหากเคสถูก Screen หรือ Report ไปแล้ว
    if db_obj.status != "registered":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot delete case in status: {db_obj.status}",
        )

    try:
        db.delete(db_obj)
        db.commit()
        return db_obj
    except Exception as e:
        db.rollback()
        raise e


def cancel_gyne_case(db: Session, case_id: int, user_id: int, reason: str):
    db_obj = db.query(GyneCytologyCase).filter(GyneCytologyCase.id == case_id).first()

    if not db_obj:
        return None

    # A wrongly registered case under QC review gets a Disagree first (back to
    # screened), then cancelled — so the review always ends in a verdict.
    assert_not_awaiting_qc(db, db_obj, attempted="cancel", user_id=user_id)

    db_obj.is_cancelled = True
    db_obj.status = "cancelled"
    db_obj.cancelled_at = func.now()
    db_obj.cancelled_by_id = user_id
    db_obj.cancel_reason = reason

    try:
        db.add(db_obj)
        db.commit()
        db.refresh(db_obj)
        return db_obj
    except Exception as e:
        db.rollback()
        raise e


def get_gyne_statistics(
    db: Session, start_date, end_date, pathologist_id: int = None, cytotechnologist_id: int = None
):
    from collections import defaultdict

    query = db.query(GyneCytologyCase).filter(
        func.date(GyneCytologyCase.registered_at) >= start_date,
        func.date(GyneCytologyCase.registered_at) <= end_date,
    )
    if pathologist_id:
        query = query.filter(GyneCytologyCase.pathologist_id == pathologist_id)
    if cytotechnologist_id:
        query = query.filter(GyneCytologyCase.cytotechnologist_id == cytotechnologist_id)

    all_cases = add_first_out_at(query, GyneCytologyCase).all()
    total_cases = len(all_cases)

    daily_map = defaultdict(lambda: {"total_cases": 0, "total_tt_seconds": 0, "valid_tt_count": 0})
    tt_dist_map = defaultdict(int)
    total_tt_seconds = 0
    valid_tt_count = 0

    for case, first_out_at in all_cases:
        if not case.registered_at:
            continue
        reg_date = case.registered_at.strftime("%Y-%m-%d")
        daily_map[reg_date]["total_cases"] += 1

        if first_out_at:
            delta = first_out_at - case.registered_at
            secs = max(delta.total_seconds(), 0)
            daily_map[reg_date]["total_tt_seconds"] += secs
            daily_map[reg_date]["valid_tt_count"] += 1
            total_tt_seconds += secs
            valid_tt_count += 1
            tt_dist_map[max(delta.days, 0)] += 1

    avg_tt_secs = total_tt_seconds / valid_tt_count if valid_tt_count else 0

    daily_stats = [
        {
            "date": d,
            "total_cases": v["total_cases"],
            "average_tt_hours": round(v["total_tt_seconds"] / v["valid_tt_count"] / 3600, 2)
            if v["valid_tt_count"] else 0,
        }
        for d, v in sorted(daily_map.items())
    ]

    tt_distribution = [
        {"tt_days": str(d), "case_count": c}
        for d, c in sorted(tt_dist_map.items())
    ]

    return {
        "total_cases": total_cases,
        "average_tt_days": round(avg_tt_secs / 86400, 2),
        "average_tt_hours": round(avg_tt_secs / 3600, 2),
        "daily_stats": daily_stats,
        "tt_distribution": tt_distribution,
    }


def get_gyne_qc_case_list(db: Session, start_date, end_date, review_reason: str = None, pathologist_id: int = None, cytotechnologist_id: int = None):
    query = (
        db.query(GyneCytologyCase)
        .options(
            joinedload(GyneCytologyCase.patient),
            joinedload(GyneCytologyCase.reviewed_by),
        )
        .filter(
            GyneCytologyCase.review_reason.isnot(None),
            GyneCytologyCase.reviewed_at.isnot(None),
            func.date(GyneCytologyCase.reviewed_at) >= start_date,
            func.date(GyneCytologyCase.reviewed_at) <= end_date,
        )
    )
    if review_reason:
        query = query.filter(GyneCytologyCase.review_reason == review_reason)
    if pathologist_id:
        query = query.filter(GyneCytologyCase.pathologist_id == pathologist_id)
    if cytotechnologist_id:
        query = query.filter(GyneCytologyCase.cytotechnologist_id == cytotechnologist_id)
    cases = query.order_by(GyneCytologyCase.reviewed_at.desc()).all()

    return [
        {
            "id": c.id,
            "accession_no": c.accession_no,
            "hn": c.hn,
            "patient_name": c.patient.name if c.patient else None,
            "review_reason": c.review_reason,
            "review_result": c.review_result,
            "discrepancy_level": c.discrepancy_level,
            "review_note": c.review_note,
            "reviewed_at": c.reviewed_at.isoformat() if c.reviewed_at else None,
            "reviewed_by": c.reviewed_by.full_name if c.reviewed_by else None,
        }
        for c in cases
    ]


def get_gyne_qc_statistics(db: Session, start_date, end_date, pathologist_id: int = None, cytotechnologist_id: int = None):
    query = db.query(GyneCytologyCase).filter(
        GyneCytologyCase.review_reason.isnot(None),
        GyneCytologyCase.reviewed_at.isnot(None),
        func.date(GyneCytologyCase.reviewed_at) >= start_date,
        func.date(GyneCytologyCase.reviewed_at) <= end_date,
    )
    if pathologist_id:
        query = query.filter(GyneCytologyCase.pathologist_id == pathologist_id)
    if cytotechnologist_id:
        query = query.filter(GyneCytologyCase.cytotechnologist_id == cytotechnologist_id)
    cases = query.all()

    def _bucket(subset):
        total = len(subset)
        agree = sum(1 for c in subset if c.review_result == "agree")
        disagree = sum(1 for c in subset if c.review_result == "disagree")
        minor = sum(1 for c in subset if c.discrepancy_level == "minor")
        major = sum(1 for c in subset if c.discrepancy_level == "major")
        return {
            "total": total,
            "agree": agree,
            "disagree": disagree,
            "agree_rate": round(agree / total * 100, 1) if total else 0,
            "disagree_rate": round(disagree / total * 100, 1) if total else 0,
            "minor_discrepancy": minor,
            "major_discrepancy": major,
        }

    nilm = [c for c in cases if c.review_reason == "random_10pct"]
    abnormal = [c for c in cases if c.review_reason == "abnormal"]

    return {
        "nilm": _bucket(nilm),
        "abnormal": _bucket(abnormal),
        "total_reviewed": len(cases),
    }


_LSIL_CODES = {"306", "307", "308"}
_HSIL_OR_ABOVE_CODES = {
    "305",
    "309", "310", "311", "312", "313",
    "314",
    "315", "316", "317", "318", "319",
    "320", "321", "322", "323", "324",
    "325", "326", "327", "328",
}


def get_gyne_summary_table(
    db: Session, start_date, end_date,
    pathologist_id: int = None, cytotechnologist_id: int = None,
):
    """Monthly summary: conventional, liquid, unsatisfactory, LSIL, HSIL+ major/minor discordant, total."""
    from app.models.gyne_diagnosis import GyneDiagnosis, GyneDiagnosisCategory
    from sqlalchemy import and_
    from collections import defaultdict

    q = (
        db.query(GyneCytologyCase, GyneDiagnosis, GyneDiagnosisCategory)
        .outerjoin(
            GyneDiagnosis,
            and_(GyneDiagnosis.case_id == GyneCytologyCase.id, GyneDiagnosis.is_current.is_(True)),
        )
        .outerjoin(GyneDiagnosisCategory, GyneDiagnosisCategory.id == GyneDiagnosis.category_2_id)
        .filter(
            func.date(GyneCytologyCase.registered_at) >= start_date,
            func.date(GyneCytologyCase.registered_at) <= end_date,
        )
    )
    if pathologist_id:
        q = q.filter(GyneCytologyCase.pathologist_id == pathologist_id)
    if cytotechnologist_id:
        q = q.filter(GyneCytologyCase.cytotechnologist_id == cytotechnologist_id)

    def _zero():
        return {
            "conventional": 0, "liquid_based": 0,
            "unsatisfactory": 0, "lsil": 0,
            "hsil_major_discordant": 0, "hsil_minor_discordant": 0,
            "total": 0,
        }

    months: dict[str, dict] = defaultdict(_zero)

    for case, _diag, cat in q.all():
        if not case.registered_at:
            continue
        month_key = case.registered_at.strftime("%Y-%m")
        row = months[month_key]

        specimen = (case.specimen_type or "").lower()
        code = cat.code if cat else None

        is_conv = "conventional" in specimen
        is_liq = "liquid" in specimen or "lbc" in specimen
        is_unsat = case.is_satisfied_specimen is False
        is_lsil = code in _LSIL_CODES
        is_hsil_plus = code in _HSIL_OR_ABOVE_CODES

        if is_conv:
            row["conventional"] += 1
            row["total"] += 1
        elif is_liq:
            row["liquid_based"] += 1
            row["total"] += 1
        else:
            # still count in total for cases without clear specimen type
            row["total"] += 1

        if is_unsat:
            row["unsatisfactory"] += 1
        if is_lsil:
            row["lsil"] += 1
        if is_hsil_plus:
            if case.discrepancy_level == "major":
                row["hsil_major_discordant"] += 1
            elif case.discrepancy_level == "minor":
                row["hsil_minor_discordant"] += 1

    return [
        {"period": k, **v}
        for k, v in sorted(months.items())
    ]


_SUMMARY_TABLE_METRICS = {
    "conventional", "liquid_based", "unsatisfactory", "lsil",
    "hsil_major_discordant", "hsil_minor_discordant", "total",
}


def get_gyne_summary_table_cases(
    db: Session, start_date, end_date, metric: str,
    pathologist_id: int = None, cytotechnologist_id: int = None,
) -> list[dict]:
    """List the cases behind one cell of get_gyne_summary_table (drill-down)."""
    from app.models.gyne_diagnosis import GyneDiagnosis, GyneDiagnosisCategory
    from app.models.patient import Patient
    from sqlalchemy import and_
    from sqlalchemy.orm import joinedload

    if metric not in _SUMMARY_TABLE_METRICS:
        return []

    q = (
        db.query(GyneCytologyCase, GyneDiagnosisCategory)
        .outerjoin(
            GyneDiagnosis,
            and_(GyneDiagnosis.case_id == GyneCytologyCase.id, GyneDiagnosis.is_current.is_(True)),
        )
        .outerjoin(GyneDiagnosisCategory, GyneDiagnosisCategory.id == GyneDiagnosis.category_2_id)
        .options(joinedload(GyneCytologyCase.patient).joinedload(Patient.title))
        .filter(
            func.date(GyneCytologyCase.registered_at) >= start_date,
            func.date(GyneCytologyCase.registered_at) <= end_date,
        )
    )
    if pathologist_id:
        q = q.filter(GyneCytologyCase.pathologist_id == pathologist_id)
    if cytotechnologist_id:
        q = q.filter(GyneCytologyCase.cytotechnologist_id == cytotechnologist_id)

    results = []
    for case, cat in q.all():
        specimen = (case.specimen_type or "").lower()
        code = cat.code if cat else None

        is_conv = "conventional" in specimen
        is_liq = "liquid" in specimen or "lbc" in specimen
        is_unsat = case.is_satisfied_specimen is False
        is_lsil = code in _LSIL_CODES
        is_hsil_plus = code in _HSIL_OR_ABOVE_CODES

        matched = {
            "conventional": is_conv,
            "liquid_based": is_liq,
            "unsatisfactory": is_unsat,
            "lsil": is_lsil,
            "hsil_major_discordant": is_hsil_plus and case.discrepancy_level == "major",
            "hsil_minor_discordant": is_hsil_plus and case.discrepancy_level == "minor",
            "total": True,
        }[metric]
        if not matched:
            continue

        patient = case.patient
        results.append({
            "id": case.id,
            "accession_no": case.accession_no,
            "hn": case.hn,
            "patient_title": patient.title.title if patient and patient.title else None,
            "patient_name": patient.name if patient else None,
            "patient_ln": patient.ln if patient else None,
            "specimen_type": case.specimen_type,
            "registered_at": case.registered_at,
            "is_satisfied_specimen": case.is_satisfied_specimen,
            "category_code": code,
            "category_text": cat.text if cat else None,
            "discrepancy_level": case.discrepancy_level,
            "review_result": case.review_result,
        })

    results.sort(key=lambda r: r["registered_at"] or "", reverse=True)
    return results


def get_gyne_slide_quality_stats(db: Session, start_date, end_date):
    def _count_quality(field):
        rows = (
            db.query(field, func.count(GyneCytologyCase.id))
            .filter(
                func.date(GyneCytologyCase.registered_at) >= start_date,
                func.date(GyneCytologyCase.registered_at) <= end_date,
            )
            .group_by(field)
            .all()
        )
        result = {"good": 0, "fair": 0, "poor": 0, "unspecified": 0}
        for val, cnt in rows:
            key = val if val in result else "unspecified"
            result[key] += cnt
        return result

    slide = _count_quality(GyneCytologyCase.slide_quality)
    stain = _count_quality(GyneCytologyCase.stain_quality)
    total = sum(slide.values())

    comment_rows = (
        db.query(GyneCytologyCase)
        .filter(
            func.date(GyneCytologyCase.registered_at) >= start_date,
            func.date(GyneCytologyCase.registered_at) <= end_date,
            GyneCytologyCase.quality_comment.isnot(None),
            func.trim(GyneCytologyCase.quality_comment) != "",
        )
        .order_by(GyneCytologyCase.registered_at.desc())
        .all()
    )

    return {
        "total": total,
        "slide_quality": slide,
        "stain_quality": stain,
        "comments": [
            {
                "case_id": c.id,
                "accession_no": c.accession_no,
                "registered_at": c.registered_at.isoformat() if c.registered_at else None,
                "slide_quality": c.slide_quality,
                "stain_quality": c.stain_quality,
                "comment": c.quality_comment,
            }
            for c in comment_rows
        ],
    }
