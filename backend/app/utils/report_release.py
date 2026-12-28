"""When a case's reports went out.

``case.report_at`` can't tell: it is stamped when the report is signed, before
an approver or a QC reviewer has let it out, and again by every addendum. The
reports themselves know. A case with no report in the system (its result came
from somewhere else) has only its ``report_at``.
"""

from datetime import datetime
from typing import Iterable, Optional, Set

from sqlalchemy import case as sql_case, func
from sqlalchemy.orm import Query, Session

from app.models.gyne_cyto_case import GyneCytologyCase
from app.models.gyne_cyto_report import GyneCytoReport
from app.models.nongyne_cyto_case import NongyneCytologyCase
from app.models.nongyne_cyto_report import NongyneCytoReport
from app.models.surgical_case import SurgicalCase
from app.models.surgical_report import SurgicalReport

_REPORT_MODEL = {
    SurgicalCase: SurgicalReport,
    GyneCytologyCase: GyneCytoReport,
    NongyneCytologyCase: NongyneCytoReport,
}


def _went_out_at(report):
    """published_at, or the nearest there is on a report from before it was stamped."""
    return func.coalesce(report.published_at, report.approved_at, report.reported_at, report.created_at)


def not_out_yet(db: Session, cases: Iterable) -> Set[tuple]:
    """(case model, id) of every case whose result is not out: never signed, or
    its reports are all waiting for approval or QC, or sent back."""
    waiting = set()
    for case_model, report in _REPORT_MODEL.items():
        of_kind = {case.id: case for case in cases if type(case) is case_model}
        if not of_kind:
            continue
        published = dict(
            db.query(report.case_id, func.bool_or(report.status == "published"))
            .filter(report.case_id.in_(of_kind))
            .group_by(report.case_id)
        )
        waiting.update(
            (case_model, case_id)
            for case_id, case in of_kind.items()
            if not published.get(case_id, case.report_at is not None)
        )
    return waiting


def last_out_at(db: Session, case) -> Optional[datetime]:
    """When the newest report that is out went out; None if none is. For
    ``report_at`` when a signed report is sent back."""
    report = _REPORT_MODEL[type(case)]
    db.flush()  # the status just changed (sessions don't autoflush)
    return (
        db.query(func.max(_went_out_at(report)))
        .filter(report.case_id == case.id, report.status == "published")
        .scalar()
    )


def add_first_out_at(query: Query, case_model) -> Query:
    """The query with a ``first_out_at`` column: when the case's first report
    went out (NULL if none did). Turnaround ends there; an addendum months
    later is not a late report."""
    report = _REPORT_MODEL[case_model]
    reports = (
        query.session.query(
            report.case_id.label("case_id"),
            func.min(_went_out_at(report)).filter(report.status == "published").label("first_out_at"),
        )
        .filter(report.case_id.isnot(None))
        .group_by(report.case_id)
        .subquery()
    )
    first_out_at = sql_case(
        (reports.c.case_id.is_(None), case_model.report_at), else_=reports.c.first_out_at
    )
    return query.outerjoin(reports, reports.c.case_id == case_model.id).add_columns(
        first_out_at.label("first_out_at")
    )
