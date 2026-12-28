from sqlalchemy.orm import Session, selectinload
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy import Date, case as sql_case, func, or_, cast, and_, literal, select
from fastapi import HTTPException, status
from datetime import datetime
from app.utils.time import local_now
from app.enums.case_states import is_content_locked
from app.models.nongyne_cyto_case import NongyneCytologyCase
from app.models.nongyne_diagnosis import NongyneDiagnosis
from app.models.nongyne_cyto_stain import NongyneCytologyStain
from app.models.patient import Patient
from app.models.nongyne_cyto_report import NongyneCytoReport
from app.models.specimen_template import SpecimenTemplate
from app.schemas.nongyne_cyto_case import NongyneCytologyCaseCreate, NongyneCytologyCaseUpdate
from app.crud import cyto_path_correlation as cyto_path_qc
from app.crud.nongyne_diagnosis import verify_signers_on_save
from app.utils.case_patch_guard import take_status
from app.utils.diagnosis_lock import closed_case_error
from app.utils.number_lock import lock_number_series
from app.utils.report_release import add_first_out_at


def _get_next_nongyne_accession_no(db: Session) -> str:
    from app.crud.system_setting import get_master_settings
    current_year_short = local_now().strftime("%y")
    settings = get_master_settings(db)
    letter = (settings.nongyne_accession_prefix or "N") if settings else "N"
    prefix = f"{letter}{current_year_short}-"

    # กันเลขซ้ำเมื่อกด Save พร้อมกัน: คนที่สองรอจนเคสแรก commit แล้วค่อยอ่านเลขล่าสุด
    lock_number_series(db, prefix)
    last_case = (
        db.query(NongyneCytologyCase.accession_no)
        .filter(NongyneCytologyCase.accession_no.like(f"{prefix}%"))
        .order_by(NongyneCytologyCase.accession_no.desc())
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


def create_nongyne_case(db: Session, obj_in: NongyneCytologyCaseCreate, registrar_id: int):
    try:
        new_accession_no = _get_next_nongyne_accession_no(db)
        case_data = obj_in.model_dump(exclude={"accession_no", "registrar_id", "num_slides"})
        # Owned by the consult rows — a flag at registration opens round 1.
        flag_consult = case_data.pop("is_out_lab_consult", False)

        db_obj = NongyneCytologyCase(
            **case_data,
            accession_no=new_accession_no,
            registrar_id=registrar_id,
            status="registered",
        )

        db.add(db_obj)
        if flag_consult:
            from app.crud import outlab_consult_request as consult_crud
            db.flush()
            consult_crud.open_consult(db, "nongyne", db_obj, reason=None, user_id=registrar_id)
        db.commit()

        # Query ดึงข้อมูลใหม่พร้อมโหลดตารางที่เกี่ยวข้อง (Eager Loading)
        full_case = (
            db.query(NongyneCytologyCase)
            .options(
                selectinload(NongyneCytologyCase.hospital),
                selectinload(NongyneCytologyCase.department),
                selectinload(NongyneCytologyCase.medical_scheme),
                selectinload(NongyneCytologyCase.patient).selectinload( Patient.title ),
            )
            .filter(NongyneCytologyCase.id == db_obj.id)
            .first()
        )

        # Auto-create slide logic — if the caller didn't specify a count,
        # fall back to the specimen type's configured default (master data),
        # or 1 if that specimen type has no template/config either.
        num_slides = obj_in.num_slides
        if num_slides is None:
            from app.models.specimen_template import SpecimenTemplate
            template = (
                db.query(SpecimenTemplate)
                .filter(
                    SpecimenTemplate.name == obj_in.specimen_type,
                    SpecimenTemplate.category == "nongyne_cyto",
                )
                .first()
            )
            num_slides = template.default_slide_count if template else 1

        from app.crud.nongyne_cyto_stain import auto_create_default_stain
        auto_create_default_stain(db, case_id=db_obj.id, count=num_slides)

        return full_case

    except Exception as e:
        db.rollback()
        raise e


def get_nongyne_case(db: Session, case_id: int):
    return (
        db.query(NongyneCytologyCase)
        .options(
            selectinload(NongyneCytologyCase.patient).selectinload(Patient.title),
            selectinload(NongyneCytologyCase.registerer),
            selectinload(NongyneCytologyCase.cytotechnologist),
            selectinload(NongyneCytologyCase.pathologist),
            selectinload(NongyneCytologyCase.hospital),
            selectinload(NongyneCytologyCase.department),
            selectinload(NongyneCytologyCase.medical_scheme),
            selectinload(NongyneCytologyCase.stains),
        )
        .filter(NongyneCytologyCase.id == case_id)
        .first()
    )


def get_nongyne_cases(
    db: Session,
    skip: int = 0,
    limit: int = 20,
    search: str = None,
    status: str = None,
    assigned_user_id: int = None,
    signer_id: int = None,
    exclude_signed_by: int = None,
    hospital_id: int = None,
    hospital_ids: list = None,
    medical_scheme_id: int = None,
    is_out_lab_consult: bool = None,
    consult_status: str = None,
    is_cell_block: bool = None,
    cell_block_status: str = None,
    is_reported: bool = None,
    is_screened: bool = None,
    is_pending: bool = None,
    patient_id: int = None,
    date_from: datetime = None,
    date_to: datetime = None,
    stain_status: str = None,
    is_express: bool = None,
    prioritize_unreported: bool = None,
):
    query = db.query(NongyneCytologyCase).join(Patient)

    if is_express is not None:
        query = query.filter(NongyneCytologyCase.is_express == is_express)

    if assigned_user_id:
        query = query.filter(
            or_(
                NongyneCytologyCase.pathologist_id == assigned_user_id,
                NongyneCytologyCase.cytotechnologist_id == assigned_user_id
            )
        )

    if signer_id:
        query = query.join(NongyneDiagnosis, NongyneCytologyCase.id == NongyneDiagnosis.case_id)
        query = query.filter(
            NongyneDiagnosis.is_current.is_(True),
            cast(NongyneDiagnosis.signers, JSONB).contains([{"user_id": signer_id}]),
        )

    if exclude_signed_by:
        signed_case_ids = (
            db.query(NongyneDiagnosis.case_id)
            .filter(
                NongyneDiagnosis.is_current.is_(True),
                func.jsonb_path_exists(
                    cast(NongyneDiagnosis.signers, JSONB),
                    literal(f'$[*] ? (@.user_id == {int(exclude_signed_by)} && @.signed_at != null)')
                )
            )
        )
        query = query.filter(~NongyneCytologyCase.id.in_(signed_case_ids))

    if status and status.upper() != "ALL":
        if status.lower() == "screened":
            query = query.filter(NongyneCytologyCase.is_screened.is_(True))
        else:
            query = query.filter(NongyneCytologyCase.status == status.lower())

    if search:
        s = f"%{search}%"
        query = query.filter(
            or_(
                NongyneCytologyCase.accession_no.ilike(s),
                NongyneCytologyCase.hn.ilike(s),
                Patient.name.ilike(s),
            )
        )

    if hospital_id is not None:
        query = query.filter(NongyneCytologyCase.hospital_id == hospital_id)
    elif hospital_ids is not None:
        query = query.filter(NongyneCytologyCase.hospital_id.in_(hospital_ids))

    if medical_scheme_id is not None:
        query = query.filter(NongyneCytologyCase.medical_scheme_id == medical_scheme_id)

    if is_out_lab_consult is not None:
        query = query.filter(NongyneCytologyCase.is_out_lab_consult == is_out_lab_consult)

    if consult_status:
        query = query.filter(NongyneCytologyCase.consult_status == consult_status)

    if is_cell_block is not None:
        query = query.filter(NongyneCytologyCase.is_cell_block == is_cell_block)

    if cell_block_status:
        query = query.filter(NongyneCytologyCase.cell_block_status == cell_block_status)

    if is_reported is not None:
        query = query.filter(NongyneCytologyCase.is_reported == is_reported)

    if is_screened is not None:
        query = query.filter(NongyneCytologyCase.is_screened == is_screened)

    if is_pending is not None:
        query = query.filter(NongyneCytologyCase.is_pending == is_pending)

    if patient_id is not None:
        query = query.filter(NongyneCytologyCase.patient_id == patient_id)

    if date_from is not None:
        query = query.filter(NongyneCytologyCase.registered_at >= date_from)
    if date_to is not None:
        query = query.filter(NongyneCytologyCase.registered_at <= date_to)

    if stain_status:
        # Not a join: a case with three such slides would count three times,
        # and pages counted that way skip cases.
        query = query.filter(
            NongyneCytologyCase.id.in_(
                db.query(NongyneCytologyStain.case_id).filter(NongyneCytologyStain.status == stain_status)
            )
        )

    total = query.count()

    # Float the cases still to be reported to the top, ahead of the finished
    # ones, the way surgical's "All" tab does with prioritize_status. It has to
    # happen here rather than in the client's Table sorter: the sorter only
    # reaches the rows already fetched, so an unreported case sitting past the
    # page limit never surfaces.
    order_by_clauses = []
    if prioritize_unreported:
        order_by_clauses.append(
            sql_case((NongyneCytologyCase.is_reported.is_(False), 0), else_=1)
        )
    order_by_clauses.append(NongyneCytologyCase.id.desc())

    items = (
        query.options(
            selectinload(NongyneCytologyCase.patient).selectinload(Patient.title),
            selectinload(NongyneCytologyCase.pathologist),
            selectinload(NongyneCytologyCase.cytotechnologist),
            selectinload(NongyneCytologyCase.hospital),
            selectinload(NongyneCytologyCase.department),
            selectinload(NongyneCytologyCase.medical_scheme),
        )
        .order_by(*order_by_clauses)
        .offset(skip)
        .limit(limit)
        .all()
    )

    # Attach latest published report id and is_read to each case
    if items:
        case_ids = [c.id for c in items]
        subq = (
            db.query(
                NongyneCytoReport.case_id,
                func.max(NongyneCytoReport.id).label("max_id"),
            )
            .filter(
                NongyneCytoReport.case_id.in_(case_ids),
                NongyneCytoReport.status == "published",
            )
            .group_by(NongyneCytoReport.case_id)
            .subquery()
        )
        latest = (
            db.query(NongyneCytoReport.case_id, NongyneCytoReport.id, NongyneCytoReport.is_read, NongyneCytoReport.read_at)
            .join(subq, and_(NongyneCytoReport.case_id == subq.c.case_id, NongyneCytoReport.id == subq.c.max_id))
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
        corr_case_ids = set(
            row[0] for row in db.query(NongyneCytoHistoCorrelation.nongyne_case_id)
            .filter(NongyneCytoHistoCorrelation.nongyne_case_id.in_(case_ids))
            .distinct()
            .all()
        )
        for c in items:
            c.has_correlation = c.id in corr_case_ids

    return {"items": items, "total": total}


def update_nongyne_case(
    db: Session,
    db_obj: NongyneCytologyCase,
    obj_in: NongyneCytologyCaseUpdate,
    user_id: int | None = None,
):
    update_data = obj_in.model_dump(exclude_unset=True)
    take_status(db_obj, update_data)

    readonly_fields = ["id", "accession_no", "registrar_id", "registered_at"]

    from app.crud import outlab_consult_request as consult_crud
    consult_crud.apply_case_patch(db, "nongyne", db_obj, update_data, user_id)

    for field in update_data:
        if field not in readonly_fields and hasattr(db_obj, field):
            setattr(db_obj, field, update_data[field])

    try:
        db.add(db_obj)
        db.commit()

        full_db_obj = (
            db.query(NongyneCytologyCase)
            .options(
                selectinload(NongyneCytologyCase.patient).selectinload(Patient.title),
                selectinload(NongyneCytologyCase.hospital),
                selectinload(NongyneCytologyCase.pathologist),
                selectinload(NongyneCytologyCase.cytotechnologist),
            )
            .filter(NongyneCytologyCase.id == db_obj.id)
            .first()
        )

        return full_db_obj
    except Exception as e:
        db.rollback()
        raise e


def send_nongyne_to_pathologist(
    db: Session,
    case_id: int,
    pathologist_id: int,
    current_user_id: int,
    status_override: str | None = None,
    signers: list | None = None,
):
    """Cytotechnologist hands a screened case to a pathologist.

    Until this existed the hand-off was two independent client calls (PATCH the
    case, PUT the diagnosis) with no server-side transition to hang anything
    off. Doing it here means `screened_at` finally gets written — it never was,
    which is why crud/cyto_workload.py's coalesce(screened_at, report_at, ...)
    has been dating cytotech workload to the report day — and it gives the QC
    ledger the one moment when the screening diagnosis is still the
    cytotechnologist's own words.
    """
    # Locked so a sign-out landing at the same moment can't be overwritten below.
    db_obj = (
        db.query(NongyneCytologyCase)
        .filter(NongyneCytologyCase.id == case_id)
        .populate_existing()
        .with_for_update(of=NongyneCytologyCase)
        .first()
    )
    if not db_obj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Case not found")
    # The hand-off changes the status and the signatories. On a case that is
    # published, cancelled or with the approver, that re-opens its signed
    # diagnosis for editing.
    if db_obj.is_cancelled or is_content_locked(db_obj.status, "nongyne"):
        raise closed_case_error(db_obj, "It can't be sent to a pathologist again.")

    db_obj.pathologist_id = pathologist_id
    if not db_obj.cytotechnologist_id:
        db_obj.cytotechnologist_id = current_user_id
    db_obj.is_screened = True
    if db_obj.screened_at is None:
        db_obj.screened_at = local_now()
    if status_override:
        db_obj.status = status_override

    if signers is not None:
        current_diag = (
            db.query(NongyneDiagnosis)
            .filter(
                NongyneDiagnosis.case_id == case_id,
                NongyneDiagnosis.is_current.is_(True),
            )
            .first()
        )
        if current_diag:
            current_diag.signers = verify_signers_on_save(
                db, signers, current_diag.signers, current_user_id
            )
            db.add(current_diag)

    db.add(db_obj)
    db.flush()

    cyto_path_qc.safe_capture_screening(
        db, case_type="nongyne", case=db_obj, cytotech_id=db_obj.cytotechnologist_id
    )

    try:
        db.commit()
    except Exception:
        db.rollback()
        raise

    return (
        db.query(NongyneCytologyCase)
        .options(
            selectinload(NongyneCytologyCase.patient).selectinload(Patient.title),
            selectinload(NongyneCytologyCase.hospital),
            selectinload(NongyneCytologyCase.pathologist),
            selectinload(NongyneCytologyCase.cytotechnologist),
        )
        .filter(NongyneCytologyCase.id == case_id)
        .first()
    )


def delete_nongyne_case(db: Session, case_id: int):
    db_obj = db.query(NongyneCytologyCase).filter(NongyneCytologyCase.id == case_id).first()

    if not db_obj:
        return None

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


def cancel_nongyne_case(db: Session, case_id: int, user_id: int, reason: str):
    db_obj = db.query(NongyneCytologyCase).filter(NongyneCytologyCase.id == case_id).first()

    if not db_obj:
        return None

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


def get_nongyne_statistics(
    db: Session, start_date, end_date, pathologist_id: int = None, cytotechnologist_id: int = None
):
    from collections import defaultdict

    query = db.query(NongyneCytologyCase).filter(
        func.date(NongyneCytologyCase.registered_at) >= start_date,
        func.date(NongyneCytologyCase.registered_at) <= end_date,
    )
    if pathologist_id:
        query = query.filter(NongyneCytologyCase.pathologist_id == pathologist_id)
    if cytotechnologist_id:
        query = query.filter(NongyneCytologyCase.cytotechnologist_id == cytotechnologist_id)

    all_cases = add_first_out_at(query, NongyneCytologyCase).all()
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


def get_nongyne_slide_quality_stats(db: Session, start_date, end_date):
    def _count_quality(field):
        rows = (
            db.query(field, func.count(NongyneCytologyCase.id))
            .filter(
                func.date(NongyneCytologyCase.registered_at) >= start_date,
                func.date(NongyneCytologyCase.registered_at) <= end_date,
            )
            .group_by(field)
            .all()
        )
        result = {"good": 0, "fair": 0, "poor": 0, "unspecified": 0}
        for val, cnt in rows:
            key = val if val in result else "unspecified"
            result[key] += cnt
        return result

    slide = _count_quality(NongyneCytologyCase.slide_quality)
    stain = _count_quality(NongyneCytologyCase.stain_quality)
    total = sum(slide.values())

    comment_rows = (
        db.query(NongyneCytologyCase)
        .filter(
            func.date(NongyneCytologyCase.registered_at) >= start_date,
            func.date(NongyneCytologyCase.registered_at) <= end_date,
            NongyneCytologyCase.quality_comment.isnot(None),
            func.trim(NongyneCytologyCase.quality_comment) != "",
        )
        .order_by(NongyneCytologyCase.registered_at.desc())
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


# =====================================================================
# Specimen Storage & Disposal — รายการเคสสำหรับหน้าจัดเก็บ/ทำลายสิ่งส่งตรวจ
#
# เกณฑ์ว่าทิ้งได้หรือยังมาจากสองอย่าง: ระบุที่เก็บแล้ว และออกผลมาครบกำหนด
# อายุคำนวณใน SQL ไม่ใช่ใน Python หลัง query เพราะ count()/pagination
# ต้องนับชุดเดียวกัน
# =====================================================================

DISPOSAL_BUCKETS = ("due", "not_due", "blocked")


def _days_since_report_expr():
    """จำนวนวันนับจากวันรายงานผลถึงวันนี้ แบบนับเป็นวันปฏิทิน

    cast เป็น DATE ทั้งสองข้างก่อนลบ (Postgres คืน integer) เพื่อให้ได้เลขเดียวกับ
    (today - report_at.date()).days ฝั่ง Python — ถ้าใช้ now() - report_at ตรง ๆ
    รายงานที่ออกเมื่อ 23:00 เมื่อวานจะนับเป็น 0 วัน
    """
    return cast(literal(local_now()), Date) - cast(NongyneCytologyCase.report_at, Date)


def slides_only_specimen_types():
    """ชื่อ specimen type ที่ติ๊ก slides_only ไว้ใน master data"""
    return select(SpecimenTemplate.name).where(
        SpecimenTemplate.category == "nongyne_cyto",
        SpecimenTemplate.slides_only.is_(True),
    )


def _has_leftover_specimen():
    """เคสที่มีสิ่งส่งตรวจเหลืออยู่ในตู้เย็นจริง

    เคสสไลด์อย่างเดียว (เช่น FNA ที่ป้ายสไลด์มาจากข้างเตียง) ไม่มีของให้จัดเก็บ
    และไม่มีของให้ทำลาย จึงตัดออกจากทุกหน้าของทั้งสองขั้น — ถ้าตัดแค่ฝั่งจัดเก็บ
    เคสจะไปค้างถัง "ติดเงื่อนไข" ของหน้าทำลายตลอดไป เพราะการทำลายบังคับว่าต้อง
    จัดเก็บก่อน

    เคสเก็บ specimen_type เป็นชื่อ ไม่ใช่ FK จึงเทียบด้วยชื่อ ถ้า template ถูก
    เปลี่ยนชื่อหรือลบ เคสจะกลับมาโผล่ในหน้าจัดเก็บ ซึ่งปลอดภัยกว่าหายไปเงียบๆ
    ส่วน specimen_type ที่เป็น NULL ต้องเช็คแยก เพราะ NULL NOT IN (...) ได้ NULL
    ไม่ใช่ true เคสนั้นจะหลุดหายไปด้วย
    """
    return or_(
        NongyneCytologyCase.specimen_type.is_(None),
        NongyneCytologyCase.specimen_type.not_in(slides_only_specimen_types()),
    )


def _disposal_base_query(db: Session, search: str = None):
    query = db.query(NongyneCytologyCase).filter(
        NongyneCytologyCase.is_cancelled.is_(False),
        NongyneCytologyCase.discard_status.is_(False),
        _has_leftover_specimen(),
    )
    if search:
        s = f"%{search}%"
        query = query.join(
            Patient, NongyneCytologyCase.patient_id == Patient.id
        ).filter(
            or_(
                NongyneCytologyCase.accession_no.ilike(s),
                NongyneCytologyCase.hn.ilike(s),
                Patient.name.ilike(s),
                Patient.ln.ilike(s),
            )
        )
    return query


def _reported_filters():
    """เคสที่ออกผลจริงแล้วเท่านั้นจึงจะเข้าคิวทิ้งได้

    เคสที่ยังไม่ published ไม่โผล่ในหน้านี้เลย — มันยังเป็นงานของ worklist วินิจฉัย
    """
    return (
        NongyneCytologyCase.status == "published",
        NongyneCytologyCase.report_at.is_not(None),
        NongyneCytologyCase.is_pending.is_(False),
    )


def get_disposal_candidates(
    db: Session,
    *,
    bucket: str = "due",
    skip: int = 0,
    limit: int = 20,
    search: str = None,
    retention_days: int = 30,
) -> dict:
    """เคสที่รอทิ้ง แยกเป็น 3 ถัง

    due      = ออกผลแล้วครบ retention_days วัน ไม่ค้าง pending และยังไม่อยู่ในใบที่เปิดค้าง
    not_due  = ออกผลแล้วแต่ยังไม่ครบกำหนด
    blocked  = ค้าง pending อยู่ (ทุก status) — ไว้ให้แลปตามเก็บ
    """
    from app.crud.nongyne_specimen_disposal_batch import open_batch_case_ids_subquery

    if bucket not in DISPOSAL_BUCKETS:
        bucket = "due"

    age = _days_since_report_expr()
    query = _disposal_base_query(db, search)

    if bucket == "blocked":
        # ครบกำหนดวันแล้วแต่ยังทิ้งไม่ได้ — ค้าง pending หรือยังไม่ระบุที่เก็บ
        # ถ้าไม่รวมข้อหลังไว้ด้วย เคสที่ถึงกำหนดแต่ยังไม่ได้จัดเก็บจะหายไปจากทุกถัง
        query = query.filter(
            or_(
                NongyneCytologyCase.is_pending.is_(True),
                and_(
                    NongyneCytologyCase.status == "published",
                    NongyneCytologyCase.report_at.is_not(None),
                    age >= retention_days,
                    NongyneCytologyCase.specimen_storage_status.is_(None),
                ),
            )
        )
        order_col = NongyneCytologyCase.registered_at.asc()
    else:
        query = query.filter(*_reported_filters())
        if bucket == "due":
            query = (
                query.filter(age >= retention_days)
                # ของที่ยังไม่ระบุที่เก็บ หยิบไปทิ้งตามใบไม่ได้ เพราะไม่รู้ว่าอยู่ไหน
                .filter(NongyneCytologyCase.specimen_storage_status.is_not(None))
                .filter(~NongyneCytologyCase.id.in_(open_batch_case_ids_subquery()))
            )
        else:
            query = query.filter(age < retention_days)
        # ของเก่าสุดขึ้นก่อน — คนทำงานไล่ทิ้งจากที่ค้างนานที่สุด
        order_col = NongyneCytologyCase.report_at.asc()

    total = query.count()
    items = (
        query.options(
            selectinload(NongyneCytologyCase.patient).selectinload(Patient.title),
            selectinload(NongyneCytologyCase.specimen_storer),
            selectinload(NongyneCytologyCase.specimen_disposer),
        )
        .order_by(order_col)
        .offset(skip)
        .limit(limit)
        .all()
    )

    today = local_now().date()
    for case in items:
        days = (today - case.report_at.date()).days if case.report_at else None
        case.days_since_report = days
        case.is_due = bucket == "due"
        case.block_reason = _disposal_block_reason(case, days, retention_days)

    return {"items": items, "total": total, "retention_days": retention_days}


def _disposal_block_reason(case, days, retention_days) -> str | None:
    """เหตุผลที่ยังทิ้งไม่ได้ — ข้อความเดียวกับที่ create_batch จะปฏิเสธ"""
    if case.is_pending:
        return f"ค้าง Pending{f' ({case.pending_reason})' if case.pending_reason else ''}"
    if case.status != "published" or not case.report_at:
        return "ยังไม่ได้รายงานผล"
    if days is not None and days < retention_days:
        return f"ยังไม่ครบ {retention_days} วันหลังรายงานผล (ครบแล้ว {days} วัน)"
    if not case.specimen_storage_status:
        return "ยังไม่ได้ระบุที่เก็บ"
    return None


def get_disposed_nongyne_cases(
    db: Session, skip: int = 0, limit: int = 20, search: str = None
) -> dict:
    query = db.query(NongyneCytologyCase).filter(
        NongyneCytologyCase.discard_status.is_(True)
    )
    if search:
        s = f"%{search}%"
        query = query.join(
            Patient, NongyneCytologyCase.patient_id == Patient.id
        ).filter(
            or_(
                NongyneCytologyCase.accession_no.ilike(s),
                NongyneCytologyCase.hn.ilike(s),
                Patient.name.ilike(s),
                Patient.ln.ilike(s),
            )
        )

    total = query.count()
    items = (
        query.options(
            selectinload(NongyneCytologyCase.patient).selectinload(Patient.title),
            selectinload(NongyneCytologyCase.specimen_storer),
            selectinload(NongyneCytologyCase.specimen_disposer),
        )
        .order_by(NongyneCytologyCase.discard_at.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )

    today = local_now().date()
    for case in items:
        case.days_since_report = (
            (today - case.report_at.date()).days if case.report_at else None
        )
        case.is_due = False
        case.block_reason = None

    return {"items": items, "total": total}


def get_unstored_nongyne_cases(db: Session, search: str = None):
    """เคสที่ยังไม่ได้ระบุที่เก็บสิ่งส่งตรวจ

    mirror get_unstored_cases ฝั่ง surgical — ตัดเคสที่ยกเลิก และเคสที่ส่งออกไป
    แลปนอก เพราะของไม่ได้อยู่ในตู้เย็นของเรา จึงไม่มีอะไรให้ระบุที่เก็บ
    เคสสไลด์อย่างเดียวก็ตัดด้วยเหตุผลเดียวกัน (ดู _has_leftover_specimen)
    """
    query = (
        db.query(NongyneCytologyCase)
        .options(selectinload(NongyneCytologyCase.patient).selectinload(Patient.title))
        .filter(
            NongyneCytologyCase.is_cancelled.is_(False),
            NongyneCytologyCase.specimen_storage_status.is_(None),
            NongyneCytologyCase.discard_status.is_(False),
            NongyneCytologyCase.is_out_lab.is_(False),
            NongyneCytologyCase.is_out_lab_consult.is_(False),
            _has_leftover_specimen(),
        )
    )
    if search:
        s = f"%{search}%"
        query = query.join(
            Patient, NongyneCytologyCase.patient_id == Patient.id
        ).filter(
            or_(
                NongyneCytologyCase.accession_no.ilike(s),
                NongyneCytologyCase.hn.ilike(s),
                Patient.name.ilike(s),
                Patient.ln.ilike(s),
            )
        )
    return query.order_by(NongyneCytologyCase.id.desc()).all()


def get_stored_nongyne_cases(
    db: Session, skip: int = 0, limit: int = 20, search: str = None
) -> dict:
    """เคสที่ระบุที่เก็บแล้วและยังไม่ถูกทำลาย — คือของที่ยังอยู่ในตู้เย็นจริง

    เคสสไลด์อย่างเดียวที่มีสถานะ Stored ค้างอยู่ (migration ของขั้นจัดเก็บ backfill
    ให้ทุกเคสที่ออกผลแล้ว) ก็ตัดออก เพราะในตู้เย็นไม่มีของของเคสนั้น
    """
    query = db.query(NongyneCytologyCase).filter(
        NongyneCytologyCase.is_cancelled.is_(False),
        NongyneCytologyCase.specimen_storage_status.is_not(None),
        NongyneCytologyCase.discard_status.is_(False),
        _has_leftover_specimen(),
    )
    if search:
        s = f"%{search}%"
        query = query.join(
            Patient, NongyneCytologyCase.patient_id == Patient.id
        ).filter(
            or_(
                NongyneCytologyCase.accession_no.ilike(s),
                NongyneCytologyCase.hn.ilike(s),
                NongyneCytologyCase.specimen_storage_container.ilike(s),
                Patient.name.ilike(s),
                Patient.ln.ilike(s),
            )
        )

    total = query.count()
    items = (
        query.options(
            selectinload(NongyneCytologyCase.patient).selectinload(Patient.title),
            selectinload(NongyneCytologyCase.specimen_storer),
        )
        .order_by(NongyneCytologyCase.id.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )

    today = local_now().date()
    for case in items:
        case.days_since_report = (
            (today - case.report_at.date()).days if case.report_at else None
        )
        case.is_due = False
        case.block_reason = None

    return {"items": items, "total": total}


def bulk_update_nongyne_storage_status(
    db: Session, case_ids: list[int], container_number: str, user_id: int
):
    cases = (
        db.query(NongyneCytologyCase)
        .filter(NongyneCytologyCase.id.in_(case_ids))
        .all()
    )

    now = local_now()
    for c in cases:
        c.specimen_storage_status = "Stored"
        c.specimen_storage_container = container_number
        c.specimen_storage_at = now
        c.specimen_storage_by_id = user_id

    try:
        db.commit()
    except Exception:
        db.rollback()
        raise

    return cases
