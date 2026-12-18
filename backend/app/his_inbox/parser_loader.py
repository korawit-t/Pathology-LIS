"""
Loads the hospital's file parser, backend/data/his_file_parser.py.

The parser is the one hospital-specific piece of HIS_TYPE=file, so it lives
beside the custom adapter's SQL files: gitignored, copied from
his_file_parser.py.example and edited on site. It must define

    FILENAME_PATTERN  a compiled regex (or a pattern string, matched ignoring
                      case) for the names of the HIS's order files; anything
                      else in the folder is skipped
    parse_line(filename, line) -> dict
                      one non-blank line of a file, as a dict of
                      HisPatientResult fields; raises ValueError when the line
                      cannot be used, and the message is recorded against the
                      file

Under Docker the file is copied into the image at build time, so a change to
it needs `docker compose up -d --build`.
"""
import hashlib
import importlib.machinery
import importlib.util
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Tuple

logger = logging.getLogger(__name__)

PARSER_PATH = Path(__file__).resolve().parents[2] / "data" / "his_file_parser.py"


@dataclass(frozen=True)
class FileParser:
    filename_pattern: "re.Pattern[str]"
    parse_line: Callable[[str, str], dict]
    # Hash of the parser's source, recorded against each file it reads.
    version: str


# (path, mtime_ns) of the last load and its result, so the module is executed
# once per change rather than on every poll and every search.
_cache: Optional[Tuple[str, int, Optional[FileParser]]] = None
_last_logged_problem: Optional[str] = None


def _log_once(problem: str, *, exc_info: bool = False) -> None:
    global _last_logged_problem
    if problem != _last_logged_problem:
        logger.warning(problem, exc_info=exc_info)
        _last_logged_problem = problem


def _load(path: str) -> Optional[FileParser]:
    loader = importlib.machinery.SourceFileLoader("his_file_parser", path)
    spec = importlib.util.spec_from_loader("his_file_parser", loader)
    module = importlib.util.module_from_spec(spec)
    try:
        loader.exec_module(module)
    except Exception:
        _log_once(f"HIS file inbox: could not load the parser {path}", exc_info=True)
        return None

    pattern = getattr(module, "FILENAME_PATTERN", None)
    if isinstance(pattern, str):
        pattern = re.compile(pattern, re.IGNORECASE)
    parse_line = getattr(module, "parse_line", None)
    if not isinstance(pattern, re.Pattern) or not callable(parse_line):
        _log_once(
            f"HIS file inbox: {path} must define FILENAME_PATTERN and parse_line(filename, line)"
        )
        return None
    with open(path, "rb") as f:
        version = hashlib.sha256(f.read()).hexdigest()
    return FileParser(filename_pattern=pattern, parse_line=parse_line, version=version)


def load_parser(path: Optional[Path] = None) -> Optional[FileParser]:
    """The hospital's parser, or None when it is missing or broken (logged
    once per problem, not on every poll)."""
    global _cache
    target = str(path or PARSER_PATH)
    try:
        mtime_ns = os.stat(target).st_mtime_ns
    except OSError:
        _log_once(
            f"HIS file inbox: no parser at {target} — copy his_file_parser.py.example "
            "there and adjust it to the HIS's file layout"
        )
        return None

    if _cache is not None and _cache[0] == target and _cache[1] == mtime_ns:
        return _cache[2]
    parser = _load(target)
    _cache = (target, mtime_ns, parser)
    return parser
