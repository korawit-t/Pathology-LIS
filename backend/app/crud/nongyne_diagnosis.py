from fastapi import HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import desc, func as sql_func
from app.utils.time import local_now
from app.utils.consult_lock import assert_consult_not_locked
from app.utils.diagnosis_lock import closed_case_error, is_closed, split_update_of_closed_case
from app.utils.report_text import text_changed
from app.utils.signatures import (
    CYTOTECH_SIGNER_ROLES,
    reconcile_signatures,
    without_signatures,
)
from app.crud.system_setting import get_master_settings

from app.models.nongyne_diagnosis import NongyneDiagnosis
from app.models.nongyne_cyto_case import NongyneCytologyCase
from app.models.nongyne_cyto_report import NongyneCytoReport
from app.models.patient import Patient
from app.models.organization import Hospital
from app.schemas.nongyne_diagnosis import (
    NongyneDiagnosisCreate,
    NongyneDiagnosisUpdate,
    NongyneDiagnosisRevise,
)

def get_nongyne_diagnosis_by_id(db: Session, diag_id: int):
    return db.query(NongyneDiagnosis).filter(NongyneDiagnosis.id == diag_id).first()

def get_diagnoses_by_case(db: Session, case_id: int):
    """Return all diagnoses for a case, newest first, each marked with
    ``is_open_addendum`` (see the response schema)."""
    rows = (
        db.query(NongyneDiagnosis)
        .filter(NongyneDiagnosis.case_id == case_id)
        .order_by(desc(NongyneDiagnosis.created_at))
        .all()
    )
    case = db.query(NongyneCytologyCase).filter(NongyneCytologyCase.id == case_id).first()
    published = bool(case and case.status == "published" and not case.is_cancelled)
    published_at = last_published_at(db, case_id) if published else None
    for row in rows:
        row.is_open_addendum = published and not went_out(db, row, published_at)
    return rows


def get_current_diagnosis(db: Session, case_id: int):
    """Return the single is_current diagnosis for a case."""
    return (
        db.query(NongyneDiagnosis)
        .filter(NongyneDiagnosis.case_id == case_id, NongyneDiagnosis.is_current.is_(True))
        .order_by(desc(NongyneDiagnosis.created_at))
        .first()
    )

def last_published_at(db: Session, case_id: int):
    return (
        db.query(sql_func.max(NongyneCytoReport.published_at))
        .filter(NongyneCytoReport.case_id == case_id, NongyneCytoReport.status == "published")
        .scalar()
    )


_UNSET = object()


def went_out(db: Session, row: NongyneDiagnosis, published_at=_UNSET) -> bool:
    """Whether a published report was built with this entry on record. An
    addendum is written while the case still says "published", so the status of
    the case cannot tell its open entry from the ones already reported.

    Pass ``published_at`` (from last_published_at) when checking many rows."""
    if published_at is _UNSET:
        published_at = last_published_at(db, row.case_id)
    if published_at is None:
        return row.status == "signed"
    return row.created_at <= published_at


def _open_addendum(db: Session, case) -> NongyneDiagnosis | None:
    """The report after the first that was started and is in no published
    report yet, if there is one."""
    if case is None or case.status != "published":
        return None
    published_at = last_published_at(db, case.id)
    return next(
        (row for row in get_diagnoses_by_case(db, case.id) if not went_out(db, row, published_at)),
        None,
    )


def _refuse_second_open_addendum(db: Session, case) -> None:
    """One unsigned new report at a time. A second one (from a tab open since
    before, or a page that started over instead of continuing) would leave the
    first behind, and older versions printed that one too."""
    if _open_addendum(db, case) is not None:
        raise HTTPException(
            status_code=409,
            detail="This case already has an unsigned new report. Reload the page to continue it.",
        )


def _refuse_second_first_report(db: Session, case, entry_type: str) -> None:
    """Everybody who works on a case before it is signed out writes to one
    entry. A second one, from a page opened before the first was saved, would be
    the newest: it takes the place of the screener's text and signature on the
    page and in the report. Only a signed-out case takes another, and the page
    says that it is starting one."""
    if case is None or (case.status == "published" and entry_type != "Original"):
        return
    if db.query(NongyneDiagnosis.id).filter(NongyneDiagnosis.case_id == case.id).first():
        raise HTTPException(
            status_code=409,
            detail="This case already has a diagnosis. Reload the page to see it before saving again.",
        )


