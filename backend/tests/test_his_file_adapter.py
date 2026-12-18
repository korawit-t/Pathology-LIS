"""HIS_TYPE=file end to end from the API side: the file adapter's search over
his_inbox_orders, and app/routers/his.py working with no HIS database at
all. Orders are put in through the CRUD layer (the scanner has its own
tests). All patient data is made up."""

import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

import app.db.his_database as his_database_module
import app.his_adapters as his_adapters
import app.his_inbox as his_inbox_config
from app.crud import his_inbox as his_inbox_crud
from app.his_adapters.file_inbox import FileInboxAdapter, age_on
from app.his_inbox import parser_loader, scanner
from app.utils.time import local_now

EXAMPLE = Path(__file__).resolve().parents[1] / "data" / "his_file_parser.py.example"


def _uid() -> str:
    return str(uuid.uuid4().int)[:12]


def _add_order(db, *, hn, when, form="Organ no LN (1200)", birthday="1961-09-10"):
    no = _uid()
    his_inbox_crud.save_file_read(
        db, filename=f"LN{no}.TXT", size=1, mtime_ns=1, mtime=when,
        content_sha256=None, parser_version="v",
        orders=[(1, {
            "lab_order_number": no, "hn": hn, "pname": "นาย", "fname": "ทดสอบ",
            "lname": "ระบบไฟล์", "birthday": birthday, "gender": "ชาย", "gender_code": 1,
            "department": "ศัลยกรรม", "form_name": form,
        })],
        errors=[], now=local_now(),
    )
    return no


@pytest.fixture
def file_his(monkeypatch, tmp_path):
    """HIS_TYPE=file with a folder and the example parser, and no HIS
    database (this developer's .env has a real HIS_DATABASE_URL)."""
    monkeypatch.setattr(his_adapters, "HIS_TYPE", "file")
    monkeypatch.setattr(his_inbox_config, "HIS_FILE_DIR", str(tmp_path))
    monkeypatch.setattr(his_inbox_config, "HIS_FILE_FORMS", {"surgical": [], "gyne": [], "nongyne": []})
    monkeypatch.setattr(parser_loader, "PARSER_PATH", EXAMPLE)
    monkeypatch.setattr(his_database_module, "HIS_DATABASE_URL", None)
    monkeypatch.setattr(his_database_module, "_HisSessionLocal", None)
    monkeypatch.setattr(scanner, "state", scanner.ScanState())


class TestAge:
    def test_birthday_not_reached_yet_this_year(self):
        assert age_on("1961-09-10", date(2026, 9, 9)) == 64
        assert age_on("1961-09-10", date(2026, 9, 10)) == 65

    def test_missing_or_bad_birthday(self):
        assert age_on("", date(2026, 1, 1)) is None
        assert age_on("10/09/2504", date(2026, 1, 1)) is None


class TestAdapterSearch:
    def test_by_hn_any_date(self, db, file_his):
        hn = _uid()
        no = _add_order(db, hn=hn, when=datetime(2026, 3, 1, 9, 30))
        [result] = FileInboxAdapter().search_patients(db, f" {hn} ", None, None)
        assert result.lab_order_number == no
        assert result.order_date == "2026-03-01 09:30:00"
        assert result.age == age_on("1961-09-10", local_now().date())
        assert result.an == "" or result.an is None

    def test_by_date_range_includes_the_whole_last_day(self, db, file_his):
        hn = _uid()
        inside = _add_order(db, hn=hn, when=datetime(2026, 4, 2, 23, 59))
        _add_order(db, hn=hn, when=datetime(2026, 4, 3, 0, 0))
        _add_order(db, hn=hn, when=datetime(2026, 3, 31, 23, 59))
        results = FileInboxAdapter().search_patients(db, hn, "2026-04-01", "2026-04-02")
        assert [r.lab_order_number for r in results] == [inside]

    def test_lab_names_route_orders_to_case_types(self, db, file_his, monkeypatch):
        monkeypatch.setattr(his_inbox_config, "HIS_FILE_FORMS", {
            "surgical": ["Organ no LN (1200)"], "gyne": ["Pap smear"], "nongyne": [],
        })
        hn = _uid()
        tissue = _add_order(db, hn=hn, when=local_now(), form="Organ no LN (1200)")
        pap = _add_order(db, hn=hn, when=local_now(), form="Pap smear")
        adapter = FileInboxAdapter()

        assert [r.lab_order_number for r in adapter.search_patients(db, hn, None, None, "surgical")] == [tissue]
        assert [r.lab_order_number for r in adapter.search_patients(db, hn, None, None, "gyne")] == [pap]
        # No names set for non-gyne yet: show everything rather than nothing.
        assert {r.lab_order_number for r in adapter.search_patients(db, hn, None, None, "nongyne")} == {tissue, pap}


