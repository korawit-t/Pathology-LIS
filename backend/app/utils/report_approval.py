"""Rules shared by the three report approvals (surgical, gyne, non-gyne)."""

from typing import Final

from fastapi import HTTPException

APPROVE_ACTIONS: Final = frozenset({"APPROVE", "APPROVED"})
# The approval pages send REJECTED; only REJECT was accepted, so their Reject
# button always answered 400.
REJECT_ACTIONS: Final = frozenset({"REJECT", "REJECTED", "REQUEST_CHANGES"})


def assert_awaiting_approval(report, action: str) -> None:
    """Only a report pending approval can be approved or sent back.

    Without this an approval published a draft a reviewer had sent back, or a
    cancelled report, and sending back a published one took a result the
    clinician may already have acted on out of view with no revision made.
    Correcting a published report goes through a revision. An action nobody
    recognises is left for the caller's own 400.
    """
    if action not in APPROVE_ACTIONS | REJECT_ACTIONS:
        return
    status = getattr(report.status, "value", report.status)
    if status != "pending":
        raise HTTPException(
            status_code=409,
            detail=f"Only a report pending approval can be approved or sent back (status: {status}).",
        )
