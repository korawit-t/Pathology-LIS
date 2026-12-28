"""What an account that sees only released results gets of a report.

sees_only_released_results covers the front desk (register) and the referring
side. The portal routes already return their own narrow shapes. The lab's case
and report routes, which the front desk can also call, serialize the full
models. Those carry every report of a case, signed out or not, and the
co-signers' notes to each other. released_view trims both from a response
before it is sent.
"""
from typing import Any

from pydantic import BaseModel, TypeAdapter

from app.dependencies.auth import RoleChecker, sees_only_released_results
from app.schemas.surgical_case import SurgicalCaseResponse

# Written between pathologists while a report is being signed: why a co-signer
# was asked, and whether they agreed. Not part of the report that goes out.
SIGNER_NOTE_FIELDS = ("consult_note", "agreement", "agreement_note")


def _trim(value: Any) -> None:
    if isinstance(value, list):
        for item in value:
            _trim(item)
        return
    if not isinstance(value, BaseModel):
        return
    if isinstance(value, SurgicalCaseResponse):
        value.reports = [r for r in value.reports if r.status == "published"]
    for name in type(value).model_fields:
        if name in SIGNER_NOTE_FIELDS:
            setattr(value, name, None)
        else:
            _trim(getattr(value, name))


def released_view(current_user, data: Any, response_type: Any, read_role: RoleChecker | None = None) -> Any:
    """`data` as `response_type` (the route's response_model), trimmed for an
    account that sees only released results. Returned unchanged for anyone
    else. `read_role` is the route's role gate, if it has one."""
    if not sees_only_released_results(current_user, read_role):
        return data
    if isinstance(response_type, type) and issubclass(response_type, BaseModel):
        out = response_type.model_validate(data, from_attributes=True)
    else:
        out = TypeAdapter(response_type).validate_python(data, from_attributes=True)
    _trim(out)
    return out
