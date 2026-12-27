import html
import time
from datetime import datetime

import pytest

from app.utils.html_text import (
    clean_report_html,
    has_markup,
    html_or_plain_text_to_lines,
    html_to_one_line,
    is_blank_html,
    strip_tags,
    text_to_escaped_html_br,
)
from app.utils.report_round_heading import round_heading_html


class TestHtmlOrPlainTextToLines:
    def test_plain_text_passes_through_unchanged(self):
        assert html_or_plain_text_to_lines("Just some prose.") == "Just some prose."

    def test_none_and_empty_return_empty_string(self):
        assert html_or_plain_text_to_lines(None) == ""
        assert html_or_plain_text_to_lines("") == ""

    def test_multiple_paragraphs_become_separate_lines(self):
        assert html_or_plain_text_to_lines("<p>A</p><p>B</p>") == "A\nB"

    def test_decodes_html_entities(self):
        assert html_or_plain_text_to_lines("<p>&amp;</p>") == "&"

    def test_leading_and_trailing_empty_paragraphs_collapse_away(self):
        assert html_or_plain_text_to_lines("<p></p><p>A</p><p></p>") == "A"

    def test_a_string_with_no_angle_bracket_is_never_treated_as_html(self):
        # No '<' anywhere -> fast path, returned verbatim (just trimmed).
        assert html_or_plain_text_to_lines("  margin > 1mm, tumor & stroma  ") == "margin > 1mm, tumor & stroma"


class TestTextToEscapedHtmlBr:
    def test_escapes_ampersand(self):
        assert text_to_escaped_html_br("a & b") == "a &amp; b"

    def test_converts_newlines_to_br(self):
        assert text_to_escaped_html_br("line1\nline2") == "line1<br/>line2"

    def test_escapes_angle_brackets(self):
        assert text_to_escaped_html_br("<script>") == "&lt;script&gt;"


# What a front desk, a gross room or an analyser types: plain text with a "<".
TYPED = [
    "CEA<normal, CA19-9 >1000 U/mL",
    "Mass <Rt breast> 3 cm, r/o CA",
    "AST<ALT, firm nodule",
    "tumor <5 mm and margin >2 mm",
    "a<b & c>d",
    "Hx <s/p TAH> 2024",
    "<b 3 cm and >5 cm",
]


class TestTypedLessThan:
    """A "<" nobody meant as a tag, which every reader of it used to drop up to
    the next ">"."""

    @pytest.mark.parametrize("typed", TYPED)
    def test_is_text_for_every_reader(self, typed):
        assert not has_markup(typed)
        assert html_or_plain_text_to_lines(typed) == typed
        assert html_to_one_line(typed) == typed
        assert strip_tags(typed) == typed
        assert not is_blank_html(typed)

    @pytest.mark.parametrize("typed", TYPED)
    def test_prints_as_typed(self, typed):
        assert html.unescape(clean_report_html(typed)) == typed
        assert "<" not in clean_report_html(typed)

    @pytest.mark.parametrize("typed", TYPED)
    def test_inside_the_editors_html_too(self, typed):
        assert html_or_plain_text_to_lines(f"<p><strong>Dx</strong></p><p>{typed}</p>") == f"Dx\n{typed}"

    def test_an_emptied_editor_is_blank(self):
        for raw in (None, "", "  ", "<p></p>", "<p><br></p>", "<p>&nbsp;</p>", "<style>p{}</style>"):
            assert is_blank_html(raw), raw


