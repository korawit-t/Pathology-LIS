from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from sqlalchemy.orm import Session

from app.core.roles import (
    CAN_ACCESS_PATIENT,
    CAN_READ_REPORT,
    CAN_UPLOAD_OUTLAB_RESULT,
    CAN_WRITE_REPORT,
)
from app.db.database import get_db
from app.dependencies.auth import (
    CLINICIAN_FACING_ROLES,
    InternalStaffOnly,
    assert_hospital_scoped_access,
    check_password_status,
    get_current_user,
    get_scoped_hospital_ids,
)
from app.dependencies.step_up import require_step_up
from app.models.user import User
from app.utils.storage_paths import resolve_stored_file
from app.schemas.molecular_case import (
    MolecularCaseCancel,
    MolecularCaseCreate,
    MolecularCaseFinalize,
    MolecularCaseResponse,
    MolecularCaseUpdate,
    MolecularPrintQueuePagination,
    MolecularPrintStatusUpdate,
)
import app.crud.molecular_case as molecular_crud

# Clinician and hospital accounts reach only the endpoints named here (what
# the results portal calls); see InternalStaffOnly before adding one.
router = APIRouter(
    prefix="/molecular-cases",
    tags=["Molecular Cases"],
    dependencies=[
        Depends(check_password_status),
        Depends(InternalStaffOnly(open_to_external={
            "list_molecular_cases",
            "download_outlab_pdf",
            "download_result_pdf",
        })),
    ],
)


def _hospital_scope(current_user: User) -> Optional[List[int]]:
    """Hospital ids this account's collection queries may return, or None for
    unrestricted internal lab staff.

    CAN_READ_REPORT — the gate on every read endpoint below — admits the
    external "hospital" and "clinician" roles, so without this a referring
    account searching its own patients also gets back every other hospital's
    Molecular cases. Mirrors what read_surgical_archive and the Gyne/Non-Gyne
    case lists already do; the per-case endpoints use
    assert_hospital_scoped_access instead.
    """
    allowed = get_scoped_hospital_ids(current_user)
    return None if allowed is None else list(allowed)


def _assert_case_in_scope(case: dict, current_user: User) -> None:
    """403 unless this account may see the hospital the case belongs to.

    Reads effective_hospital_id, not hospital_id: the latter is standalone-only
    and is None for a case ordered on a Surgical block, which would deny every
    parent-linked case to an external account. See crud._effective_hospital_id.
    """
    assert_hospital_scoped_access(current_user, case.get("effective_hospital_id"))


