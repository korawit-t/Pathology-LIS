"""Which hospital of the LIS the connected HIS belongs to.

A HIS is one hospital's program and an HN only means something inside that
hospital: two hospitals' patients can carry the same number. Whatever comes
from the HIS, or is looked up in it by HN, therefore has to be tied to the
right row of `hospitals` — set by HIS_HOSPITAL_ID, or implied when the LIS
serves a single hospital. With several hospitals and no setting the answer is
"unknown", and callers leave the HIS part out instead of guessing.
"""
import logging
from typing import Optional

from sqlalchemy.orm import Session

import app.his_adapters as his_adapters
from app.models.organization import Hospital

logger = logging.getLogger(__name__)


def get_his_hospital_id(db: Session) -> Optional[int]:
    """hospitals.id the HIS belongs to, or None when it isn't known."""
    raw = his_adapters.HIS_HOSPITAL_ID
    if raw:
        # A set but wrong value is "unknown" too, never a reason to fall back
        # to some other hospital.
        if raw.isascii() and raw.isdigit() and len(raw) < 10:
            return db.query(Hospital.id).filter(Hospital.id == int(raw)).scalar()
        return None
    ids = [row[0] for row in db.query(Hospital.id).order_by(Hospital.id).limit(2)]
    return ids[0] if len(ids) == 1 else None


def is_his_patient(db: Session, hospital_id: Optional[int]) -> bool:
    """Whether a case of this hospital may be looked up in the HIS by its HN."""
    if hospital_id is None:
        # No hospital on the case: only certain when there is just one it
        # could have come from.
        return db.query(Hospital.id).limit(2).count() <= 1
    return hospital_id == get_his_hospital_id(db)


def warn_if_his_hospital_unknown(db: Session) -> None:
    """Startup log line for a site that has to set HIS_HOSPITAL_ID."""
    adapter = his_adapters.get_his_adapter_or_none()
    if adapter is None or not adapter.is_configured():
        return
    if get_his_hospital_id(db) is None and db.query(Hospital.id).limit(1).count():
        logger.warning(
            "HIS is connected but the hospital it belongs to is not known: set HIS_HOSPITAL_ID "
            "in backend/.env to that hospital's ID (Master Data > Hospitals). Until then HIS imports "
            "leave the hospital blank and critical alerts go out without ward/appointments."
        )