class TestCleanReportHtml:
    def test_keeps_the_editors_formatting(self):
        for raw in (
            '<p>IDC, <strong>grade 3</strong> <em>x</em> <u>y</u> <s>z</s></p>',
            '<p style="text-align: center;">Centred</p>',
            '<h2>Head</h2><ul><li><p>a</p></li><li><p>b</p></li></ul>',
            '<ol start="3"><li><p>a</p></li></ol>',
            '<table><tbody><tr><td colspan="2" rowspan="1">a</td></tr></tbody></table>',
            'HER2<sup>+</sup> 5 &lt; 6 &amp; 7 &#8805; 1',
        ):
            assert clean_report_html(raw) == raw

    def test_keeps_what_the_report_builders_write(self):
        heading = round_heading_html(["Revised"], datetime(2026, 12, 27, 9, 0), "Revised", "CEA <5 & up")
        cleaned = clean_report_html(heading)

        assert html_or_plain_text_to_lines(cleaned) == html_or_plain_text_to_lines(heading)
        for part in ('class="report-round-heading"', "margin-top: 12px;", "font-size: 13px;", "color: #666;"):
            assert part in cleaned

    def test_removes_what_could_change_the_rest_of_the_report(self):
        raw = (
            "Breast mass<style>.diagnosis-box *{font-size:0}</style><script>x()</script><!-- c -->"
            "<div class='watermark cancelled' style='position:absolute;top:0;margin:-20px'>CANCELLED</div>"
            "<img src='file:///etc/passwd'><a href='http://x'>link</a><b onclick='x()'>bold</b>"
        )
        assert clean_report_html(raw) == "Breast mass<div>CANCELLED</div>link<b>bold</b>"

    def test_a_comment_ends_where_a_browser_ends_it(self):
        raw = "Mass<!-- a --!> 3 cm<!-- b -->, hard"
        assert clean_report_html(raw) == "Mass 3 cm, hard"
        assert html_to_one_line(raw) == "Mass 3 cm, hard"

    @pytest.mark.parametrize(
        "raw",
        ["Mass<style>.a{} never closed", "Mass <!-- never closed", "Mass <script> never closed"],
    )
    def test_shows_what_a_browser_would_hide_everything_after(self, raw):
        assert html.unescape(clean_report_html(raw)) == raw
        assert html_or_plain_text_to_lines(raw) == raw

    @pytest.mark.parametrize(
        ("raw", "cleaned"),
        [
            ("<s>struck <b>all", "<s>struck <b>all</b></s>"),
            ("</div></td></tr></table>x", "x"),
            ("<b>x<p>y</b>z</p>", "<b>x<p>y</p></b>z"),
            ("<p>a<ul><li>b<li>c</ul>d", "<p>a</p><ul><li>b</li><li>c</li></ul>d"),
            ("<table><tr><td><div>x</table>y", "<table><tr><td><div>x</div></td></tr></table>y"),
            ("<td>loose</td>", "loose"),
        ],
    )
    def test_every_tag_ends_inside_the_text(self, raw, cleaned):
        assert clean_report_html(raw) == cleaned

    def test_keeps_only_styles_of_the_text_itself(self):
        def style(value):
            return clean_report_html(f'<span style="{value}">x</span>')

        assert style("color: #f00; font-size: 12px") == '<span style="color: #f00; font-size: 12px;">x</span>'
        for value in (
            "font-size: 0", "font-size: 400px", "color: transparent", "display: none", "position: fixed",
            "margin-top: -40px", "background: url(http://x)", "opacity: 0", "visibility: hidden",
            "line-height: 0", "color: red}body{display:none",
        ):
            assert style(value) == "<span>x</span>", value

    def test_cleaning_twice_changes_nothing(self):
        for raw in [*TYPED, "<p>a<br>b</p>", "<b>x<p>y</b>z</p>", "R&D &lt;5 a&section b", "<ol type='a'><li>x"]:
            once = clean_report_html(raw)
            assert clean_report_html(once) == once

    def test_empty_values_come_back_as_they_are(self):
        assert clean_report_html(None) is None
        assert clean_report_html("") == ""

    def test_very_deep_or_very_long_text_is_quick(self):
        # Nested and unclosed tags are where a cleaner can take minutes.
        started = time.perf_counter()
        for raw in ("<b>" * 20000 + "x", "<!--" * 50000, "<b a=" * 40000, "<table><tr><td>" * 2000 + "</div>" * 2000):
            clean_report_html(raw)
        assert time.perf_counter() - started < 5
        assert html_or_plain_text_to_lines(clean_report_html("<b>" * 20000 + "x")) == "x"
