"""
Background loop for HIS_TYPE=file: check the HIS's folder every
HIS_FILE_POLL_SECONDS and, once a day, delete orders past
HIS_FILE_RETENTION_DAYS.

Started from main.py's lifespan alongside the HIS export and scheduled
notification loops (this project has no Celery/APScheduler/Redis), and only
when HIS_TYPE=file with HIS_FILE_DIR set. The work itself is blocking file
and database I/O, so each cycle runs in a worker thread.
"""
import asyncio
import logging
from datetime import date, timedelta
from typing import Optional

from app import his_inbox as cfg
from app.crud import his_inbox as his_inbox_crud
from app.db.database import SessionLocal
from app.his_inbox import scanner
from app.his_inbox.parser_loader import PARSER_PATH, load_parser
from app.utils.time import local_now

logger = logging.getLogger(__name__)


def run_cycle(last_purge_day: Optional[date]) -> Optional[date]:
    """One check of the folder, plus the daily purge when it is due. Returns
    the day the purge last ran."""
    now = local_now()
    parser = load_parser()
    if parser is None:
        scanner.state.last_scan_at = now
        scanner.state.last_scan_error = f"ไม่พบตัวแปลงไฟล์ของโรงพยาบาล ({PARSER_PATH.name})"
    else:
        scanner.scan_once(cfg.HIS_FILE_DIR, parser, now=now)

    if last_purge_day != now.date():
        db = SessionLocal()
        try:
            cutoff = now - timedelta(days=cfg.HIS_FILE_RETENTION_DAYS)
            deleted = his_inbox_crud.purge_expired(db, cutoff)
            if deleted:
                logger.info(
                    "HIS file inbox: deleted %d file record(s) and their orders older than %s days",
                    deleted, cfg.HIS_FILE_RETENTION_DAYS,
                )
        finally:
            db.close()
        last_purge_day = now.date()
    return last_purge_day


async def run_forever() -> None:
    logger.info(
        "HIS file inbox started (folder %s, checked every %ss)",
        cfg.HIS_FILE_DIR, cfg.HIS_FILE_POLL_SECONDS,
    )
    last_purge_day: Optional[date] = None
    try:
        while True:
            try:
                last_purge_day = await asyncio.to_thread(run_cycle, last_purge_day)
            except Exception:
                logger.exception("HIS file inbox: check failed")
            await asyncio.sleep(cfg.HIS_FILE_POLL_SECONDS)
    except asyncio.CancelledError:
        logger.info("HIS file inbox stopped")
        raise
