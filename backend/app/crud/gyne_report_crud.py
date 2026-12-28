from fastapi import HTTPException
from sqlalchemy.orm import Session
from app.models.gyne_cyto_report import GyneCytoReport, GyneReportStatus, GyneReportSigner
from app.models.gyne_cyto_case import GyneCytologyCase
from app.models.cyto_approval_log import CytoReportAuditLog
from app.crud.gyne_qc_guard import QC_BYPASS_BLOCKED, assert_not_awaiting_qc, deny
from app.crud.gyne_cyto_report import freeze_signer_names, outstanding_signatures_detail
from app.crud.system_setting import get_master_settings
from app.crud.gyne_cyto_report import clear_signatures
from app.models.user import User
from app.schemas.report_approval import ReportApproveRequest
from app.utils.report_approval import APPROVE_ACTIONS, REJECT_ACTIONS, assert_awaiting_approval
from app.utils.release_guard import assert_not_cancelled
from app.utils.time import local_now
from app.utils.cosign_guard import assert_can_cosign
from app.utils.report_release import last_out_at


def process_gyne_report_approval(
    db: Session, report_id: int, current_user: User, req: ReportApproveRequest
):
    db_report = db.query(GyneCytoReport).filter(GyneCytoReport.id == report_id).first()
    if not db_report:
        return None

    action = req.action.upper().strip()
    now = local_now()

    # A gyne report only sits in "pending" while its case is in pending_review,
    # so approving or rejecting it here would settle the QC review without a
    # pathologist verdict — and CAN_APPROVE_GYNE_CYTO includes the
    # cytotechnologist whose screening is under review. The QC review is the
    # only way out of that state.
    db_case = (
        db.query(GyneCytologyCase).filter(GyneCytologyCase.id == db_report.case_id).first()
        if db_report.case_id is not None
        else None
    )
    assert_not_awaiting_qc(db, db_case, attempted=f"approval:{action}", user_id=current_user.id)
    if action in APPROVE_ACTIONS:
        assert_not_cancelled(db_case)
    # Approving a report that isn't pending would publish one a reviewer sent
    # back (a Disagree leaves it in draft) without the correction or a fresh
    # review.
    if action in APPROVE_ACTIONS and db_report.status != GyneReportStatus.PENDING_APPROVAL:
        deny(
            db,
            status_code=409,
            detail="Only a report pending approval can be approved.",
            action=QC_BYPASS_BLOCKED,
            case_id=db_report.case_id,
            user_id=current_user.id,
            attempted=f"approval:{action}",
            report_status=getattr(db_report.status, "value", db_report.status),
        )
    assert_awaiting_approval(db_report, action)

    # Note: GyneCytoReport doesn't currently have a separate Log table like Surgical.
    # We could add one, but for now we'll just update the status.
    # If the user wants audit logs for Gyne, we should create a GyneReportApprovalLog table.

    if action in APPROVE_ACTIONS:
        settings = get_master_settings(db)
        if settings and settings.require_all_gyne_sign:
            pending = (
                db.query(GyneReportSigner)
                .filter(
                    GyneReportSigner.report_id == report_id,
                    GyneReportSigner.signed_at.is_(None),
                    GyneReportSigner.user_id != current_user.id,
                )
                .all()
            )
            if pending:
                raise HTTPException(
                    status_code=409,
                    detail=outstanding_signatures_detail(
                        db, [{"user_id": s.user_id, "role": s.role} for s in pending]
                    ),
                )

        db_report.status = GyneReportStatus.PUBLISHED
        db_report.approved_at = now
        db_report.published_at = now
        db_report.pathologist_name = current_user.report_name or current_user.full_name
        
        # 🚩 Save Agreement Logic
        signer = db.query(GyneReportSigner).filter(
            GyneReportSigner.report_id == report_id,
            GyneReportSigner.user_id == current_user.id
        ).first()

        if not signer:
            # Create if not exists (Auto-assign signer if approver wasn't in the list).
            # Role must reflect the approver's actual position, not always "primary" —
            # cytotechnologists are allowed to approve/sign out on their own (see
            # CAN_APPROVE_GYNE_CYTO), and the report template labels role=="primary"
            # as "Pathologist", so mislabeling here would misrepresent who signed.
            approver_roles = current_user.roles or []
            if "pathologist" in approver_roles or "senior_pathologist" in approver_roles:
                signer_role = "primary"
            elif "cytotechnologist" in approver_roles:
                signer_role = "cytotechnologist"
            else:
                signer_role = "primary"
            signer = GyneReportSigner(
                report_id=report_id,
                user_id=current_user.id,
                role=signer_role,
                assigned_at=now
            )
            db.add(signer)
        
        signer.signed_at = now
        signer.agreement = req.agreement
        signer.agreement_note = req.agreement_note
        freeze_signer_names(db, db_report)

        if db_report.case_id is not None:
            db_case = db.query(GyneCytologyCase).filter(GyneCytologyCase.id == db_report.case_id).first()
            if db_case:
                db_case.status = "published"
                db_case.report_at = now

    elif action in REJECT_ACTIONS:
        db_report.status = GyneReportStatus.DRAFT

        if db_report.case_id is not None:
            clear_signatures(db, db_report.case_id)
            db_case = db.query(GyneCytologyCase).filter(GyneCytologyCase.id == db_report.case_id).first()
            if db_case and not db_case.is_cancelled:
                db_case.status = "screened"  # Back to screened state for correction
                db_case.is_reported = False
                db_case.report_at = last_out_at(db, db_case)

    else:
        raise HTTPException(status_code=400, detail=f"Unknown action: {action}")

    log = CytoReportAuditLog(
        report_type="gyne",
        report_id=report_id,
        approver_id=current_user.id,
        approver_name=current_user.report_name or current_user.full_name,
        action=action,
        comment=req.comment,
    )
    db.add(log)
    db.commit()
    db.refresh(db_report)
    return db_report


