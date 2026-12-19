"""What editing a case may not do.

``PATCH /surgical-cases/{id}``, ``/gyne-cytology/{id}`` and
``/nongyne-cytology/{id}`` are open to every lab role, because registration
corrects a name there and grossing records its work there. They also used to
write whatever status they were sent, so any of those accounts could mark a
case signed out with no report behind it, cancel one without
``CAN_CANCEL_CASE``, or move a signed case back, which lifts the image lock in
``app/utils/case_lock.py``.

A status now moves only through the action that owns it (a run, a sign-out, a
cancel). The exception is grossing: its screen saves the case itself, and that
is what moves it through the stages before processing.

The flags that follow from those actions (``is_reported``, ``is_processed``,
``discard_status``...) are simply not in the Update schemas.
"""

from typing import Final

from fastapi import HTTPException

from app.enums.case_states import SURGICAL_SPINE

# Everything up to the moment a case leaves the grossing bench.
GROSSING_STATUSES: Final = frozenset(
    SURGICAL_SPINE[: SURGICAL_SPINE.index("grossed") + 1]
)


def take_status(
    case, update_data: dict, *, may_move_within: frozenset[str] = frozenset()
) -> None:
    """Drop ``status`` from a PATCH payload (in place), refusing a change.

    Re-sending the current value is fine: edit forms submit the record they
    loaded. ``may_move_within`` names statuses the caller may move the case
    between; the status then stays in the payload for the caller to write.
    """
    new_status = update_data.pop("status", None)
    if new_status is None or new_status == case.status:
        return
    if case.status in may_move_within and new_status in may_move_within:
        update_data["status"] = new_status
        return
    raise HTTPException(
        status_code=409,
        detail=(
            f"Case status is '{case.status}' and cannot be changed to "
            f"'{new_status}' by editing the case. Reload the case and try again."
        ),
    )
