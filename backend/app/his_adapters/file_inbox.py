"""
File-drop HIS adapter (HIS_TYPE=file)

For a HIS that the LIS cannot query: the HIS writes one text file per order
into a folder, app/his_inbox/ reads them into the LIS's own database, and
this adapter searches what was read. So unlike the other adapters it is
handed the LIS session, not a HIS one (needs_his_db = False).

Setup: HIS_FILE_DIR and the hospital's parser,
backend/data/his_file_parser.py — see README.md in this directory.
"""
from datetime import date, datetime, time, timedelta
from typing import FrozenSet, List, Optional

from sqlalchemy.orm import Session

from app import his_inbox as cfg
from app.crud import his_inbox as his_inbox_crud
from app.his_adapters import HisAdapterBase, HisFeature
from app.his_inbox import scanner
from app.his_inbox.parser_loader import load_parser
from app.schemas.his import HisInboxStatus, HisPatientResult
from app.utils.time import local_now


def age_on(birthday: Optional[str], today: date) -> Optional[int]:
    """Whole years from a yyyy-mm-dd birthday to `today`, or None."""
    if not birthday:
        return None
    try:
        born = date.fromisoformat(birthday[:10])
    except ValueError:
        return None
    return today.year - born.year - ((today.month, today.day) < (born.month, born.day))


def _day_range(date_start: Optional[str], date_end: Optional[str]):
    """[start of date_start, start of the day after date_end), or (None, None)."""
    if not (date_start and date_end):
        return None, None
    start = datetime.combine(date.fromisoformat(date_start), time.min)
    end = datetime.combine(date.fromisoformat(date_end) + timedelta(days=1), time.min)
    return start, end


class FileInboxAdapter(HisAdapterBase):
    needs_his_db = False

    @property
    def his_name(self) -> str:
        # Generic on purpose: the program's real name goes in HIS_DISPLAY_NAME.
        return "HIS"

    @property
    def setup_hint(self) -> str:
        return "กรุณาตั้ง HIS_FILE_DIR ใน .env และวางตัวแปลงไฟล์ที่ backend/data/his_file_parser.py"

    def is_configured(self) -> bool:
        return bool(cfg.HIS_FILE_DIR) and load_parser() is not None

    @property
    def supported_features(self) -> FrozenSet[str]:
        # Without a folder or a parser nothing is ever read, so the search
        # would always come back empty: report it missing and the frontend
        # hides the button, as the custom adapter does without its SQL.
        if self.is_configured():
            return frozenset({HisFeature.PATIENT_SEARCH})
        return frozenset()

    def search_patients(
        self,
        db: Session,
        hn: Optional[str],
        date_start: Optional[str],
        date_end: Optional[str],
        case_type: str = "surgical",
    ) -> List[HisPatientResult]:
        form_names = cfg.HIS_FILE_FORMS.get(case_type, cfg.HIS_FILE_FORMS["surgical"])
        start, end = _day_range(date_start, date_end)
        rows = his_inbox_crud.search_orders(
            db,
            hn=(hn or "").strip() or None,
            start=start,
            end=end,
            form_names=form_names,
        )
        today = local_now().date()
        return [
            HisPatientResult(
                **{f: getattr(row, f) for f in his_inbox_crud.ORDER_FIELDS},
                order_date=row.order_date.strftime("%Y-%m-%d %H:%M:%S"),
                age=age_on(row.birthday, today),
            )
            for row in rows
        ]

    def inbox_status(self, db: Session) -> HisInboxStatus:
        return HisInboxStatus(
            last_file_at=his_inbox_crud.latest_file_time(db),
            last_scan_at=scanner.state.last_scan_at,
            last_scan_error=scanner.state.last_scan_error,
        )
