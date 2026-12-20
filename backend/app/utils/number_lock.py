"""One-at-a-time issuing of running numbers (accession numbers)."""
from sqlalchemy import text
from sqlalchemy.orm import Session


def lock_number_series(db: Session, prefix: str) -> None:
    """Wait for anyone else issuing a number with this prefix, then hold the
    series until this transaction commits or rolls back.

    Call it before reading the last number. Locking the last row instead
    (``with_for_update``) does not work: the waiting registration re-reads that
    same row, not the one just inserted after it, computes the same number and
    fails on the unique constraint. It also locks nothing at all for the first
    case of a year."""
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:series))"), {"series": f"number-series:{prefix}"}
    )
