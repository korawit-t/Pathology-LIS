"""
One check of the HIS's folder: read the order files that are new or that the
HIS has rewritten, and save their orders.

Runs in a worker thread (see worker.py): listing and reading a folder on a
network share blocks, and the backend's event loop also serves every HTTP
request.

A file is read only once it holds still: its (mtime, size) must be the same
at two checks in a row. That keeps a file the HIS is still writing from being
read half-written, without trusting the HIS server's clock. After a read,
the version read is recorded in his_inbox_files, so an unchanged file costs
one stat per check and nothing more. A file the parser rejected (in whole or
in part) is read again when the parser changes, so fixing the parser on site
recovers the orders it dropped.
"""
import hashlib
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app import his_inbox as cfg
from app.crud import his_inbox as his_inbox_crud
from app.db.database import SessionLocal
from app.his_inbox.parser_loader import FileParser
from app.schemas.his import HisPatientResult
from app.utils.time import APP_TIMEZONE, local_now

logger = logging.getLogger(__name__)

_TZ = ZoneInfo(APP_TIMEZONE)

Signature = Tuple[int, int]  # (mtime_ns, size)


@dataclass
class ScanState:
    """What one check passes to the next, and what GET /his/inbox-status
    reports. One backend process runs one loop, so module memory will do."""

    # Signature of each file at the previous check that was not read then
    # (new, or still being written).
    waiting: Dict[str, Signature] = field(default_factory=dict)
    last_scan_at: Optional[datetime] = None
    # Set while the folder itself cannot be used (unreadable, or no parser).
    last_scan_error: Optional[str] = None


state = ScanState()


def file_time(mtime_ns: int) -> datetime:
    """A file's mtime as a naive Asia/Bangkok datetime, like every other
    DateTime column here (the container itself runs on UTC)."""
    return datetime.fromtimestamp(mtime_ns / 1e9, _TZ).replace(tzinfo=None)


def decode(data: bytes) -> str:
    """UTF-8 (with or without a BOM), else Thai Windows (CP874). Raises
    UnicodeDecodeError when it is neither."""
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp874")


def parse_text(parser: FileParser, filename: str, text: str) -> Tuple[List[Tuple[int, dict]], List[str]]:
    """(line number, HisPatientResult fields) for each line the parser
    accepts, and a message for each it doesn't. Blank lines are skipped."""
    orders: List[Tuple[int, dict]] = []
    errors: List[str] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            fields = HisPatientResult.model_validate(parser.parse_line(filename, line)).model_dump()
        except ValueError as e:  # pydantic's ValidationError is a ValueError too
            errors.append(f"line {line_no}: {e}")
        except Exception as e:  # a bug in the hospital's parser
            errors.append(f"line {line_no}: {type(e).__name__}: {e}")
        else:
            orders.append((line_no, fields))
    if not orders and not errors:
        errors.append("the file is empty")
    return orders, errors


def _list_files(directory: str, parser: FileParser) -> Dict[str, Signature]:
    """Signature of every regular file in `directory` the parser claims.
    Symlinks are skipped: one placed on the share could point at a file
    inside this container. Raises OSError when the folder itself can't be
    listed."""
    found: Dict[str, Signature] = {}
    with os.scandir(directory) as entries:
        for entry in entries:
            if not parser.filename_pattern.match(entry.name):
                continue
            try:
                if not entry.is_file(follow_symlinks=False):
                    continue
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue  # vanished between listing and stat
            found[entry.name] = (st.st_mtime_ns, st.st_size)
    return found


# A file listed as regular can be swapped for a symlink before it is read:
# O_NOFOLLOW makes that open fail (ELOOP) instead of following it. Windows
# has no O_NOFOLLOW, and needs O_BINARY so the bytes are read untranslated.
_OPEN_FLAGS = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)


def _read_bytes(path: str) -> bytes:
    with os.fdopen(os.open(path, _OPEN_FLAGS), "rb") as f:
        return f.read()


def _read_file(
    db: Session, directory: str, name: str, sig: Signature, parser: FileParser, now: datetime
) -> None:
    mtime_ns, size = sig
    try:
        data = _read_bytes(os.path.join(directory, name))
    except OSError as e:
        logger.warning("HIS file inbox: could not read %s (%s)", name, e.strerror or e)
        return

    digest = hashlib.sha256(data).hexdigest()
    existing = his_inbox_crud.get_file(db, name)
    if (
        existing is not None
        and existing.content_sha256 == digest
        and (existing.status == "ok" or existing.parser_version == parser.version)
    ):
        his_inbox_crud.mark_file_unchanged(db, existing, size=size, mtime_ns=mtime_ns)
        return

    try:
        text = decode(data)
    except UnicodeDecodeError:
        orders, errors = [], ["the file is neither UTF-8 nor Thai (CP874) text"]
    else:
        orders, errors = parse_text(parser, name, text)

    record = dict(
        filename=name, size=size, mtime_ns=mtime_ns, mtime=file_time(mtime_ns), now=now
    )
    try:
        his_inbox_crud.save_file_read(
            db, content_sha256=digest, parser_version=parser.version,
            orders=orders, errors=errors, **record,
        )
    except Exception as e:
        db.rollback()
        logger.exception("HIS file inbox: could not save the orders of %s", name)
        # Record the failure against this version of the file, so it is
        # tried again when the HIS rewrites it rather than on every check.
        # (No hash: a later identical copy must not be taken as read.)
        errors = [f"could not be saved: {type(e).__name__}"]
        his_inbox_crud.save_file_read(
            db, content_sha256=None, parser_version=parser.version,
            orders=[], errors=errors, **record,
        )

    if errors:
        # The messages can quote patient data, so they go to the database
        # (his_inbox_files.error_message), not to the container log.
        logger.warning(
            "HIS file inbox: %s — %d problem(s); see his_inbox_files.error_message",
            name, len(errors),
        )


def scan_once(
    directory: str,
    parser: FileParser,
    *,
    now: Optional[datetime] = None,
    session_factory: Callable[[], Session] = SessionLocal,
    scan_state: ScanState = state,
) -> None:
    now = now or local_now()
    scan_state.last_scan_at = now
    try:
        current = _list_files(directory, parser)
    except OSError as e:
        message = f"อ่านโฟลเดอร์ไฟล์จาก HIS ไม่ได้ ({directory}: {e.strerror or e})"
        if message != scan_state.last_scan_error:
            logger.warning("HIS file inbox: %s", message)
        scan_state.last_scan_error = message
        return
    scan_state.last_scan_error = None

    cutoff = now - timedelta(days=cfg.HIS_FILE_RETENTION_DAYS)
    db = session_factory()
    try:
        known = his_inbox_crud.get_file_index(db)
        still_waiting: Dict[str, Signature] = {}
        for name in sorted(current):
            sig = current[name]
            record = known.get(name)
            if (
                record is not None
                and (record.mtime_ns, record.size) == sig
                and (record.status == "ok" or record.parser_version == parser.version)
            ):
                continue  # this version was read, by this parser if it failed
            if file_time(sig[0]) < cutoff:
                continue  # past retention: would only be deleted again
            if scan_state.waiting.get(name) != sig:
                still_waiting[name] = sig  # new or still changing
                continue
            try:
                _read_file(db, directory, name, sig, parser, now)
            except Exception:
                # Not recorded, so it is retried; one bad file must not stop
                # the rest of the folder.
                db.rollback()
                logger.exception("HIS file inbox: unexpected error reading %s", name)
        scan_state.waiting = still_waiting
    finally:
        db.close()
