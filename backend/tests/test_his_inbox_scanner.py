"""app/his_inbox/scanner.py and the retention purge: reading the HIS's order
files into his_inbox_files / his_inbox_orders. Real files in tmp_path, real
Postgres; each test uses its own Labnos, since committed rows outlive the
test. All patient data is made up."""

import os
import uuid
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.crud import his_inbox as his_inbox_crud
from app.his_inbox import scanner
from app.his_inbox.parser_loader import load_parser
from app.models.his_inbox import HisInboxFile, HisInboxOrder
from app.utils.time import local_now, local_timestamp

EXAMPLE = Path(__file__).resolve().parents[1] / "data" / "his_file_parser.py.example"


def labno() -> str:
    return str(uuid.uuid4().int)[:12]


def line(no: str, hn: str = "0012345", fname: str = "ทดสอบ", form: str = "Organ no LN (1200)") -> str:
    return "|".join([
        no, hn, "นาง", fname, "ระบบไฟล์", "1961-09-10", "1100000000001", "ไทย",
        "OPD", "ศัลยกรรม", form, "1200", "หญิง",
    ])


def write(folder: Path, name: str, text: str, *, when: datetime, encoding: str = "utf-8") -> Path:
    path = folder / name
    path.write_bytes(text.encode(encoding))
    # Whole seconds and microseconds apart, so `when` survives exactly.
    ns = int(local_timestamp(when.replace(microsecond=0))) * 10**9 + when.microsecond * 1000
    os.utime(path, ns=(ns, ns))
    return path


@pytest.fixture
def parser():
    p = load_parser(EXAMPLE)
    assert p is not None
    return p


@pytest.fixture
def state():
    return scanner.ScanState()


@pytest.fixture
def scan(tmp_path, parser, state):
    def _scan(p=None, now=None):
        scanner.scan_once(str(tmp_path), p or parser, now=now or local_now(), scan_state=state)
    return _scan


def orders_for(db, no):
    db.expire_all()
    return db.query(HisInboxOrder).filter(HisInboxOrder.lab_order_number == no).all()


def file_row(db, name):
    db.expire_all()
    return db.query(HisInboxFile).filter(HisInboxFile.filename == name).first()


class TestReading:
    def test_a_new_file_is_read_once_it_holds_still(self, db, tmp_path, scan):
        no = labno()
        written = local_now().replace(microsecond=0) - timedelta(minutes=5)
        write(tmp_path, f"LN{no}.TXT", line(no), when=written)

        scan()
        assert orders_for(db, no) == []  # first sight: might still be being written

        scan()
        [order] = orders_for(db, no)
        assert order.hn == "0012345"
        assert order.fname == "ทดสอบ"
        assert order.gender_code == 2
        assert order.order_date == written  # the HIS's write time stands in for the order date
        assert file_row(db, f"LN{no}.TXT").status == "ok"

    def test_a_file_still_changing_waits(self, db, tmp_path, scan):
        no = labno()
        now = local_now()
        write(tmp_path, f"LN{no}.TXT", line(no)[:20], when=now - timedelta(seconds=2))
        scan()
        write(tmp_path, f"LN{no}.TXT", line(no), when=now - timedelta(seconds=1))
        scan()
        assert orders_for(db, no) == []
        scan()
        assert len(orders_for(db, no)) == 1

    def test_lower_case_extension_and_other_files(self, db, tmp_path, scan):
        no = labno()
        when = local_now() - timedelta(minutes=1)
        write(tmp_path, f"LN{no}.txt", line(no), when=when)
        write(tmp_path, f"notes-{no}.txt", line(no), when=when)
        scan()
        scan()
        assert len(orders_for(db, no)) == 1
        assert file_row(db, f"notes-{no}.txt") is None

    def test_thai_windows_encoding(self, db, tmp_path, scan):
        no = labno()
        write(tmp_path, f"LN{no}.TXT", line(no, fname="สมหญิง"), when=local_now(), encoding="cp874")
        scan()
        scan()
        [order] = orders_for(db, no)
        assert order.fname == "สมหญิง"
        assert order.pname == "นาง"

    def test_utf8_with_bom(self, db, tmp_path, scan):
        no = labno()
        write(tmp_path, f"LN{no}.TXT", "\ufeff" + line(no), when=local_now(), encoding="utf-8")
        scan()
        scan()
        assert orders_for(db, no)[0].lab_order_number == no

    def test_a_file_past_retention_is_never_read(self, db, tmp_path, scan):
        no = labno()
        write(tmp_path, f"LN{no}.TXT", line(no), when=local_now() - timedelta(days=400))
        scan()
        scan()
        assert orders_for(db, no) == []
        assert file_row(db, f"LN{no}.TXT") is None


