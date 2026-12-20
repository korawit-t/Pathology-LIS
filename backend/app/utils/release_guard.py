"""A cancelled case never gets a result out.

Cancelling sets ``is_cancelled`` and the status, but nothing on the sign-out
side looked at either: a cancelled case could still be signed out, published or
approved, which also put its status back to signed out / published while it
stayed flagged as cancelled. Every step that releases a result calls
``assert_not_cancelled`` first.

423, like the other "the state of the case does not allow this" refusals
(:mod:`app.utils.case_lock`, :mod:`app.utils.consult_lock`).
"""

from fastapi import HTTPException


def assert_not_cancelled(case) -> None:
    """423 when ``case`` (surgical, gyne, non-gyne or molecular) is cancelled.

    A missing case passes, so the caller's own 404 answers for it."""
    if case is None:
        return
    if case.is_cancelled or case.status == "cancelled":
        raise HTTPException(
            status_code=423,
            detail=(
                f"Case {case.accession_no or case.id} has been cancelled. "
                "A cancelled case cannot be signed out or published."
            ),
        )
