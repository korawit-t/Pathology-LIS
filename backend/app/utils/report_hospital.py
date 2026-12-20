"""Which hospital a report belongs to: the case's, as it stands now.

A report row copies the case's hospital when it is issued. When the front desk
corrects the hospital of a signed-out case afterwards, that copy keeps the old
one, so a check on it let the hospital that was entered by mistake go on
opening the patient's PDF while the right one was refused. The archive list
reads the case; everything that opens or counts a report must agree with it.

What the report prints is still the copy made at issue; correcting the hospital
name on the document takes a revised report.
"""

from typing import Iterable, Optional

from sqlalchemy import and_, or_


def report_hospital_id(report) -> Optional[int]:
    """For ``assert_hospital_scoped_access``. Only a report without a case
    falls back to its own copy."""
    if report.case is not None:
        return report.case.hospital_id
    return report.hospital_id


def report_in_hospitals(report_model, hospital_ids: Iterable[int]):
    """The same rule as a filter on a query over ``report_model``."""
    hospital_ids = list(hospital_ids)
    case_model = report_model.case.property.mapper.class_
    return or_(
        report_model.case.has(case_model.hospital_id.in_(hospital_ids)),
        and_(
            report_model.case_id.is_(None),
            report_model.hospital_id.in_(hospital_ids),
        ),
    )