class TestRewrites:
    def test_a_corrected_file_replaces_its_orders_and_keeps_the_order_date(self, db, tmp_path, scan):
        no = labno()
        first = local_now().replace(microsecond=0) - timedelta(hours=2)
        write(tmp_path, f"LN{no}.TXT", line(no, hn="0011111"), when=first)
        scan()
        scan()
        write(tmp_path, f"LN{no}.TXT", line(no, hn="0022222"), when=first + timedelta(hours=1))
        scan()
        scan()
        [order] = orders_for(db, no)
        assert order.hn == "0022222"
        assert order.order_date == first

    def test_same_content_rewritten_is_not_read_again(self, db, tmp_path, scan, monkeypatch):
        no = labno()
        when = local_now() - timedelta(hours=1)
        write(tmp_path, f"LN{no}.TXT", line(no), when=when)
        scan()
        scan()
        [before] = orders_for(db, no)

        write(tmp_path, f"LN{no}.TXT", line(no), when=when + timedelta(minutes=5))
        calls = []
        monkeypatch.setattr(his_inbox_crud, "save_file_read", lambda *a, **k: calls.append(1))
        scan()
        scan()
        assert calls == []
        [after] = orders_for(db, no)
        assert after.id == before.id
        # and the new mtime is remembered, so the next check doesn't even open it
        row = file_row(db, f"LN{no}.TXT")
        assert row.mtime_ns == (tmp_path / f"LN{no}.TXT").stat().st_mtime_ns

    def test_a_file_the_his_deletes_keeps_its_orders(self, db, tmp_path, scan):
        no = labno()
        path = write(tmp_path, f"LN{no}.TXT", line(no), when=local_now())
        scan()
        scan()
        path.unlink()
        scan()
        scan()
        assert len(orders_for(db, no)) == 1

    def test_several_lines_in_one_file(self, db, tmp_path, scan):
        no = labno()
        text = line(no, form="Organ no LN (1200)") + "\r\n\r\n" + line(no, form="Frozen section") + "\r\n"
        write(tmp_path, f"LN{no}.TXT", text, when=local_now())
        scan()
        scan()
        orders = sorted(orders_for(db, no), key=lambda o: o.line_no)
        assert [(o.line_no, o.form_name) for o in orders] == [(1, "Organ no LN (1200)"), (3, "Frozen section")]


