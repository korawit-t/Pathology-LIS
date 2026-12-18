"""The tracked example parser for HIS_TYPE=file (backend/data/
his_file_parser.py.example), loaded the way the backend loads a hospital's
real one. All data here is made up."""

import os
from pathlib import Path

import pytest

from app.his_inbox.parser_loader import load_parser

EXAMPLE = Path(__file__).resolve().parents[1] / "data" / "his_file_parser.py.example"


def _line(labno="600000001", place_type="OPD", sex="หญิง", birth="1961-09-10", extra_cols=()):
    cols = [
        labno, "0012345", "นาง", "ทดสอบ", "ระบบไฟล์", birth, "1100000000001", "ไทย",
        place_type, "ศัลยกรรม", "Organ no LN (1200)", "1200", sex, *extra_cols,
    ]
    return "|".join(cols)


@pytest.fixture(scope="module")
def parser():
    p = load_parser(EXAMPLE)
    assert p is not None
    return p


class TestFilenamePattern:
    @pytest.mark.parametrize("name", ["LN600000001.TXT", "LN600000001.txt", "ln1.Txt"])
    def test_order_files_match_in_any_case(self, parser, name):
        assert parser.filename_pattern.match(name)

    @pytest.mark.parametrize("name", ["LN60000A.TXT", "readme.txt", "LN600000001.TXT.tmp", "XLN1.TXT"])
    def test_other_files_do_not(self, parser, name):
        assert not parser.filename_pattern.match(name)


class TestParseLine:
    def test_maps_the_13_columns(self, parser):
        fields = parser.parse_line("LN600000001.TXT", _line())
        assert fields == {
            "lab_order_number": "600000001",
            "hn": "0012345",  # leading zeros kept
            "pname": "นาง",
            "fname": "ทดสอบ",
            "lname": "ระบบไฟล์",
            "birthday": "1961-09-10",
            "cid": "1100000000001",
            "nationality": "ไทย",
            "department": "ศัลยกรรม",
            "ward": "",
            "form_name": "Organ no LN (1200)",
            "gender": "หญิง",
            "gender_code": 2,
        }

    def test_male_and_inpatient(self, parser):
        fields = parser.parse_line("LN600000001.TXT", _line(sex="ชาย", place_type="IPD"))
        assert fields["gender_code"] == 1
        assert fields["ward"] == "ศัลยกรรม"

    def test_trims_spaces_around_columns(self, parser):
        line = " | ".join(_line().split("|"))
        assert parser.parse_line("LN600000001.TXT", line)["hn"] == "0012345"

    def test_wrong_number_of_columns(self, parser):
        with pytest.raises(ValueError, match="13 columns"):
            parser.parse_line("LN600000001.TXT", _line(extra_cols=("extra",)))

    def test_labno_must_match_the_file_name(self, parser):
        with pytest.raises(ValueError, match="does not match"):
            parser.parse_line("LN600000002.TXT", _line(labno="600000001"))

    def test_birth_date_must_be_iso(self, parser):
        with pytest.raises(ValueError, match="yyyy-mm-dd"):
            parser.parse_line("LN600000001.TXT", _line(birth="10/09/2504"))

    def test_empty_birth_date_is_allowed(self, parser):
        assert parser.parse_line("LN600000001.TXT", _line(birth=""))["birthday"] == ""


class TestLoader:
    def test_missing_parser_is_none(self, tmp_path):
        assert load_parser(tmp_path / "his_file_parser.py") is None

    def test_parser_without_parse_line_is_none(self, tmp_path):
        path = tmp_path / "his_file_parser.py"
        path.write_text("FILENAME_PATTERN = r'^LN\\d+\\.TXT$'\n", encoding="utf-8")
        assert load_parser(path) is None

    def test_broken_parser_is_none(self, tmp_path):
        path = tmp_path / "his_file_parser.py"
        path.write_text("def parse_line(:\n", encoding="utf-8")
        assert load_parser(path) is None

    def test_pattern_string_is_compiled_ignoring_case(self, tmp_path):
        path = tmp_path / "his_file_parser.py"
        path.write_text(
            "FILENAME_PATTERN = r'^LN\\d+\\.TXT$'\n"
            "def parse_line(filename, line):\n    return {}\n",
            encoding="utf-8",
        )
        parser = load_parser(path)
        assert parser is not None and parser.filename_pattern.match("ln1.txt")

    def test_version_changes_with_the_source(self, tmp_path):
        path = tmp_path / "his_file_parser.py"
        body = "FILENAME_PATTERN = r'^LN\\d+\\.TXT$'\ndef parse_line(filename, line):\n    return {}\n"
        path.write_text(body, encoding="utf-8")
        first = load_parser(path).version
        mtime_ns = path.stat().st_mtime_ns
        path.write_text(body + "# fixed\n", encoding="utf-8")
        # The loader re-reads on an mtime change; make sure there is one.
        os.utime(path, ns=(mtime_ns + 1_000_000_000, mtime_ns + 1_000_000_000))
        assert load_parser(path).version != first
