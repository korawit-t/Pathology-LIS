from sqlalchemy import event, inspect, select
from sqlalchemy.orm import Session
from app.context import current_user_id, current_ip

# Only track these models — add more as needed
TRACKED_MODELS = {
    "SurgicalCase",
    "GyneCytologyCase",
    "NongyneCytologyCase",
    "SurgicalSpecimen",
    "SurgicalDiagnosis",
    "SurgicalBlockStain",
    "IHCResult",
    "IHCResultExtraValue",
    "NongyneIHCResult",
    "SurgicalStainRun",
    "GyneDiagnosis",
    "GyneCytoDiagnosis",
    "NongyneDiagnosis",
    "NongyneCytoDiagnosis",
    # Holds its own result, with no report rows or versions behind it: the
    # audit row is the only record of what a result said before it changed.
    "MolecularCase",
    "User",
    # Identity (name, CID, birth date): a wrong edit puts results on the wrong
    # person, and the row itself keeps no history.
    "Patient",
    # Slides and blocks handed out of the lab. Cancelling a release deletes
    # its row, so this is what is left of it.
    "SlideBlockRelease",
    # Where a slide is filed; an edited batch keeps no history of its own.
    "SlideStorageRun",
    "SlideStorageDetail",
    # What the server enforces (QC, approval, signatures, MFA) and where
    # results and patient text are sent.
    "SystemSetting",
    "NotificationChannel",
    "NotificationRule",
    "ScheduledNotificationRule",
    "LlmProfile",
}

# Large free-text report fields. Left out of CREATE/DELETE snapshots for size,
# and out of UPDATE diffs while the work is a draft (the surgical form
# auto-saves). Once it has been signed out an edit is recorded in full, old
# text and new: see _text_is_signed_out.
TEXT_COLUMNS = {
    "gross_description",
    "microscopic_description",
    "final_diagnosis",
    "diagnosis",
    "comment",
    "revision_reason",
    "gross_note",
    "clinical_info",
}

# Credentials whose change matters (a notification channel now pointing at
# another group) but whose value must not be readable in the log: an UPDATE
# says that they changed, nothing more.
REDACTED_COLUMNS = {"credentials"}
REDACTED = "(hidden)"

# Columns that are never in an entry.
EXCLUDE_COLUMNS = {
    # credentials — never log
    "password_hash",
    "hashed_password",
    "refresh_token",
    # internal timestamps that add noise
    "updated_at",
    "printed_at",
}


def _snapshot(obj) -> dict:
    """Return a JSON-serialisable dict of all mapped column values."""
    state = inspect(obj)
    result = {}
    for col in state.mapper.column_attrs:
        if col.key in EXCLUDE_COLUMNS or col.key in TEXT_COLUMNS or col.key in REDACTED_COLUMNS:
            continue
        val = getattr(obj, col.key, None)
        # Convert non-serialisable types
        if hasattr(val, "isoformat"):
            val = val.isoformat()
        result[col.key] = val
    return result


def _text_is_signed_out(session, obj) -> bool:
    """Whether the report text held by `obj` has gone out on a sign-out, so a
    change to it must be on record.

    A surgical diagnosis row says so itself (a later round's draft is its own
    row). A non-gyne diagnosis and a specimen don't: there it is whether the
    case has a report past draft.
    """
    cls = type(obj).__name__
    if cls == "SurgicalDiagnosis":
        before = inspect(obj).attrs.status.load_history().deleted or ()
        return "signed" in (obj.status, *before)
    if cls == "SurgicalSpecimen":
        from app.models.surgical_report import SurgicalReport as report
    elif cls == "NongyneDiagnosis":
        from app.models.nongyne_cyto_report import NongyneCytoReport as report
    else:
        return True
    return (
        session.connection()
        .execute(
            select(report.id)
            .where(report.case_id == obj.case_id, report.status.notin_(["draft", "cancelled"]))
            .limit(1)
        )
        .first()
        is not None
    )


def _hospital_grants(obj) -> tuple[list[int], list[int]]:
    """(before, after) hospital ids of a User: whose reports an outside
    account can read. A relationship, so the column diff never sees it."""
    hist = inspect(obj).attrs.hospitals.load_history()
    kept = [h.id for h in hist.unchanged or ()]
    before = sorted(kept + [h.id for h in hist.deleted or ()])
    after = sorted(kept + [h.id for h in hist.added or ()])
    return before, after


