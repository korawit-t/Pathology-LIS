"""Keeps a gyne / non-gyne diagnosis the way it was signed.

The screens lock the form once a case is signed out, but ``PUT`` on the
diagnosis wrote whatever it was sent, from a tab left open or a direct call.
The published PDF is a snapshot and did not change, while the case page, the
patient history, the statistics and the next revision all read the live row.
For a gyne case under QC review it was worse: the reviewer read the edited text
on screen, and Agree published the text from before the edit.

Correcting a signed result is a revision (gyne) or an addendum (non-gyne), which
keeps what it replaces.
"""

import html
import re
from typing import Any

from fastapi import HTTPException

from app.enums.case_states import is_content_locked

# Not the wording of the result: a second sign-off changes these and nothing else.
_SIGNATURE_FIELDS = frozenset({"signers", "status"})


def is_closed(case, case_type: str) -> bool:
    """Signed out, cancelled, or waiting for a review or an approval."""
    return case is not None and (bool(case.is_cancelled) or is_content_locked(case.status, case_type))


def _consult_result_waiting(case) -> bool:
    """A signed-out case whose outside consult has come back. The pathologist
    signs it out once more to attach that result, without a revision, and the
    screen saves the signatures as it does."""
    return bool(
        case.status == "published"
        and case.is_out_lab_consult
        and case.consult_status == "processing"
        and case.consult_pdf_path
    )


def _comparable(field: str, value: Any) -> Any:
    if field == "signers":
        return sorted(
            (s.get("user_id"), s.get("role") or "primary", bool(s.get("signed_at")))
            for s in value or []
        )
    if isinstance(value, str):
        # The words, not the markup: the editor may re-wrap text nobody touched.
        return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", value)).split())
    return "" if value is None else value


def split_update_of_closed_case(case, row, update: dict) -> tuple[dict, bool]:
    """``(what may still be written, whether anything else was asked for)``.

    Sending back what is already on record asks for nothing, so a screen that
    saves the whole form before a preview keeps working.
    """
    changed = {f for f, v in update.items() if _comparable(f, v) != _comparable(f, getattr(row, f))}
    allowed = changed & _SIGNATURE_FIELDS if _consult_result_waiting(case) else set()
    # Signing out only ever marks an entry signed; "draft" would take back a
    # result that is already out.
    if update.get("status") != "signed":
        allowed = allowed - {"status"}
    return {f: update[f] for f in allowed}, bool(changed - allowed)


def closed_case_error(case, how_to_correct: str) -> HTTPException:
    """423, like the other content locks (see app/utils/case_lock.py)."""
    if case.is_cancelled or case.status == "cancelled":
        why = "has been cancelled"
    elif case.status == "published":
        why = "has been signed out"
    else:
        why = "is awaiting approval"
    return HTTPException(
        status_code=423,
        detail=f"Case {case.accession_no or case.id} {why}, so its diagnosis cannot be changed. {how_to_correct}".strip(),
    )