class TestConfigured:
    def test_configured_with_folder_and_parser(self, file_his):
        adapter = FileInboxAdapter()
        assert adapter.is_configured()
        assert adapter.supported_features == {"patient_search"}

    def test_not_configured_without_folder(self, file_his, monkeypatch):
        monkeypatch.setattr(his_inbox_config, "HIS_FILE_DIR", "")
        assert not FileInboxAdapter().is_configured()
        assert FileInboxAdapter().supported_features == frozenset()

    def test_not_configured_without_parser(self, file_his, monkeypatch, tmp_path):
        monkeypatch.setattr(parser_loader, "PARSER_PATH", tmp_path / "his_file_parser.py")
        assert not FileInboxAdapter().is_configured()


class TestRouter:
    def test_search_works_without_any_his_database(self, pathologist_client, db, file_his):
        hn = _uid()
        no = _add_order(db, hn=hn, when=local_now())
        r = pathologist_client.get("/his/patients", params={"hn": hn, "case_type": "surgical"})
        assert r.status_code == 200, r.text
        assert [row["lab_order_number"] for row in r.json()] == [no]

    def test_search_by_today(self, pathologist_client, db, file_his):
        hn = _uid()
        no = _add_order(db, hn=hn, when=local_now())
        today = local_now().date().isoformat()
        r = pathologist_client.get("/his/patients", params={"date_start": today, "date_end": today})
        assert r.status_code == 200
        assert no in [row["lab_order_number"] for row in r.json()]

    def test_info_reports_patient_search_only(self, pathologist_client, file_his):
        body = pathologist_client.get("/his/info").json()
        assert body["configured"] is True
        assert body["his_type"] == "file"
        assert body["features"] == {
            "patient_search": True, "appointments": False, "visits_today": False, "admission": False,
        }

    def test_hosxp_only_endpoints_are_501(self, pathologist_client, file_his):
        assert pathologist_client.get("/his/appointments", params={"hn": "1"}).status_code == 501
        assert pathologist_client.get("/his/visits-today").status_code == 501

    def test_not_configured_is_503_with_the_file_setup_hint(self, pathologist_client, file_his, monkeypatch):
        monkeypatch.setattr(his_inbox_config, "HIS_FILE_DIR", "")
        r = pathologist_client.get("/his/patients", params={"hn": "1"})
        assert r.status_code == 503
        assert "HIS_FILE_DIR" in r.json()["detail"]
        assert pathologist_client.get("/his/info").json()["configured"] is False

    def test_inbox_status(self, pathologist_client, db, file_his):
        when = local_now().replace(microsecond=0) + timedelta(days=1)  # newer than anything else in the test DB
        _add_order(db, hn=_uid(), when=when)
        scanner.state.last_scan_at = when
        scanner.state.last_scan_error = "อ่านโฟลเดอร์ไฟล์จาก HIS ไม่ได้"

        r = pathologist_client.get("/his/inbox-status")
        assert r.status_code == 200
        body = r.json()
        assert body["last_file_at"] == when.isoformat()
        assert body["last_scan_at"] == when.isoformat()
        assert body["last_scan_error"] == "อ่านโฟลเดอร์ไฟล์จาก HIS ไม่ได้"

    def test_inbox_status_is_404_for_a_database_his(self, pathologist_client, monkeypatch):
        monkeypatch.setattr(his_adapters, "HIS_TYPE", "hosxp")
        assert pathologist_client.get("/his/inbox-status").status_code == 404

    def test_inbox_status_needs_sign_in(self, client):
        assert client.get("/his/inbox-status").status_code == 401