def _changed_columns(obj, session) -> tuple[dict, dict]:
    """Return (old_values, new_values) dicts for columns that changed."""
    old, new = {}, {}
    state = inspect(obj)
    column_keys = {col.key for col in state.mapper.column_attrs}
    text_recorded = None
    for attr in state.attrs:
        # Only plain columns are diffed here — relationships hold ORM objects
        # that aren't JSON-serialisable and aren't meaningful as a raw
        # before/after value (User.hospitals is added as ids by the listener).
        if attr.key not in column_keys or attr.key in EXCLUDE_COLUMNS:
            continue
        hist = attr.load_history()
        if not hist.has_changes():
            continue
        if attr.key in TEXT_COLUMNS:
            if text_recorded is None:
                text_recorded = _text_is_signed_out(session, obj)
            if not text_recorded:
                continue
        old_val = hist.deleted[0] if hist.deleted else None
        new_val = hist.added[0] if hist.added else None
        if old_val != new_val:
            if attr.key in REDACTED_COLUMNS:
                old_val, new_val = REDACTED, f"{REDACTED} changed"
            if hasattr(old_val, "isoformat"):
                old_val = old_val.isoformat()
            if hasattr(new_val, "isoformat"):
                new_val = new_val.isoformat()
            old[attr.key] = old_val
            new[attr.key] = new_val
    return old, new


def _created_values(obj) -> dict:
    values = _snapshot(obj)
    if type(obj).__name__ == "User":
        values["hospital_ids"] = _hospital_grants(obj)[1]
    return values


def log_gross_text_edits(session, case_id: int, gross_by_specimen: dict) -> None:
    """Record gross text about to be written with Query.update(), which never
    reaches the listener below. Same rule as there: only once the case has
    been signed out, and only where the text really changes."""
    from app.models.audit_log import AuditLog
    from app.models.surgical_specimen import SurgicalSpecimen

    texts = {int(specimen_id): text for specimen_id, text in gross_by_specimen.items()}
    specimens = (
        session.query(SurgicalSpecimen)
        .filter(SurgicalSpecimen.id.in_(texts), SurgicalSpecimen.case_id == case_id)
        .all()
    )
    changed = [s for s in specimens if (s.gross_description or "") != (texts[s.id] or "")]
    if not changed or not _text_is_signed_out(session, changed[0]):
        return
    session.add_all(
        AuditLog(
            user_id=current_user_id.get(),
            action="UPDATE",
            resource_type="SurgicalSpecimen",
            resource_id=s.id,
            old_values={"gross_description": s.gross_description},
            new_values={"gross_description": texts[s.id]},
            ip_address=current_ip.get(),
        )
        for s in changed
    )


def register_audit_listeners():
    from app.models.audit_log import AuditLog

    @event.listens_for(Session, "after_flush")
    def _after_flush(session, flush_context):
        uid = current_user_id.get()
        ip = current_ip.get()
        entries = []

        for obj in list(session.new):
            cls = type(obj).__name__
            if cls not in TRACKED_MODELS:
                continue
            entries.append(AuditLog(
                user_id=uid,
                action="CREATE",
                resource_type=cls,
                resource_id=getattr(obj, "id", None),
                new_values=_created_values(obj),
                ip_address=ip,
            ))

        for obj in list(session.dirty):
            cls = type(obj).__name__
            if cls not in TRACKED_MODELS:
                continue
            old_vals, new_vals = _changed_columns(obj, session)
            if cls == "User":
                before, after = _hospital_grants(obj)
                if before != after:
                    old_vals["hospital_ids"], new_vals["hospital_ids"] = before, after
            if old_vals:
                entries.append(AuditLog(
                    user_id=uid,
                    action="UPDATE",
                    resource_type=cls,
                    resource_id=getattr(obj, "id", None),
                    old_values=old_vals,
                    new_values=new_vals,
                    ip_address=ip,
                ))

        for obj in list(session.deleted):
            cls = type(obj).__name__
            if cls not in TRACKED_MODELS:
                continue
            entries.append(AuditLog(
                user_id=uid,
                action="DELETE",
                resource_type=cls,
                resource_id=getattr(obj, "id", None),
                old_values=_snapshot(obj),
                ip_address=ip,
            ))

        for entry in entries:
            session.add(entry)
