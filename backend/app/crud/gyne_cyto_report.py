import random
from sqlalchemy import or_
from sqlalchemy.orm import Session
from app.crud.system_setting import get_master_settings, get_settings as get_system_settings
from datetime import datetime
from zoneinfo import ZoneInfo
from app.utils.time import local_now
from app.utils.release_guard import assert_not_cancelled
from app.utils.signatures import (
    CYTOTECH_SIGNER_ROLES,
    NO_SIGNER_DETAIL,
    reconcile_signatures,
    signers_left_out,
    without_signatures,
)
from app.utils.storage_paths import find_for_report
from app.models.gyne_cyto_report import GyneCytoReport, GyneReportStatus, GyneReportType, GyneReportSigner
from app.models.gyne_cyto_case import GyneCytologyCase
from app.models.gyne_diagnosis import GyneDiagnosis
from app.models.gyne_case_image import GyneCaseImage
from app.models.user import User
from app.crud.organization import resolve_lab_header
from app.crud.report_images import case_images_snapshot
from fastapi import HTTPException
from app.services import pdf_service
from dateutil.relativedelta import relativedelta
from datetime import date
from typing import List
import base64
from app.crud import his_export_log as his_export_crud
from app.crud import outlab_consult_request as consult_crud
from app.crud import cyto_path_correlation as cyto_path_qc
from app.crud.gyne_qc_guard import QC_REVIEW_DENIED, assert_not_awaiting_qc, deny
from app.core.roles import CAN_REVIEW_GYNE_QC
from app.services.notification_service import notify_event
from app.utils.report_release import last_out_at

_BKK = ZoneInfo("Asia/Bangkok")


def build_gyne_export_payload(report: GyneCytoReport) -> dict:
    """Structured export payload for outbound HIS delivery. Keeps report
    column knowledge local to this domain — app/his_export/ never needs to
    know gyne-specific field names."""
    return {
        "accession_no": report.accession_no,
        "patient_title": report.patient_title,
        "patient_name": report.patient_name,
        "patient_ln": report.patient_ln,
        "patient_hn": report.patient_hn,
        "patient_cid": report.patient_cid,
        "patient_birth_date": report.patient_birth_date.isoformat() if report.patient_birth_date else None,
        "patient_age": report.patient_age,
        "patient_gender": report.patient_gender,
        "hospital_name": report.hospital_name,
        "hospital_id": report.hospital_id,
        "department_name": report.department_name,
        "clinician_name": report.clinician_name,
        "report_type": report.report_type,
        "status": report.status.value if hasattr(report.status, "value") else report.status,
        "published_at": report.published_at.isoformat() if report.published_at else None,
        "version_no": report.version_no,
        "adequacy_text": report.adequacy_text,
        "endocervical_status_text": report.endocervical_status_text,
        "quality_text": report.quality_text,
        "category_1_text": report.category_1_text,
        "category_2_text": report.category_2_text,
        "diagnosis_text": report.interpretation,
        "microscopic_text": None,
        "comment_text": report.note,
        "pathologist_name": report.pathologist_name,
        "signers": report.signers_snapshot or [],
    }


def _fmt_dt(val) -> str | None:
    """Normalize a datetime or ISO string to 'DD/MM/YYYY HH:MM' in Bangkok time."""
    if not val:
        return None
    if isinstance(val, str):
        try:
            dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
            if dt.tzinfo:
                dt = dt.astimezone(_BKK).replace(tzinfo=None)
        except Exception:
            return val[:16].replace("T", " ")
    else:
        dt = val
    return dt.strftime("%d/%m/%Y %H:%M")


def _signers_on_record(db: Session, case_id: int) -> List[dict]:
    """The signer list saved on the case's current diagnosis."""
    current_diag = (
        db.query(GyneDiagnosis)
        .filter(GyneDiagnosis.case_id == case_id, GyneDiagnosis.is_current == True)
        .first()
    )
    return (current_diag.signers or []) if current_diag else []


def clear_signatures(db: Session, case_id: int) -> None:
    """Take every signature off the case's current diagnosis: the report was
    sent back, so everyone signs again after the correction. A signature left
    there also kept the case out of that person's worklist (exclude_signed_by)."""
    diagnosis = (
        db.query(GyneDiagnosis)
        .filter(GyneDiagnosis.case_id == case_id, GyneDiagnosis.is_current == True)
        .first()
    )
    if diagnosis:
        diagnosis.signers = without_signatures(diagnosis.signers)


def _verified_signers(
    db: Session, case_id: int, signers: List[dict] | None, current_user_id: int | None
) -> List[dict] | None:
    """Under 'Require All Signatures (Gyne)', take each signer's signed_at from
    the diagnosis on record rather than the request, so nobody can sign for
    someone else (see app/utils/signatures.py). Off → the request as-is."""
    settings = get_master_settings(db)
    if not (settings and settings.require_all_gyne_sign) or not signers:
        return signers
    return reconcile_signatures(
        signers,
        _signers_on_record(db, case_id),
        current_user_id,
        local_now(),
        actor_signs=True,
    )


