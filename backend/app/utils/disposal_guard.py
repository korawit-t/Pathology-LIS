"""Blocks, slides and specimens are thrown away only when nobody needs them.

Specimen disposal checks this when its checklist is made. Blocks and slides
had no check at all: the only copy of a patient's tissue could be marked
disposed while the case was still being diagnosed.

How long a block or slide must be kept after the report is the lab's policy.
The system has no setting for it (only for specimens), so it is not checked
here.
"""

from typing import Iterable

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.utils.report_release import not_out_yet


def assert_no_pending_case(cases: Iterable) -> None:
    """400 while a case is marked Pending. Gyne cases have no such mark."""
    pending = sorted({c.accession_no or str(c.id) for c in cases if getattr(c, "is_pending", False)})
    if pending:
        raise HTTPException(
            status_code=400,
            detail=f"เคสยังค้าง Pending อยู่ จึงยังทำลายไม่ได้: {', '.join(pending)}",
        )


def assert_cases_done(db: Session, cases: Iterable) -> None:
    """400 unless every case has its result out and is not Pending.

    A cancelled case will never be reported, so it doesn't wait for one."""
    cases = [c for c in cases if c is not None and not c.is_cancelled]
    not_out = not_out_yet(db, cases)
    waiting = sorted({c.accession_no or str(c.id) for c in cases if (type(c), c.id) in not_out})
    if waiting:
        raise HTTPException(
            status_code=400,
            detail=f"เคสยังไม่ได้รายงานผล จึงยังทำลายไม่ได้: {', '.join(waiting)}",
        )
    assert_no_pending_case(cases)
