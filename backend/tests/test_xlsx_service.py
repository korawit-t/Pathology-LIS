"""app/services/xlsx_service.py: text stays text, numbers stay numbers.

openpyxl turns any string that starts with "=" into a formula, so a diagnosis
or a patient name that starts that way ran in the reader's Excel.
"""

import io

import pytest
from openpyxl import load_workbook

from app.services.xlsx_service import Column, build_table_workbook

FORMULA = '=HYPERLINK("http://example.test","open")'


def _sheet(value, *, as_text=False, **overrides):
    """Render one column holding `value`; returns (worksheet, its data cell)."""
    fields = dict(
        title="Report",
        criteria=[("Term", "x")],
        columns=[Column("Value", lambda row: row, as_text=as_text)],
        rows=[value],
    )
    fields.update(overrides)
    ws = load_workbook(io.BytesIO(build_table_workbook(**fields))).active
    header = next(c for row in ws.iter_rows() for c in row if c.value == "Value")
    return ws, ws.cell(row=header.row + 1, column=1)


@pytest.mark.parametrize("as_text", [True, False])
@pytest.mark.parametrize("text", [FORMULA, "+1+1", "-Adenocarcinoma", "@SUM(A1)", "=1+1"])
def test_text_that_looks_like_a_formula_is_written_as_text(text, as_text):
    _, cell = _sheet(text, as_text=as_text)

    assert cell.data_type == "s"
    assert cell.value == text
    # Without it Excel re-reads the text as a formula the first time someone
    # edits the cell.
    assert cell.quotePrefix


def test_an_error_code_typed_as_text_is_text():
    _, cell = _sheet("#N/A")

    assert cell.data_type == "s"


@pytest.mark.parametrize("number", [-5, -1.25, 0, 12])
def test_numbers_stay_numbers(number):
    _, cell = _sheet(number)

    assert cell.data_type == "n"
    assert cell.value == number


def test_ordinary_text_is_left_as_it_was():
    _, cell = _sheet("0012345", as_text=True)

    assert cell.value == "0012345"
    assert cell.number_format == "@"
    assert not cell.quotePrefix


def test_nothing_else_on_the_sheet_becomes_a_formula():
    ws, _ = _sheet(
        "ok",
        title=FORMULA,
        criteria=[(FORMULA, FORMULA)],
        columns=[Column("Value", lambda row: row), Column(FORMULA, lambda row: row)],
        footnotes=[FORMULA],
    )

    cells = [c for row in ws.iter_rows() for c in row if c.value == FORMULA]
    assert len(cells) == 5
    assert {c.data_type for c in cells} == {"s"}