class TestBadFiles:
    def test_a_bad_file_is_recorded_and_does_not_stop_the_others(self, db, tmp_path, scan):
        bad, good = labno(), labno()
        when = local_now()
        write(tmp_path, f"LN{bad}.TXT", "only|three|columns", when=when)
        write(tmp_path, f"LN{good}.TXT", line(good), when=when)
        scan()
        scan()
        row = file_row(db, f"LN{bad}.TXT")
        assert row.status == "error"
        assert "13 columns" in row.error_message
        assert orders_for(db, bad) == []
        assert len(orders_for(db, good)) == 1

    def test_one_bad_line_keeps_the_good_one(self, db, tmp_path, scan):
        no = labno()
        write(tmp_path, f"LN{no}.TXT", line(no) + "\nbroken line", when=local_now())
        scan()
        scan()
        assert file_row(db, f"LN{no}.TXT").status == "partial"
        assert len(orders_for(db, no)) == 1

    def test_an_empty_file_is_an_error(self, db, tmp_path, scan):
        no = labno()
        write(tmp_path, f"LN{no}.TXT", "", when=local_now())
        scan()
        scan()
        assert file_row(db, f"LN{no}.TXT").error_message == "the file is empty"

    def test_a_failed_file_is_read_again_once_the_parser_is_fixed(self, db, tmp_path, scan, parser):
        no = labno()
        # A layout the example parser doesn't know: a 14th column.
        write(tmp_path, f"LN{no}.TXT", line(no) + "|extra", when=local_now())
        scan()
        scan()
        assert file_row(db, f"LN{no}.TXT").status == "error"

        def fixed_parse_line(filename, text):
            return parser.parse_line(filename, text.rsplit("|", 1)[0])

        fixed = replace(parser, parse_line=fixed_parse_line, version="fixed")
        scan(fixed)
        scan(fixed)
        assert file_row(db, f"LN{no}.TXT").status == "ok"
        assert len(orders_for(db, no)) == 1

    def test_a_failed_file_is_not_retried_by_the_same_parser(self, db, tmp_path, scan, monkeypatch):
        no = labno()
        write(tmp_path, f"LN{no}.TXT", "broken", when=local_now())
        scan()
        scan()
        calls = []
        monkeypatch.setattr(his_inbox_crud, "save_file_read", lambda *a, **k: calls.append(1))
        scan()
        scan()
        assert calls == []


class TestSymlinks:
    """A symlink on the HIS's share could point at a file inside the backend's
    container; it is never followed."""

    def test_a_symlink_in_the_folder_is_never_read(self, db, tmp_path, tmp_path_factory, scan):
        no = labno()
        target = write(tmp_path_factory.mktemp("outside"), "target.txt", line(no), when=local_now())
        os.symlink(target, tmp_path / f"LN{no}.TXT")
        scan()
        scan()
        assert orders_for(db, no) == []
        assert file_row(db, f"LN{no}.TXT") is None

    def test_a_file_swapped_for_a_symlink_after_listing_is_not_followed(
        self, db, tmp_path, tmp_path_factory, parser
    ):
        no = labno()
        target = write(tmp_path_factory.mktemp("outside"), "target.txt", line(no), when=local_now())
        os.symlink(target, tmp_path / f"LN{no}.TXT")
        st = target.stat()
        scanner._read_file(
            db, str(tmp_path), f"LN{no}.TXT", (st.st_mtime_ns, st.st_size), parser, local_now()
        )
        assert orders_for(db, no) == []
        assert file_row(db, f"LN{no}.TXT") is None


class TestFolderState:
    def test_an_unreadable_folder_is_reported_until_it_comes_back(self, tmp_path, parser, state):
        missing = tmp_path / "not-mounted"
        scanner.scan_once(str(missing), parser, scan_state=state)
        assert "อ่านโฟลเดอร์" in state.last_scan_error
        assert state.last_scan_at is not None

        missing.mkdir()
        scanner.scan_once(str(missing), parser, scan_state=state)
        assert state.last_scan_error is None


class TestPurge:
    def test_purge_deletes_old_files_and_their_orders(self, db):
        old_no, new_no = labno(), labno()
        long_ago = datetime(2001, 1, 1)
        for no, when in ((old_no, long_ago), (new_no, local_now())):
            his_inbox_crud.save_file_read(
                db, filename=f"LN{no}.TXT", size=1, mtime_ns=1, mtime=when,
                content_sha256=None, parser_version="v",
                orders=[(1, {"lab_order_number": no, "hn": "1"})], errors=[], now=local_now(),
            )

        assert his_inbox_crud.purge_expired(db, datetime(2001, 6, 1)) >= 1

        assert file_row(db, f"LN{old_no}.TXT") is None
        assert orders_for(db, old_no) == []  # gone with the file (ON DELETE CASCADE)
        assert len(orders_for(db, new_no)) == 1
