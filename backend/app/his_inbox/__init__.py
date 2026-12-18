"""
HIS file inbox — patient import for a HIS that drops order files in a folder
(HIS_TYPE=file) instead of letting the LIS query its database.

The HIS writes one text file per order into a folder the LIS can read. A
background loop (worker.py) reads new and changed files through the
hospital's own parser (backend/data/his_file_parser.py, gitignored) into two
tables of the LIS database, and the `file` HIS adapter
(app/his_adapters/file_inbox.py) answers the HIS button's patient search from
them. See app/his_adapters/README.md for setup.

Settings are read here, like app/his_export/: everything is optional, and an
unset HIS_FILE_DIR leaves the whole feature off.
"""
import logging
import os
from typing import Dict, List

from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)


def _int_env(name: str, default: int, minimum: int) -> int:
    """An integer setting; a typo falls back to the default with a warning
    instead of stopping the backend at import time."""
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        logger.warning("%s=%r is not a whole number; using %s", name, raw, default)
        return default
    return max(value, minimum)


def _form_names(name: str) -> List[str]:
    """A pipe-separated list of the HIS's lab names, as HOSXP_FORM_* are."""
    return [n.strip() for n in os.getenv(name, "").split("|") if n.strip()]


# Folder the HIS writes into, as the backend sees it (/his_inbox under Docker).
# Empty = feature off.
HIS_FILE_DIR = os.getenv("HIS_FILE_DIR", "").strip()

# How often the folder is checked. A file is read once it is unchanged across
# two checks in a row, so a new order shows up within about two of these.
HIS_FILE_POLL_SECONDS = _int_env("HIS_FILE_POLL_SECONDS", 60, minimum=5)

# Orders (and the record of which files were read) are deleted this many days
# after the HIS wrote the file, and files older than this are never read. The
# inbox holds the name, CID and birth date of every patient the HIS sends,
# including those who never become a case here.
HIS_FILE_RETENTION_DAYS = _int_env("HIS_FILE_RETENTION_DAYS", 90, minimum=1)

# Which of the HIS's lab names belong to which case type. A case type left
# empty shows every order, so nothing is hidden before the full list of lab
# names is known.
HIS_FILE_FORMS: Dict[str, List[str]] = {
    "surgical": _form_names("HIS_FILE_FORM_SURGICAL"),
    "gyne": _form_names("HIS_FILE_FORM_GYNE"),
    "nongyne": _form_names("HIS_FILE_FORM_NONGYNE"),
}
