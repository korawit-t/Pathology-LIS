"""HIS file inbox (HIS_TYPE=file): the record of which order files were read,
the orders read from them, and the search behind the HIS button.

Written to by app/his_inbox/scanner.py from the background loop; searched by
app/his_adapters/file_inbox.py.
"""
from datetime import datetime
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.his_inbox import HisInboxFile, HisInboxOrder

# HisPatientResult fields an order row keeps (age is worked out when searched).
ORDER_FIELDS = (
    "lab_order_number", "hn", "an", "vn", "pname", "fname", "lname", "gender",
    "gender_code", "birthday", "cid", "nationality", "doctor", "department",
    "ward", "form_name", "pttype",
)


class FileRecord(NamedTuple):
    mtime_ns: int
    size: int
    status: str
    parser_version: Optional[str]


def get_file_index(db: Session) -> Dict[str, FileRecord]:
    """What is known of every file read so far, by file name."""
    rows = db.query(
        HisInboxFile.filename,
        HisInboxFile.mtime_ns,
        HisInboxFile.size,
        HisInboxFile.status,
        HisInboxFile.parser_version,
    ).all()
    return {row[0]: FileRecord(*row[1:]) for row in rows}


def get_file(db: Session, filename: str) -> Optional[HisInboxFile]:
    return db.query(HisInboxFile).filter(HisInboxFile.filename == filename).first()


def save_file_read(
    db: Session,
    *,
    filename: str,
    size: int,
    mtime_ns: int,
    mtime: datetime,
    content_sha256: Optional[str],
    parser_version: Optional[str],
    orders: Sequence[Tuple[int, dict]],
    errors: Sequence[str],
    now: datetime,
) -> HisInboxFile:
    """Record one read of `filename`, replacing whatever orders an earlier
    version of it gave. `orders` are (line number, HisPatientResult fields).
    The order date stays the time the HIS wrote the file's first version.
    Commits."""
    file = get_file(db, filename)
    if file is None:
        file = HisInboxFile(filename=filename, first_mtime=mtime, first_seen_at=now)
        db.add(file)
    else:
        file.orders.clear()  # delete-orphan: the old version's orders go

    file.size = size
    file.mtime_ns = mtime_ns
    file.content_sha256 = content_sha256
    file.parser_version = parser_version
    file.last_read_at = now
    for line_no, fields in orders:
        file.orders.append(
            HisInboxOrder(
                line_no=line_no,
                order_date=file.first_mtime,
                **{k: fields.get(k) for k in ORDER_FIELDS},
            )
        )

    if errors:
        file.status = "partial" if orders else "error"
        file.error_message = "\n".join(errors)
    else:
        file.status = "ok"
        file.error_message = None

    db.commit()
    return file


def mark_file_unchanged(db: Session, file: HisInboxFile, *, size: int, mtime_ns: int) -> None:
    """The HIS rewrote a file with the same content: remember the new mtime
    so it isn't read again, and keep its orders as they are. Commits."""
    file.size = size
    file.mtime_ns = mtime_ns
    db.commit()


def search_orders(
    db: Session,
    *,
    hn: Optional[str] = None,
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
    form_names: Optional[List[str]] = None,
) -> List[HisInboxOrder]:
    """Orders for an HN and/or written in [start, end), oldest first, the way
    HOSxP's search orders them. `form_names` None or empty = any lab name."""
    q = db.query(HisInboxOrder)
    if hn:
        q = q.filter(HisInboxOrder.hn == hn)
    if start is not None:
        q = q.filter(HisInboxOrder.order_date >= start)
    if end is not None:
        q = q.filter(HisInboxOrder.order_date < end)
    if form_names:
        q = q.filter(HisInboxOrder.form_name.in_(form_names))
    return q.order_by(HisInboxOrder.order_date, HisInboxOrder.hn, HisInboxOrder.id).all()


def purge_expired(db: Session, cutoff: datetime) -> int:
    """Delete every file the HIS wrote before `cutoff`, and with it (by the
    foreign key's ON DELETE CASCADE) its orders. Commits. Returns the number
    of files deleted."""
    deleted = (
        db.query(HisInboxFile)
        .filter(HisInboxFile.first_mtime < cutoff)
        .delete(synchronize_session=False)
    )
    db.commit()
    return deleted


def latest_file_time(db: Session) -> Optional[datetime]:
    """When the HIS wrote the newest order file the LIS has seen."""
    return db.query(func.max(HisInboxFile.first_mtime)).scalar()