def _assert_accepts_new_entry(case) -> None:
    """A published case takes an addendum; one that is cancelled or waiting for
    approval takes nothing."""
    if is_closed(case, "nongyne") and (case.is_cancelled or case.status != "published"):
        raise closed_case_error(case, "")


def create_nongyne_diagnosis(
    db: Session, obj_in: NongyneDiagnosisCreate, actor_id: int | None = None
):
    # Locked, so that of two first saves at the same moment the second sees the
    # first one's entry.
    case = (
        db.query(NongyneCytologyCase)
        .filter(NongyneCytologyCase.id == obj_in.case_id)
        .populate_existing()
        .with_for_update(of=NongyneCytologyCase)
        .first()
    )
    assert_consult_not_locked(case)
    _assert_accepts_new_entry(case)
    _refuse_second_first_report(db, case, obj_in.entry_type)
    _refuse_second_open_addendum(db, case)

    if obj_in.diagnosis_order is not None:
        diagnosis_order = obj_in.diagnosis_order
    else:
        max_order = db.query(sql_func.max(NongyneDiagnosis.diagnosis_order))\
            .filter(NongyneDiagnosis.case_id == obj_in.case_id).scalar() or 0
        signed_exists = db.query(NongyneDiagnosis).filter(
            NongyneDiagnosis.case_id == obj_in.case_id,
            NongyneDiagnosis.status == "signed"
        ).first()
        diagnosis_order = (max_order + 1) if signed_exists else 1

    db_obj = NongyneDiagnosis(
        case_id=obj_in.case_id,
        gross_description=obj_in.gross_description,
        microscopic_description=obj_in.microscopic_description,
        diagnosis=obj_in.diagnosis,
        comment=obj_in.comment,
        status="draft",
        entry_type=obj_in.entry_type,
        revision_reason=obj_in.revision_reason,
        diagnosis_order=diagnosis_order,
        signers=verify_signers_on_save(db, obj_in.signers, None, actor_id),
    )
    db.add(db_obj)
    db.commit()
    db.refresh(db_obj)
    return db_obj

# What a signature on a non-gyne result is given to.
_RESULT_FIELDS = ("gross_description", "microscopic_description", "diagnosis", "comment")


def signatures_after_change(signers):
    """The signers of a result that is no longer the one they signed. The
    screener stays signed: theirs is for the screening, given when the case is
    handed over, and the pathologist writes the result from there."""
    return without_signatures(signers, keep_roles=CYTOTECH_SIGNER_ROLES)


def _requires_all_signatures(db: Session) -> bool:
    settings = get_master_settings(db)
    return bool(settings and settings.require_all_non_gyne_sign)


def verify_signers_on_save(db: Session, signers, on_record, actor_id):
    """Under 'Require All Signatures (Non-Gyne)' a save can add only the saver's
    own signature — anyone else's signed_at stays as recorded (or is cleared).
    The publish gate trusts these saved signatures, so they must be real.
    Returns the signers to store (unchanged when the setting is off)."""
    if signers is None:
        return signers
    if not _requires_all_signatures(db):
        return signers
    return reconcile_signatures(signers, on_record, actor_id, local_now().isoformat())


def update_nongyne_diagnosis(
    db: Session, db_obj: NongyneDiagnosis, obj_in: NongyneDiagnosisUpdate, actor_id: int | None = None
):
    case = db.query(NongyneCytologyCase).filter(NongyneCytologyCase.id == db_obj.case_id).first()
    assert_consult_not_locked(case)

    update_data = obj_in.model_dump(exclude_unset=True)
    on_record = db_obj.signers
    if text_changed(db_obj, update_data, _RESULT_FIELDS) and _requires_all_signatures(db):
        # The people who signed saw the earlier result. A save that leaves the
        # signers out would keep them as they are.
        on_record = signatures_after_change(on_record)
        update_data.setdefault("signers", on_record)
    if "signers" in update_data:
        update_data["signers"] = verify_signers_on_save(
            db, update_data["signers"], on_record, actor_id
        )

    if is_closed(case, "nongyne") and (
        case.is_cancelled or case.status != "published" or went_out(db, db_obj)
    ):
        update_data, refused = split_update_of_closed_case(case, db_obj, update_data)
        if refused:
            raise closed_case_error(case, "Start a new report (addendum) to correct it.")

    for field, value in update_data.items():
        setattr(db_obj, field, value)

    if update_data.get("status") == "signed" and db_obj.diagnosis_at is None:
        db_obj.diagnosis_at = local_now()

    db.add(db_obj)
    db.commit()
    db.refresh(db_obj)
    return db_obj