def process_gyne_cosign(
    db: Session, report_id: int, current_user: User, req: ReportApproveRequest
):
    """Co-signer records signature + opinion without changing report status."""
    signer = (
        db.query(GyneReportSigner)
        .filter(
            GyneReportSigner.report_id == report_id,
            GyneReportSigner.user_id == current_user.id,
            GyneReportSigner.role != "primary",
        )
        .order_by(GyneReportSigner.signed_at.isnot(None), GyneReportSigner.id)
        .first()
    )
    if not signer:
        raise HTTPException(status_code=403, detail="You are not a co-signer on this report.")
    assert_can_cosign(signer.report, signer)

    now = local_now()
    signer.signed_at = now
    signer.agreement = req.agreement
    signer.agreement_note = req.agreement_note

    log = CytoReportAuditLog(
        report_type="gyne",
        report_id=report_id,
        approver_id=current_user.id,
        approver_name=current_user.report_name or current_user.full_name,
        action="COSIGNED",
        comment=req.comment,
    )
    db.add(log)
    db.commit()
    db_report = db.query(GyneCytoReport).filter(GyneCytoReport.id == report_id).first()
    db.refresh(db_report)
    return db_report


def add_gyne_signer(
    db: Session, report_id: int, user_id: int, role: str, consult_note: str | None, current_user: User
):
    """Add a co-signer to a gyne report in pending_approval state."""
    report = db.query(GyneCytoReport).filter(GyneCytoReport.id == report_id).first()
    if not report:
        raise HTTPException(status_code=404, detail="Report not found.")
    if report.status != GyneReportStatus.PENDING_APPROVAL:
        raise HTTPException(status_code=400, detail="Report is not pending approval.")

    is_primary = (
        db.query(GyneReportSigner)
        .filter(
            GyneReportSigner.report_id == report_id,
            GyneReportSigner.user_id == current_user.id,
            GyneReportSigner.role == "primary",
        )
        .first()
    )
    if not is_primary:
        raise HTTPException(status_code=403, detail="Only the primary signer can add co-signers.")

    existing = (
        db.query(GyneReportSigner)
        .filter(GyneReportSigner.report_id == report_id, GyneReportSigner.user_id == user_id)
        .first()
    )
    if existing:
        raise HTTPException(status_code=400, detail="User is already a signer.")

    signer = GyneReportSigner(
        report_id=report_id,
        user_id=user_id,
        role=role,
        consult_note=consult_note,
        assigned_at=local_now(),
    )
    db.add(signer)
    db.commit()
    db.refresh(report)
    return report