def _reject_if_signatures_outstanding(
    db: Session, case_id: int, signers: List[dict] | None, current_user_id: int | None
) -> None:
    """Block a release while 'Require All Signatures (Gyne)' is on and a listed
    signer still hasn't signed — listed in the request or on the saved
    diagnosis — or when nobody is listed at all. Same 409 the approval-path
    gate in process_gyne_report_approval() raises."""
    settings = get_master_settings(db)
    if not (settings and settings.require_all_gyne_sign):
        return
    pending = [
        s
        for s in [*(signers or []), *signers_left_out(signers, _signers_on_record(db, case_id))]
        if not s.get("signed_at")
        and not (current_user_id and s.get("user_id") == current_user_id)
    ]
    if not pending:
        if not signers:
            raise HTTPException(status_code=409, detail=NO_SIGNER_DETAIL)
        return
    raise HTTPException(status_code=409, detail=outstanding_signatures_detail(db, pending))


def outstanding_signatures_detail(db: Session, pending: List[dict]) -> str:
    """Name who is outstanding rather than counting them — a bare number leaves
    the person signing off with no way to tell which row is blocking them."""
    names = {
        u.id: (u.report_name or u.full_name)
        for u in db.query(User)
        .filter(User.id.in_([s.get("user_id") for s in pending]))
        .all()
    }
    labels = [
        f"{names.get(s.get('user_id')) or 'user ' + str(s.get('user_id'))}"
        f" ({s.get('role') or 'primary'})"
        for s in pending
    ]
    return "Cannot publish — still waiting on a signature from: " + ", ".join(labels)


def get_report_by_id(db: Session, report_id: int):
    return db.query(GyneCytoReport).filter(GyneCytoReport.id == report_id).first()


def get_reports_by_case(db: Session, case_id: int):
    return (
        db.query(GyneCytoReport)
        .filter(GyneCytoReport.case_id == case_id)
        .order_by(GyneCytoReport.created_at.desc())
        .all()
    )