def revise_nongyne_diagnosis(db: Session, old_diag_id: int, obj_in: NongyneDiagnosisRevise):
    """Create a new revision/addendum and retire the old version."""
    old_diag = get_nongyne_diagnosis_by_id(db, old_diag_id)
    if not old_diag:
        return None
    case = db.query(NongyneCytologyCase).filter(NongyneCytologyCase.id == old_diag.case_id).first()
    assert_consult_not_locked(case)
    _assert_accepts_new_entry(case)
    _refuse_second_open_addendum(db, case)

    # Retire all current versions for this case
    db.query(NongyneDiagnosis).filter(
        NongyneDiagnosis.case_id == old_diag.case_id,
        NongyneDiagnosis.is_current.is_(True),
    ).update({"is_current": False}, synchronize_session=False)

    new_diag = NongyneDiagnosis(
        case_id=old_diag.case_id,
        previous_version_id=old_diag.id,
        diagnosis_order=old_diag.diagnosis_order,
        entry_type=obj_in.entry_type,
        microscopic_description=obj_in.microscopic_description,
        diagnosis=obj_in.diagnosis,
        comment=obj_in.comment,
        revision_reason=obj_in.revision_reason,
        status="draft",
        is_current=True,
    )

    db.add(new_diag)
    db.commit()
    db.refresh(new_diag)
    return new_diag

def delete_nongyne_diagnosis(db: Session, diag_id: int):
    db_obj = get_nongyne_diagnosis_by_id(db, diag_id)
    if db_obj:
        # Same rule as crud.surgical_diagnosis.delete_diagnosis. Correcting a
        # signed result is a revision, which keeps the version it replaces.
        # diagnosis_at too: it is stamped at the first sign-off and stays, while
        # update_nongyne_diagnosis writes whatever status it is sent.
        if db_obj.status == "signed" or db_obj.diagnosis_at is not None:
            raise HTTPException(status_code=400, detail="Cannot delete a signed diagnosis.")
        db.delete(db_obj)
        db.commit()
        return True
    return False

def prepare_nongyne_report_data(db: Session, case_id: int):
    case = db.query(NongyneCytologyCase).filter(NongyneCytologyCase.id == case_id).first()
    if not case:
        return None
        
    patient = db.query(Patient).filter(Patient.id == case.patient_id).first()
    hospital = db.query(Hospital).filter(Hospital.id == case.hospital_id).first()
    hospital_name = hospital.name if hospital else None
    
    active_diag = get_current_diagnosis(db, case_id)
    is_pending = not active_diag or active_diag.status != "signed"

    # Build signers list: prefer stored signers on diagnosis, fall back to case pathologist
    signers = []
    if active_diag and active_diag.signers:
        from app.models.user import User
        for s in active_diag.signers:
            u = db.query(User).filter(User.id == s.get("user_id")).first()
            if u:
                signers.append({
                    "full_name": u.full_name or "",
                    "report_name": u.report_name or u.full_name or "",
                    "role": s.get("role", "primary"),
                })
    elif case.pathologist:
        signers.append({
            "full_name": case.pathologist.full_name or "Unknown Pathologist",
            "report_name": case.pathologist.report_name or case.pathologist.full_name or "Unknown Pathologist",
            "role": "primary",
        })
        
    return {
        "lab_name_en_snapshot": "PATHOLOGY LABORATORY",
        "lab_address_snapshot": "123 Health Ave, Medical City",
        "report_logo_url_snapshot": None,
        "patient_title": patient.title.title if patient and patient.title else "",
        "patient_name": patient.name if patient else "Unknown",
        "patient_hn": case.hn,
        "patient_gender": patient.gender if patient else "",
        "patient_age_display": patient.age_display if patient else "",
        "accession_no": case.accession_no,
        "clinician_name": case.clinician_name,
        "hospital_name": hospital_name,
        "department_name": case.department.name if case.department else None,
        "registered_at": case.registered_at,
        "collect_at": case.collect_at,
        "reported_at": active_diag.diagnosis_at if active_diag else None,
        "clinical_history_snapshot": case.clinical_diagnosis or case.clinical_history,
        "specimen_site": case.collection_site,
        "specimen_description": case.specimen_type,
        "specimen_volume": case.received_volume_ml,
        "specimen_volume_unit": "ml",
        "is_pending": is_pending,
        "diagnosis_summary": active_diag.diagnosis if active_diag else "",
        "microscopic_summary": active_diag.microscopic_description if active_diag else "",
        "comment_summary": active_diag.comment if active_diag else "",
        "signers": signers
    }

