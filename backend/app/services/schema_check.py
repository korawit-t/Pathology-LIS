"""Has `alembic upgrade head` been run for the code this server is running?

start.ps1, start.sh and docker compose run it before the server starts; a
server updated by hand can miss it. Every query on a table that is missing a
column then fails, which looks like a fault in one button. This says it
outright: a line in the log at startup, and a banner for admins.
"""

import logging
from functools import lru_cache
from pathlib import Path

from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from alembic.script.revision import RevisionError
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

_MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "alembic"


# Read once, at startup: files pulled later belong to code that isn't running.
@lru_cache(maxsize=1)
def _migrations() -> ScriptDirectory:
    return ScriptDirectory(str(_MIGRATIONS_DIR))


def pending_migrations(db: Session) -> list[str]:
    """The migrations this database still lacks, oldest first.

    Empty as well when that can't be told: a database not built by Alembic
    (the tests'), or one newer than the code."""
    current = MigrationContext.configure(db.connection()).get_current_heads()
    if not current:
        return []
    try:
        missing = list(_migrations().iterate_revisions("heads", current, implicit_base=True))
    except RevisionError:  # the database is at a revision this code doesn't have
        return []
    return [f"{script.revision} {script.doc}" for script in reversed(missing)]


def warn_if_migrations_pending(db: Session) -> None:
    pending = pending_migrations(db)
    if pending:
        logger.error(
            "The database is missing %d migration(s): %s. Pages that need them will "
            "fail with error 500. Run `alembic upgrade head` in the backend folder.",
            len(pending),
            "; ".join(pending),
        )