def get_all_reports(db: Session, skip: int = 0, limit: int = 20, search: str = None, status: str = None, is_print: bool = None, unprinted_first: bool = False, exclude_cancelled_cases: bool = False):
    query = db.query(GyneCytoReport).join(GyneCytologyCase)

    if exclude_cancelled_cases:
        query = query.filter(GyneCytologyCase.is_cancelled.isnot(True))

    if status:
        query = query.filter(GyneCytoReport.status == status)

    if is_print is not None:
        query = query.filter(GyneCytoReport.is_print == is_print)

    if search:
        search_term = f"%{search}%"
        from app.models.patient import Patient
        query = query.join(Patient, GyneCytologyCase.patient_id == Patient.id).filter(
            (GyneCytoReport.accession_no.ilike(search_term)) |
            (GyneCytologyCase.hn.ilike(search_term)) |
            (Patient.name.ilike(search_term))
        )

    total = query.count()
    # The print queue asks for everything still waiting to be printed up front,
    # newest first within each group.
    order_by = [GyneCytoReport.created_at.desc()]
    if unprinted_first:
        order_by.insert(0, GyneCytoReport.is_print.asc())
    items = query.order_by(*order_by).offset(skip).limit(limit).all()

    current_page = (skip // limit) + 1 if limit > 0 else 1

    return {
        "items": items, 
        "total": total,
        "page": current_page,
        "size": limit
    }


def _calculate_patient_age(birth_date: date, ref_date: date = None) -> dict:
    """คำนวณอายุคนไข้โดยละเอียด"""
    if not birth_date:
        return {"years": None, "display": "-"}
    if not ref_date:
        ref_date = date.today()
    diff = relativedelta(ref_date, birth_date)
    years_only = diff.years
    if diff.years >= 2:
        display = f"{diff.years} Y"
    elif diff.years >= 1:
        display = f"{diff.years} Y {diff.months} M"
    elif diff.months >= 1:
        display = f"{diff.months} M {diff.days} D"
    else:
        display = f"{diff.days} D"
    return {"years": years_only, "display": display}


def prepare_gyne_report_data(db: Session, case_id: int):
    """รวบรวมข้อมูล Snapshot สำหรับสร้าง Report"""
    # 1. ข้อมูลเคส
    db_case = db.query(GyneCytologyCase).filter(GyneCytologyCase.id == case_id).first()
    if not db_case:
        return None
    
    # 2. ข้อมูลผลวินิจฉัยปัจจุบัน
    db_diag = (
        db.query(GyneDiagnosis)
        .filter(GyneDiagnosis.case_id == case_id, GyneDiagnosis.is_current == True)
        .first()
    )
    
    # 3. ข้อมูลระบบ (Lab Name, etc.)
    settings = get_master_settings(db)
    
    # ดึงค่าพยาธิแพทย์ (Snapshot จากคนเซ็น หรือเจ้าของเคส)
    pathologist_name = "Not Specified"
    pathologist_id = None
    
    cytotechnologist_name = None
    cytotechnologist_id = None
    
    signers_data = []

    # 🚩 New Logic: Use signers from Diagnosis Draft
    if db_diag and db_diag.signers:
        user_ids = [s['user_id'] for s in db_diag.signers]
        users = db.query(User).filter(User.id.in_(user_ids)).all()
        user_map = {u.id: u for u in users}

        for s in db_diag.signers:
            u = user_map.get(s['user_id'])
            if u:
                s_obj = {
                    "user_id": u.id,
                    "full_name": u.full_name,
                    "report_name": u.report_name,
                    "role": s.get("role", "primary"),
                    "signed_at": _fmt_dt(s.get("signed_at")),
                }
                signers_data.append(s_obj)

                if s.get("role") == "primary":
                    pathologist_name = u.report_name or u.full_name
                    pathologist_id = u.id
                elif s.get("role") == "cytotechnologist":
                    cytotechnologist_name = u.report_name or u.full_name
                    cytotechnologist_id = u.id
    
    # Fallback to Case Pathologist if no signers in Diagnosis (Legacy support)
    elif db_case.pathologist:
        pathologist_name = db_case.pathologist.report_name or db_case.pathologist.full_name
        pathologist_id = db_case.pathologist_id
        
        # Add as primary signer for preview
        signers_data.append({
            "full_name": db_case.pathologist.full_name,
            "report_name": db_case.pathologist.report_name,
            "role": "primary",
            "signed_at": None
        })
        
    # เตรียมข้อมูล Snapshot ของคนไข้
    patient = db_case.patient
    
    # เตรียมข้อมูล Bethesda (Snapshot เป็น Text)
    adequacy_text = db_diag.adequacy_obj.text if db_diag and db_diag.adequacy_obj else None
    zone_text = db_diag.endocervical_status_obj.text if db_diag and db_diag.endocervical_status_obj else None
    quality_text = db_diag.quality_obj.text if db_diag and db_diag.quality_obj else None
    cat1_text = db_diag.category_1_obj.text if db_diag and db_diag.category_1_obj else None
    cat2_text = db_diag.category_2_obj.text if db_diag and db_diag.category_2_obj else None

    # คำนวณข้อมูอายุ (Simple logic for now, can be improved)
    # ในอนาคตอาจใช้เฮลเปอร์เดียวกับ Surgical
    patient_age = 0
    if patient and patient.birth_date:
        today = local_now()
        patient_age = today.year - patient.birth_date.year - ((today.month, today.day) < (patient.birth_date.month, patient.birth_date.day))

    return {
        "case_id": db_case.id,
        "accession_no": db_case.accession_no,
        # Consult covers this round prints (rendered from the consult rows).
        "consult_ids_snapshot": consult_crud.printable_consult_ids(db, "gyne", db_case.id),
        "patient_title": patient.title.title if patient and patient.title else None,
        "patient_name": patient.name if patient else "Unknown",
        "patient_ln": patient.ln if patient else None,
        "patient_hn": db_case.hn,
        "patient_cid": patient.cid if patient else None,
        "patient_birth_date": patient.birth_date if patient else None,
        "patient_age": patient_age,
        "patient_gender": patient.gender if patient else None,
        
        "hospital_id": db_case.hospital_id,
        "hospital_name": db_case.hospital.name if db_case.hospital else None,
        "department_name": db_case.department.name if db_case.department else None,
        "clinician_name": db_case.clinician_name,
        
        "specimen_type": db_case.specimen_type,
        "collection_site": db_case.collection_site,

        "adequacy_text": adequacy_text,
        "endocervical_status_text": zone_text,
        "quality_text": quality_text,
        "category_1_text": cat1_text,
        "category_2_text": cat2_text,
        
        "interpretation": db_diag.interpretation if db_diag else None,
        "note": db_diag.note if db_diag else None,
        
        "pathologist_id": pathologist_id,
        "pathologist_name": pathologist_name,
        
        "cytotechnologist_id": cytotechnologist_id,
        "cytotechnologist_name": cytotechnologist_name,
        "signers_snapshot": signers_data,
        
        "lab_name_snapshot": settings.lab_name_th if settings else "Pathology Lab",
        **_current_lab_header(db_case.hospital, settings),

        "registered_at": db_case.registered_at,
        "collect_at": db_case.collect_at,
        "report_type": GyneReportType.FINAL,
        "status": GyneReportStatus.PENDING_APPROVAL,
        "reported_at": local_now(),

        # 🚩 Non-Model Field (Must pop before creating model instance)
        "signers": signers_data
    }


# Signer roles that mean "screened this case", as opposed to reading it out.
# Mirrors the union in frontend/src/pages/GyneCytoDiagnosis/GyneDiagnosisEntryPage.tsx.


def _clear_prior_review(db_case) -> None:
    """Wipe the previous QC round's verdict off a case being re-flagged for review.

    `complete_gyne_review` stamps the verdict on the *case* (not per-report), so a
    case sent back to the cytotech on a Disagree still carries review_result=
    "disagree" when it is published again. The QC Review page's Pending filter is
    `is_reviewed=false` → `review_result IS NULL`, so without this the re-submitted
    case never reappears there — it sits under Reviewed showing the stale verdict,
    reviewer and date while its status reads Pending Review.
    """
    db_case.review_result = None
    db_case.review_note = None
    db_case.reviewed_by_id = None
    db_case.reviewed_at = None
    db_case.discrepancy_level = None


def freeze_signer_names(db: Session, report: GyneCytoReport) -> None:
    """Give a report being released a signers_snapshot if it has none.

    The snapshot comes from the diagnosis; one saved without signers leaves it
    empty, and the PDF then printed whatever the signers' accounts are called
    on the day it is opened. Done at release, not before: until then a
    co-signer can still be added or sign."""
    if report.signers_snapshot:
        return
    db.flush()
    rows = (
        db.query(GyneReportSigner)
        .filter(GyneReportSigner.report_id == report.id)
        .order_by(GyneReportSigner.id)
        .all()
    )
    if rows:
        report.signers_snapshot = [
            {
                "user_id": row.user_id,
                "full_name": row.user.full_name,
                "report_name": row.user.report_name,
                "role": row.role,
                "signed_at": _fmt_dt(row.signed_at),
            }
            for row in rows
        ]


def publish_gyne_report(
    db: Session,
    case_id: int,
    signers: List[dict] = None,
    current_user_id: int = None,
    is_abnormal: bool = False,
    is_out_lab_consult: bool = None,
    consult_reason: str = None,
):
    """สร้าง Snapshot และส่งเข้าสู่กระบวนการอนุมัติ (Pending) พร้อม 10% QC routing"""
    report_data = prepare_gyne_report_data(db, case_id)
    if not report_data:
        raise HTTPException(status_code=404, detail="Case or Diagnosis not found")
    db_case = db.query(GyneCytologyCase).filter(GyneCytologyCase.id == case_id).first()
    assert_not_cancelled(db_case)

    # Publishing again while the case awaits QC would re-roll the routing below
    # — a NILM call gets a fresh ~90% chance to go straight out — so the
    # review could be skipped just by retrying. Only complete_gyne_review may
    # take a case out of pending_review.
    assert_not_awaiting_qc(
        db,
        db_case,
        attempted="publish",
        user_id=current_user_id,
    )

    # "Require All Signatures (Gyne)" has to be enforced here too, not only in
    # process_gyne_report_approval() — a NILM case that isn't sampled for QC
    # never passes through that gate, it publishes straight out of this
    # function. The frontend already refuses to call publish until everyone
    # has signed when the setting is on; this is the server-side backstop —
    # judged on the signatures on record, not the ones the request claims.
    signers = _verified_signers(db, case_id, signers, current_user_id)
    _reject_if_signatures_outstanding(db, case_id, signers, current_user_id)

    # Nothing goes out while a consult is out of the lab or its result hasn't
    # been approved — the approver signs the printed cover.
    consult_crud.assert_releasable(db, "gyne", case_id)

    # 🚩 Safeguard: don't trust the client-sent is_abnormal flag alone. On a
    # re-publish (e.g. revising an already-abnormal, already-reviewed case),
    # a stale/wrong frontend flag must not let it slip into the random NILM
    # QC pool. Re-derive from the current diagnosis's own category, and from
    # specimen adequacy — Unsatisfactory specimens must route to a pathologist
    # the same as an abnormal category, but adequacy is a separate column
    # (GyneDiagnosis.adequacy_obj) from category_1_obj so it needs its own check.
    db_diag_for_check = (
        db.query(GyneDiagnosis)
        .filter(GyneDiagnosis.case_id == case_id, GyneDiagnosis.is_current == True)
        .first()
    )
    category_is_abnormal = bool(
        db_diag_for_check
        and db_diag_for_check.category_1_obj
        and (db_diag_for_check.category_1_obj.code or "").startswith("3")
    )
    adequacy_is_unsatisfactory = bool(
        db_diag_for_check
        and db_diag_for_check.adequacy_obj
        and "unsatisfactory" in (db_diag_for_check.adequacy_obj.text or "").lower()
    )
    is_abnormal = bool(is_abnormal) or category_is_abnormal or adequacy_is_unsatisfactory

    existing_count = db.query(GyneCytoReport).filter(GyneCytoReport.case_id == case_id).count()
    report_data["version_no"] = existing_count + 1

    if existing_count > 0:
        report_data["report_type"] = GyneReportType.REVISED

    report_data.pop("signers", None)

    report_data["images_snapshot"] = _case_report_images(db, case_id)

    db_report = GyneCytoReport(**report_data)
    db.add(db_report)
    db.flush()

    if signers:
        for s in signers:
            signed_at_val = s.get("signed_at")
            if not signed_at_val and current_user_id and s["user_id"] == current_user_id:
                signed_at_val = local_now()
            new_signer = GyneReportSigner(
                report_id=db_report.id,
                user_id=s["user_id"],
                role=s.get("role", "primary"),
                signed_at=signed_at_val
            )
            db.add(new_signer)

    db_case = db.query(GyneCytologyCase).filter(GyneCytologyCase.id == case_id).first()
    if db_case:
        db_case.is_reported = True
        db_case.report_at = local_now()

        if is_out_lab_consult is not None or consult_reason is not None:
            consult_crud.apply_case_flag(
                db, "gyne", db_case,
                flag=is_out_lab_consult, reason=consult_reason, user_id=current_user_id,
            )
        # Every approved consult goes out on this round — it's already in the
        # snapshot's consult_ids_snapshot.
        consult_crud.mark_released(db, "gyne", case_id, db_report.id)

        settings = get_master_settings(db)
        qc_enabled = settings.enable_gyne_qc_system if settings else False

        # 🚩 A pathologist signing off IS the review — random NILM sampling
        # exists to catch missed abnormalities in a cytotechnologist's
        # unsupervised NILM call, and abnormal routing exists to put a
        # screener's abnormal call in front of a pathologist. Neither applies
        # when a pathologist is the one publishing: routing their own read-out
        # to pending_review only ever had them "review" themselves.
        #
        # Which hat, though? Small labs routinely give one account both
        # "pathologist" and "cytotechnologist", and that account screens
        # some cases and reads out others. The roles array alone can't tell
        # the two apart, so it would exempt every case they ever screen and
        # the NILM pool would come up empty at any sampling rate. The signer
        # row for this publish carries the hat they actually wore (the
        # frontend stamps "cytotechnologist" whenever the signer holds that
        # role), so a publisher who signed as the cytotech was screening,
        # not reviewing — their calls stay subject to QC.
        publisher = (
            db.query(User).filter(User.id == current_user_id).first()
            if current_user_id
            else None
        )
        publisher_has_pathologist_role = bool(
            publisher
            and publisher.roles
            and any(
                r in ("pathologist", "senior_pathologist")
                for r in publisher.roles
            )
        )
        publisher_signed_as_cytotech = bool(
            current_user_id
            and signers
            and any(
                s.get("user_id") == current_user_id
                and s.get("role") in CYTOTECH_SIGNER_ROLES
                for s in signers
            )
        )
        publisher_is_pathologist = (
            publisher_has_pathologist_role and not publisher_signed_as_cytotech
        )

        if is_abnormal and not publisher_is_pathologist:
            # A screener's abnormal call always requires pathologist review
            # regardless of the QC toggle
            _clear_prior_review(db_case)
            db_case.needs_review = True
            db_case.review_reason = "abnormal"
            db_case.review_requested_by_id = current_user_id
            db_case.status = "pending_review"
            cyto_path_qc.safe_capture_screening(
                db, case_type="gyne", case=db_case
            )
        else:
            flagged_for_review = False

            if qc_enabled and not publisher_is_pathologist:
                review_every_n = settings.nilm_review_every_n if settings else 10
                ct_user_id = db_case.cytotechnologist_id
                if not ct_user_id and signers:
                    for s in signers:
                        if s.get("role") in CYTOTECH_SIGNER_ROLES:
                            ct_user_id = s["user_id"]
                            break

                # ct_user_id deliberately does NOT gate the sampling. It only
                # names the screener in the notification, and it is routinely
                # absent: registration lets the registrar skip the "Screened by"
                # field, and a screener whose account lacks the cytotechnologist
                # role gets stamped "primary" in the signers array. Gating on it
                # made those cases skip QC silently — a fail-open on the one
                # control that catches a missed abnormality.
                if review_every_n and review_every_n > 0:
                    if random.random() < (review_every_n / 100.0):
                        _clear_prior_review(db_case)
                        db_case.needs_review = True
                        db_case.review_reason = "random_10pct"
                        db_case.review_requested_by_id = current_user_id
                        db_case.status = "pending_review"
                        flagged_for_review = True
                        cyto_path_qc.safe_capture_screening(
                            db, case_type="gyne", case=db_case, cytotech_id=ct_user_id
                        )

                        cytotech = (
                            db.query(User).filter(User.id == ct_user_id).first()
                            if ct_user_id
                            else None
                        )
                        notify_event(db, "gyne_qc_random_review", {
                            "hn": db_report.patient_hn or "-",
                            "name": db_report.patient_name or "-",
                            "id_case": db_report.accession_no or "-",
                            "accession_no": db_report.accession_no or "-",
                            "cytotech": cytotech.full_name if cytotech else "-",
                        })

            if not flagged_for_review:
                # NILM not sampled (or QC disabled), or a pathologist's own
                # read-out → publish directly
                db_case.status = "published"
                # A case that had been sent back after a "disagree" lands here
                # on its corrected re-publish — that corrected text is the
                # final one the ledger was waiting for. Cases that never
                # entered QC review stay out of the ledger entirely.
                cyto_path_qc.safe_capture_final(
                    db, case_type="gyne", case=db_case, only_if_tracked=True
                )
                db_report.status = GyneReportStatus.PUBLISHED
                db_report.published_at = local_now()
                freeze_signer_names(db, db_report)
                his_export_crud.enqueue(
                    db,
                    resource_type="GyneCytoReport",
                    resource_id=db_report.id,
                    accession_no=db_report.accession_no,
                    payload_snapshot=build_gyne_export_payload(db_report),
                )

    db.commit()
    db.refresh(db_report)
    return db_report


def _self_review_conflict(db: Session, db_case, reviewer_id: int) -> str | None:
    """Why reviewer_id may not give the verdict on this case's screening, or None.

    Excluded: whoever sent it into review, and its screener — the assigned
    cytotechnologist (on the case, or as frozen on the report under review, since
    the case's field stays editable) or anyone signed on in a cytotech role (on
    that report or the current diagnosis). Having a signed_at is deliberately
    NOT a disqualifier: with require_all_gyne_sign off, the screener's sign-off
    stamps every listed signer, including the pathologist about to review it.
    """
    if db_case.review_requested_by_id and db_case.review_requested_by_id == reviewer_id:
        return "you are the one who sent it for review"

    latest_report = (
        db.query(GyneCytoReport)
        .filter(GyneCytoReport.case_id == db_case.id)
        .order_by(GyneCytoReport.created_at.desc())
        .first()
    )
    screeners = {db_case.cytotechnologist_id, latest_report.cytotechnologist_id if latest_report else None}
    if reviewer_id in screeners - {None}:
        return "you are its screening cytotechnologist"

    current_diag = (
        db.query(GyneDiagnosis)
        .filter(GyneDiagnosis.case_id == db_case.id, GyneDiagnosis.is_current == True)
        .first()
    )
    roles_held = [
        s.role for s in (latest_report.signers if latest_report else [])
        if s.user_id == reviewer_id
    ] + [
        s.get("role") for s in ((current_diag.signers or []) if current_diag else [])
        if s.get("user_id") == reviewer_id
    ]
    if any(r in CYTOTECH_SIGNER_ROLES for r in roles_held):
        return "you are signed on as its screener"
    return None


def complete_gyne_review(
    db: Session,
    case_id: int,
    reviewer_id: int,
    review_result: str = "agree",
    review_note: str = None,
    discrepancy_level: str = None,
    is_out_lab_consult: bool = None,
    consult_reason: str = None,
):
    """Pathologist marks QC review done.
    agree    → publish directly (pathologist is the authority).
    disagree → send back to cytotech immediately (screened + report reset to draft).
    """
    db_case = db.query(GyneCytologyCase).filter(GyneCytologyCase.id == case_id).first()
    if not db_case:
        raise HTTPException(status_code=404, detail="Case not found")
    reviewer = db.query(User).filter(User.id == reviewer_id).first()
    if not CAN_REVIEW_GYNE_QC.allows(reviewer):
        deny(
            db,
            status_code=403,
            detail="Only a pathologist can complete a gyne QC review.",
            action=QC_REVIEW_DENIED,
            case_id=db_case.id,
            user_id=reviewer_id,
            reason="role",
            roles=list(reviewer.roles or []) if reviewer else [],
        )
    if db_case.status != "pending_review":
        raise HTTPException(status_code=400, detail="Case is not pending review")
    conflict = _self_review_conflict(db, db_case, reviewer_id)
    if conflict:
        deny(
            db,
            status_code=403,
            detail=(
                f"You cannot review this case — {conflict}. "
                "Another pathologist has to complete the QC review."
            ),
            action=QC_REVIEW_DENIED,
            case_id=db_case.id,
            user_id=reviewer_id,
            reason="self_review",
        )
    if review_result != "disagree":
        assert_not_cancelled(db_case)

    db_case.reviewed_by_id = reviewer_id
    db_case.reviewed_at = local_now()
    db_case.needs_review = False
    db_case.review_result = review_result
    db_case.review_note = review_note
    db_case.discrepancy_level = discrepancy_level if review_result == "disagree" else None

    # The QC ledger's verdict comes straight from this decision — gyne already
    # asks the pathologist exactly the concordance question, so nobody has to
    # grade the case a second time in the QC worklist.
    #
    # On "agree" the text standing now IS the final one, so freeze it. On
    # "disagree" it is still the cytotech's original: the corrected diagnosis
    # only exists after they redo it, and the re-publish above fills the final
    # side in then. Freezing here would record the rejected call as the final
    # result and make every disagreement look word-for-word identical.
    if review_result == "agree":
        cyto_path_qc.safe_capture_final(
            db, case_type="gyne", case=db_case, pathologist_id=reviewer_id
        )
    cyto_path_qc.safe_apply_gyne_review(
        db,
        case=db_case,
        reviewer_id=reviewer_id,
        review_result=review_result,
        discrepancy_level=discrepancy_level,
        review_note=review_note,
    )

    latest_report = (
        db.query(GyneCytoReport)
        .filter(GyneCytoReport.case_id == case_id)
        .order_by(GyneCytoReport.created_at.desc())
        .first()
    )

    if review_result == "disagree":
        # Send back to cytotech for correction
        db_case.status = "screened"
        db_case.is_reported = False
        clear_signatures(db, case_id)
        if latest_report:
            latest_report.status = GyneReportStatus.DRAFT
        db_case.report_at = last_out_at(db, db_case)
    else:
        # agree → pathologist's review IS the approval, publish directly.
        # Record the reviewer's actual signature time now — it was left null
        # when the cytotechnologist originally sent the case for review, so
        # the report doesn't show the pathologist as signing at send-time.
        # The report being published here was snapshotted when it was sent
        # for review, so only the consults it already carries went out — and
        # publish_gyne_report released those then. A consult approved since
        # waits for the next round, which will print it.
        if is_out_lab_consult is not None or consult_reason is not None:
            consult_crud.apply_case_flag(
                db, "gyne", db_case,
                flag=is_out_lab_consult, reason=consult_reason, user_id=reviewer_id,
            )

        now = local_now()
        db_case.status = "published"
        if latest_report:
            latest_report.status = GyneReportStatus.PUBLISHED
            latest_report.published_at = now

            if latest_report.signers_snapshot:
                latest_report.signers_snapshot = [
                    {**s, "signed_at": _fmt_dt(now)}
                    if s.get("user_id") == reviewer_id
                    else s
                    for s in latest_report.signers_snapshot
                ]

            for signer_row in latest_report.signers:
                if signer_row.user_id == reviewer_id and not signer_row.signed_at:
                    signer_row.signed_at = now
            freeze_signer_names(db, latest_report)

            # Enqueue after signers_snapshot is fully synced above, so the
            # export payload's signer list reflects the signature that was
            # just recorded rather than a stale pre-sync snapshot.
            his_export_crud.enqueue(
                db,
                resource_type="GyneCytoReport",
                resource_id=latest_report.id,
                accession_no=latest_report.accession_no,
                payload_snapshot=build_gyne_export_payload(latest_report),
            )

        current_diag = (
            db.query(GyneDiagnosis)
            .filter(GyneDiagnosis.case_id == case_id, GyneDiagnosis.is_current == True)
            .first()
        )
        if current_diag and current_diag.signers:
            current_diag.signers = [
                {**s, "signed_at": now.isoformat()}
                if s.get("user_id") == reviewer_id
                else s
                for s in current_diag.signers
            ]

    db.commit()
    db.refresh(db_case)
    return db_case


def prepare_gyne_report_pdf_data(db: Session, case_id: int, is_preview: bool = False, report_id: int = None):
    """เตรียมข้อมูลสำหรับ Render PDF (ดึงจาก Snapshot ล่าสุด หรือเรียบเรียงจาก Case)"""
    # ตอน preview ให้ดึงจาก GyneDiagnosis ปัจจุบันเสมอ ไม่ใช่ snapshot เก่า
    if is_preview:
        report = None
    elif report_id:
        report = db.query(GyneCytoReport).filter(GyneCytoReport.id == report_id).first()
    else:
        report = (
            db.query(GyneCytoReport)
            .filter(GyneCytoReport.case_id == case_id)
            .order_by(GyneCytoReport.created_at.desc())
            .first()
        )

    if not report:
        # ถ้ายังไม่มีรายงาน (เช่น กำลัง Preview) ให้ใช้ prepare_gyne_report_data เป็นฐาน
        data = prepare_gyne_report_data(db, case_id)
        if not data:
            return None
        # ปรับรูปแบบวันที่ให้พร้อมแสดงผล
        data["preview_date"] = local_now().strftime("%d/%m/%Y %H:%M")
        data["patient_age_display"] = _calculate_patient_age(data["patient_birth_date"])["display"] if data["patient_birth_date"] else "-"
        data["cytology_images"] = _embed_case_images(_case_report_images(db, case_id))
        _enrich_gyne_settings_snapshot(data, db, case_id)
        return data

    # ถ้ามีรายงานแล้ว ให้แปลงเป็นดิคชันนารี
    data = {c.name: getattr(report, c.name) for c in report.__table__.columns}

    db_case = db.query(GyneCytologyCase).filter(GyneCytologyCase.id == case_id).first()
    data["is_cancelled"] = bool(db_case and db_case.is_cancelled)

    # 🚩 Add Signers from Relationship to PDF Context
    if report.signers_snapshot:
        data["signers"] = [
            {**s, "signed_at": _fmt_dt(s.get("signed_at"))} for s in report.signers_snapshot
        ]
    elif report.signers:
        data["signers"] = [
            {
                "full_name": s.user.full_name,
                "report_name": s.user.report_name,
                "role": s.role,
                "signed_at": _fmt_dt(s.signed_at),
            }
            for s in report.signers
        ]
    else:
        # Fallback if no signers record (Legacy) -> Use snapshot pathologist_name
        data["signers"] = [{
            "full_name": report.pathologist_name,
            "report_name": report.pathologist_name,
            "role": "primary",
            "signed_at": _fmt_dt(report.reported_at),
        }]
    
    # เพิ่มเติมข้อมูลสำหรับการแสดงผล
    data["preview_date"] = local_now().strftime("%d/%m/%Y %H:%M")
    data["patient_age_display"] = _calculate_patient_age(data["patient_birth_date"])["display"] if data["patient_birth_date"] else "-"
    
    _enrich_gyne_settings_snapshot(data, db, case_id)

    # The images this version went out with, not the case's current ones (see
    # app/crud/report_images.py); NULL = published before images_snapshot existed.
    images = report.images_snapshot
    if images is None:
        images = _case_report_images(db, case_id)
    data["cytology_images"] = _embed_case_images(images)
    return data


def _current_lab_header(hospital, settings) -> dict:
    """Lab name/address/footer/logo as current settings would draw them — the case's
    hospital when it has use_custom_report_header, else the master SystemSetting.
    Frozen onto the report at publish; also the fallback for reports signed before
    the header was snapshotted."""
    name_en, address, logo_path = resolve_lab_header(hospital, settings)
    return {
        "lab_name_en_snapshot": name_en,
        "lab_address_snapshot": address,
        "report_footer_snapshot": (
            (settings.gyne_report_footer or settings.report_footer_text or "") if settings else ""
        ),
        # "" rather than None so "issued with no logo" stays distinct from a
        # pre-snapshot row (NULL).
        "report_logo_path_snapshot": logo_path or "",
    }


def _enrich_gyne_settings_snapshot(data: dict, db: Session, case_id: int) -> dict:
    """Resolve the header for rendering and embed the logo. Uses the header frozen on
    the report at publish; a report signed before that (report_logo_path_snapshot
    NULL — its stored address was the master one even for custom-header hospitals)
    follows current settings instead. Preview data already carries the current header."""
    if data.get("report_logo_path_snapshot") is None:
        settings = get_master_settings(db)
        db_case = db.query(GyneCytologyCase).filter(GyneCytologyCase.id == case_id).first()
        data.update(_current_lab_header(db_case.hospital if db_case else None, settings))

    logo_url = data["report_logo_path_snapshot"]
    if logo_url:
        try:
            full_path = find_for_report(logo_url, "logo")
            if full_path:
                with open(full_path, "rb") as f:
                    encoded = base64.b64encode(f.read()).decode("utf-8")
                    ext = full_path.suffix.lower().lstrip(".")
                    data["report_logo_url_snapshot"] = f"data:image/{ext};base64,{encoded}"
            else:
                data.setdefault("report_logo_url_snapshot", None)
        except Exception:
            data.setdefault("report_logo_url_snapshot", None)
    else:
        data.setdefault("report_logo_url_snapshot", None)
    return data


def _case_report_images(db: Session, case_id: int) -> list:
    """The case's current show_in_report images, as images_snapshot entries."""
    imgs = (
        db.query(GyneCaseImage)
        .filter(GyneCaseImage.case_id == case_id, GyneCaseImage.show_in_report == True)
        .order_by(GyneCaseImage.order)
        .all()
    )
    return case_images_snapshot(imgs)


def _embed_case_images(images: list) -> list:
    """Return images_snapshot entries as base64 JPEG data-URI dicts."""
    from PIL import Image as PILImage
    import io as _io

    result = []
    for img in images:
        try:
            full_path = find_for_report(img["image_url"], "gyne image")
            if not full_path:
                continue
            with PILImage.open(full_path) as pil_img:
                if pil_img.width > 800:
                    ratio = 800 / pil_img.width
                    pil_img = pil_img.resize((800, int(pil_img.height * ratio)), PILImage.LANCZOS)
                if pil_img.mode in ("RGBA", "P", "LA"):
                    pil_img = pil_img.convert("RGB")
                buf = _io.BytesIO()
                pil_img.save(buf, format="JPEG", quality=85)
                encoded = base64.b64encode(buf.getvalue()).decode("utf-8")
            result.append({
                "data_uri": f"data:image/jpeg;base64,{encoded}",
                "description": img.get("description") or "",
            })
        except Exception:
            continue
    return result


def get_gyne_report_pdf(
    db: Session,
    case_id: int,
    is_preview: bool = False,
    report_id: int = None,
    barcode: dict = None,
):
    """สร้าง PDF Blob สำหรับ Gyne Cyto Report

    `barcode` carries the footer barcode fields when the caller wants one; the
    template omits the footer entirely when they are absent.

    `is_preview` builds the page from the case's live data. A stored report
    that isn't published (awaiting QC review, sent back) is printed from its
    own snapshot and carries the PREVIEW mark as well.
    """
    report_data = prepare_gyne_report_pdf_data(db, case_id, is_preview=is_preview, report_id=report_id)
    if not report_data:
        return None

    if barcode:
        report_data.update(barcode)

    sys_settings = get_system_settings(db)
    active_template = f"reports/{sys_settings.gyne_report_template or 'gyne_cyto_report_template.html'}"
    pdf_blob = pdf_service.generate_pdf_blob(
        report_data,
        template_name=active_template,
        is_preview=is_preview or report_data.get("status") != GyneReportStatus.PUBLISHED,
    )
    from app.services.consult_cover import prepend_consult_covers

    return prepend_consult_covers(db, pdf_blob, report_data, case_type="gyne", case_id=case_id)


def get_pending_cosign_worklist_gyne(
    db: Session, user_id: int, page: int = 1, size: int = 20, search: str = None
):
    query = (
        db.query(GyneCytoReport)
        .join(GyneReportSigner)
        .filter(
            GyneReportSigner.user_id == user_id,
            GyneReportSigner.signed_at == None,
            GyneReportSigner.role != "primary",
            GyneCytoReport.status != GyneReportStatus.CANCELLED,
        )
    )
    if search:
        f = f"%{search}%"
        query = query.filter(
            or_(
                GyneCytoReport.accession_no.ilike(f),
                GyneCytoReport.patient_name.ilike(f),
                GyneCytoReport.patient_hn.ilike(f),
            )
        )
    total = query.count()
    items = query.order_by(GyneCytoReport.created_at.desc()).offset((page - 1) * size).limit(size).all()
    return {"items": items, "total": total, "page": page, "size": size}
