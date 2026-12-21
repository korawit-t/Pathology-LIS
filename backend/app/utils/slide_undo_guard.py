"""When a surgical slide's record may still be taken back.

Deleting a stain order, or the run that recorded the staining, rewrites what
happened to a piece of glass. That is for undoing a mistake just made: once the
slide has been read, reported, sent to the pathologist or filed away, its
history is part of the case and stays.
"""
from typing import Iterable, List, Optional

from sqlalchemy.orm import Session

from app.enums.case_states import SURGICAL_CONTENT_LOCKED, surgical_past
from app.models.slide_storage import SlideStorageDetail
from app.models.surgical_block_stain import (
    SurgicalBlockStain,
    SurgicalOutlabRunDetail,
    SurgicalStainRunDetail,
)


def _slide_name(stain: SurgicalBlockStain) -> str:
    return " ".join(filter(None, [stain.accession_no, stain.block_code, stain.test_name])) or "A slide"


def _filed_ids(db: Session, stain_ids: Iterable[int]) -> set:
    """Slides with a storage record, the disposed ones included."""
    ids = list(stain_ids)
    if not ids:
        return set()
    return {
        row[0]
        for row in db.query(SlideStorageDetail.stain_id).filter(SlideStorageDetail.stain_id.in_(ids))
    }


def stain_order_delete_refusal(db: Session, stain: SurgicalBlockStain) -> Optional[str]:
    """Why a stain order may no longer be deleted, or None if it still may.
    Same rule as the non-gyne one (nongyne_cyto_stain.delete_pending_stain):
    only an order nobody has started on. The run, storage and report checks
    are there because PUT can set a slide's status back to pending."""
    name = stain.test_name or "This slide"
    if stain.status != "pending":
        return f"{name} is already {stain.status}; only a pending order can be removed."
    if stain.reported_at is not None:
        return f"{name} has already been reported; it can't be removed."
    in_run = (
        db.query(SurgicalStainRunDetail.id).filter(SurgicalStainRunDetail.stain_id == stain.id).first()
        or db.query(SurgicalOutlabRunDetail.id).filter(SurgicalOutlabRunDetail.stain_id == stain.id).first()
    )
    if in_run:
        return f"{name} is already in a stain or outlab run; it can't be removed."
    if _filed_ids(db, [stain.id]):
        return f"{name} has a slide storage record; it can't be removed."
    return None


def staining_run_delete_refusal(db: Session, stains: List[SurgicalBlockStain]) -> Optional[str]:
    """Why a staining run may no longer be deleted (its slides would go back
    to pending), or None if it still may."""
    filed = _filed_ids(db, [s.id for s in stains])

    def reason(stain: SurgicalBlockStain) -> Optional[str]:
        case = stain.block.specimen.case if stain.block and stain.block.specimen else None
        status = case.status if case else None
        if status in SURGICAL_CONTENT_LOCKED:
            return f"the case is {status}"
        if stain.reported_at is not None or stain.status == "completed":
            return "the slide has already been read"
        if stain.id in filed:
            return "the slide is filed in slide storage"
        # The routine H&E set is what gets dispatched. A special stain is
        # ordered after that, so there a later case status says nothing.
        if stain.test and stain.test.system_code == "HE_ROUTINE" and surgical_past(status, "stained"):
            return "the case's slides were already sent to the pathologist"
        return None

    blocked = [(s, why) for s in stains if (why := reason(s))]
    if not blocked:
        return None
    stain, why = blocked[0]
    more = f" (and {len(blocked) - 1} more slide(s))" if len(blocked) > 1 else ""
    return f"This run can't be deleted: {_slide_name(stain)} — {why}{more}."


def outlab_run_delete_refusal(details: List[SurgicalOutlabRunDetail]) -> Optional[str]:
    """Why an outlab run may no longer be cancelled, or None if it still may."""
    if any(d.received_at is not None for d in details):
        return "This outlab run can't be deleted: slides from it have already been received."
    if any(d.is_hosxp_keyed for d in details):
        return "This outlab run can't be deleted: items in it are already marked as keyed into the HIS."
    return None