@router.post("", response_model=MolecularCaseResponse, status_code=201, dependencies=[Depends(CAN_ACCESS_PATIENT)])
def create_standalone_molecular_case(
    payload: MolecularCaseCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Register a Molecular case directly (no parent Surgical case) — patient,
    hospital, HN/AN/VN, etc. are entered as part of this same request."""
    case = molecular_crud.create_standalone_molecular_case(db, payload, registrar_id=current_user.id)
    return molecular_crud.get_molecular_case(db, case.id)


@router.get("", response_model=List[MolecularCaseResponse], dependencies=[Depends(CAN_READ_REPORT)])
def list_molecular_cases(
    skip: int = 0,
    limit: int = 100,
    status: Optional[str] = None,
    is_outlab: Optional[bool] = None,
    parent_case_id: Optional[int] = None,
    stain_id: Optional[int] = None,
    search: Optional[str] = None,
    clinician: Optional[str] = None,
    assist_pathologist_id: Optional[int] = None,
    include_unassigned: bool = False,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    cases = molecular_crud.get_molecular_cases(
        db, skip=skip, limit=limit, status=status, is_outlab=is_outlab,
        parent_case_id=parent_case_id, stain_id=stain_id, search=search,
        clinician=clinician, hospital_ids=_hospital_scope(current_user),
        assist_pathologist_id=assist_pathologist_id,
        include_unassigned=include_unassigned,
    )
    return [_without_unreleased_result(case, current_user) for case in cases]


@router.get("/count", dependencies=[Depends(CAN_READ_REPORT)])
def count_molecular_cases(
    status: Optional[str] = None,
    is_outlab: Optional[bool] = None,
    assist_pathologist_id: Optional[int] = None,
    include_unassigned: bool = False,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Count matching cases without fetching them — for the dashboard tiles
    and the pathologist worklist's Molecular badge.

    Must stay declared above ``/{case_id}``: FastAPI matches in declaration
    order, so the other way round "count" is captured as a case id and the
    request 422s on int parsing.
    """
    return {
        "count": molecular_crud.count_molecular_cases(
            db, status=status, is_outlab=is_outlab,
            hospital_ids=_hospital_scope(current_user),
            assist_pathologist_id=assist_pathologist_id,
            include_unassigned=include_unassigned,
        )
    }


@router.get("/print-queue", response_model=MolecularPrintQueuePagination, dependencies=[Depends(CAN_READ_REPORT)])
def read_molecular_print_queue(
    page: int = 1,
    size: int = 10,
    search: Optional[str] = None,
    is_print: Optional[bool] = None,
    unprinted_first: bool = False,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Reported Molecular cases for the Print Report Queue screen.

    Must stay declared above ``/{case_id}`` for the same reason ``/count``
    does — otherwise "print-queue" is captured as a case id and 422s.
    """
    return molecular_crud.get_molecular_print_queue(
        db, page=page, size=size, search=search,
        is_print=is_print, unprinted_first=unprinted_first,
        hospital_ids=_hospital_scope(current_user),
    )


@router.post("/barcode-pdf", dependencies=[Depends(CAN_READ_REPORT)])
def generate_molecular_barcode_label_pdf(
    payload: dict,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Code 39 label sheet for the selected Molecular cases.
    payload: {"case_ids": [1, 2, 3]}

    Unlike the report footer, the label sheet is not gated on the case having a
    VN/AN — its accession-number fallback is scanned for in-lab tracking, not
    by the HIS. Same rule the Surgical/Gyne/Non-Gyne label sheets follow.
    """
    from app.services.pdf_service import generate_pdf_blob

    case_ids = payload.get("case_ids", [])
    if not case_ids:
        raise HTTPException(status_code=400, detail="case_ids is required")

    labels = molecular_crud.build_molecular_barcode_labels(
        db, case_ids, hospital_ids=_hospital_scope(current_user)
    )
    if not labels:
        raise HTTPException(status_code=404, detail="No valid Molecular cases found")

    pdf_blob = generate_pdf_blob(
        {"labels": labels},
        template_name="reports/barcode_label_template.html",
    )
    return Response(
        content=pdf_blob,
        media_type="application/pdf",
        headers={"Content-Disposition": "inline; filename=barcode_labels.pdf"},
    )


@router.get("/{case_id}", response_model=MolecularCaseResponse, dependencies=[Depends(CAN_READ_REPORT)])
def get_molecular_case(
    case_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    case = molecular_crud.get_molecular_case(db, case_id)
    if not case:
        raise HTTPException(status_code=404, detail="Molecular case not found")
    _assert_case_in_scope(case, current_user)
    # Whoever may write the result keeps it whatever other roles they hold:
    # the result editor loads from here and saves back what it was given.
    if not CAN_WRITE_REPORT.allows(current_user):
        case = _without_unreleased_result(case, current_user)
    return case


@router.patch("/{case_id}", response_model=MolecularCaseResponse, dependencies=[Depends(CAN_WRITE_REPORT)])
def update_molecular_case(case_id: int, payload: MolecularCaseUpdate, db: Session = Depends(get_db)):
    try:
        case = molecular_crud.update_molecular_case(db, case_id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not case:
        raise HTTPException(status_code=404, detail="Molecular case not found")
    return case


@router.post(
    "/{case_id}/finalize",
    response_model=MolecularCaseResponse,
    # Releases the result to the clinician: same second-factor check as the
    # other sign-outs.
    dependencies=[Depends(CAN_WRITE_REPORT), Depends(require_step_up)],
)
def finalize_molecular_case(
    case_id: int,
    payload: MolecularCaseFinalize,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        case = molecular_crud.finalize_molecular_case(
            db, case_id, reported_by_id=current_user.id, result_text=payload.result_text
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not case:
        raise HTTPException(status_code=404, detail="Molecular case not found")
    return case


@router.post("/{case_id}/cancel", response_model=MolecularCaseResponse, dependencies=[Depends(CAN_WRITE_REPORT)])
def cancel_molecular_case(
    case_id: int,
    payload: MolecularCaseCancel,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    case = molecular_crud.cancel_molecular_case(
        db, case_id, reason=payload.cancel_reason, cancelled_by_id=current_user.id
    )
    if not case:
        raise HTTPException(status_code=404, detail="Molecular case not found")
    return case


# --- Out-lab PDF ---


def _guard_finalized(db: Session, case_id: int, user: User) -> None:
    """Refuse to change the attachment on a case that is already signed out.

    save_outlab_pdf deletes the previous file from disk before writing the new
    one, so replacing it on a reported case destroys the result that was signed
    out, with nothing to recover from. Anyone may attach the PDF while the case
    is open; once it has been finalized or cancelled, only the roles that could
    have signed it out may touch it — they are the ones who can answer for the
    change, and a lab that receives a corrected report still has a way to put
    it on file.
    """
    case = molecular_crud.get_molecular_case(db, case_id)
    if not case:
        raise HTTPException(status_code=404, detail="Molecular case not found")
    if case.get("status") != "reported" and not case.get("is_cancelled"):
        return
    if not set(CAN_WRITE_REPORT.allowed_roles).intersection(user.roles or []):
        raise HTTPException(
            status_code=403,
            detail=(
                "This case has already been signed out. A pathologist has to "
                "change the out-lab result PDF now."
            ),
        )


def _is_released(case: dict) -> bool:
    """Signed out, and not cancelled since. Cancelling a reported case is how a
    result is taken back, so it stops being readable on the referring side."""
    return case.get("status") == "reported" and not case.get("is_cancelled")


def _assert_result_released(case: dict, current_user: User) -> None:
    """The referring side only ever sees a result a pathologist has signed out.

    CAN_READ_REPORT covers everyone who may read a finished report, which is
    why both PDF endpoints sit behind it — but it says nothing about *when*.
    A Molecular case holds its result on the case row itself (no snapshot
    report table to gate on), so without this an out-lab PDF was readable the
    moment the envelope was opened, and /result-pdf rendered whatever draft
    text was in result_text.

    Mirrors gyne_cyto_case.get_outlab_test_result. Lab staff are not gated —
    previewing before sign-out is how the result gets reviewed.
    """
    if _is_released(case):
        return
    if CLINICIAN_FACING_ROLES.intersection(current_user.roles or []):
        raise HTTPException(
            status_code=403, detail="This result is awaiting pathologist sign-off."
        )


def _without_unreleased_result(case: dict, current_user: User) -> dict:
    """What _assert_result_released is for the PDFs, for the JSON.

    The list is what the results portal calls, and it carried each case's
    draft result_text and the out-lab PDF's stored path, which /storage would
    serve: the referring side could read a result before sign-out without
    touching either PDF endpoint. Blanked, not left out, so the row still
    shows the case and its status. Safe for the lab's own screens: the result
    editor reloads the case through GET /{case_id}, which leaves the result
    in for anyone who may write it."""
    if _is_released(case):
        return case
    if CLINICIAN_FACING_ROLES.intersection(current_user.roles or []):
        return {**case, "result_text": None, "outlab_pdf_path": None}
    return case


@router.post("/{case_id}/outlab-pdf", dependencies=[Depends(CAN_UPLOAD_OUTLAB_RESULT)])
def upload_outlab_pdf(
    case_id: int,
    file: UploadFile = File(...),
    received_at: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _guard_finalized(db, case_id, current_user)
    case = molecular_crud.save_outlab_pdf(db, case_id, file, received_at)
    if not case:
        raise HTTPException(status_code=404, detail="Molecular case not found")
    return case


@router.get("/{case_id}/outlab-pdf", dependencies=[Depends(CAN_READ_REPORT)])
def download_outlab_pdf(
    case_id: int,
    with_barcode: bool = Query(False),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    case = molecular_crud.get_molecular_case(db, case_id)
    if not case or not case.get("outlab_pdf_path"):
        raise HTTPException(status_code=404, detail="No out-lab PDF uploaded for this case")
    _assert_case_in_scope(case, current_user)
    _assert_result_released(case, current_user)
    if not resolve_stored_file(case["outlab_pdf_path"]):
        raise HTTPException(status_code=404, detail="Out-lab PDF file missing on disk")
    # Same lab-header + patient/accession cover sheet as the Surgical/Non-Gyne
    # external-consult PDF — regenerated fresh on every request.
    # with_barcode is off by default so the on-screen archive preview stays as
    # it was; only the print queue, whose output goes to paper, asks for it.
    pdf_bytes = molecular_crud.get_outlab_pdf_with_cover(db, case_id, with_barcode=with_barcode)
    return Response(content=pdf_bytes, media_type="application/pdf")


@router.delete(
    "/{case_id}/outlab-pdf",
    response_model=MolecularCaseResponse,
    dependencies=[Depends(CAN_UPLOAD_OUTLAB_RESULT)],
)
def delete_outlab_pdf(
    case_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _guard_finalized(db, case_id, current_user)
    case = molecular_crud.clear_outlab_pdf(db, case_id)
    if not case:
        raise HTTPException(status_code=404, detail="Molecular case not found")
    return case


# --- Free-text result PDF (live-generated, no snapshot table) ---

@router.get("/{case_id}/result-pdf", dependencies=[Depends(CAN_READ_REPORT)])
def download_result_pdf(
    case_id: int,
    with_barcode: bool = Query(False),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    case = molecular_crud.get_molecular_case(db, case_id)
    if not case:
        raise HTTPException(status_code=404, detail="Molecular case not found")
    _assert_case_in_scope(case, current_user)
    _assert_result_released(case, current_user)

    pdf_bytes = molecular_crud.get_molecular_result_pdf(db, case_id, with_barcode=with_barcode)
    if pdf_bytes is None:
        raise HTTPException(status_code=404, detail="Molecular case not found")
    return Response(content=pdf_bytes, media_type="application/pdf")


@router.patch(
    "/{case_id}/print-status",
    response_model=MolecularCaseResponse,
    dependencies=[Depends(CAN_READ_REPORT)],
)
def update_molecular_print_status(
    case_id: int,
    payload: MolecularPrintStatusUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Mark a Molecular case printed / un-printed from the print queue.

    Scope-checked before the write: this is the one state change sitting behind
    CAN_READ_REPORT (as the Surgical/Gyne/Non-Gyne print-status endpoints also
    do), so the read gate alone would let a referring account flip the flag on
    another hospital's case.
    """
    existing = molecular_crud.get_molecular_case(db, case_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Molecular case not found")
    _assert_case_in_scope(existing, current_user)

    case = molecular_crud.set_molecular_print_status(db, case_id, payload.is_print)
    if not case:
        raise HTTPException(status_code=404, detail="Molecular case not found")
    return case
