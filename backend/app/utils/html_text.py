"""Report text, which is HTML from the editors or plain text from a form, with
nothing on record to say which.

Both go into the report templates unescaped ({{ var | safe }}). That made an
HTML tag out of "CEA<normal, CA19-9 >1000 U/mL", which then printed as
"CEA1000 U/mL", and let a <style> typed into the clinical history restyle a
signed report. So a "<" counts as a tag only when it starts one the editors
write (or an imported report may hold); any other is a character someone typed.
frontend/src/utils/sanitize.ts draws the same line for the screens.
"""

import html
import re

_BLOCK_TAGS = {"p", "div", "li", "br", "hr", "tr", "blockquote", "pre", "h1", "h2", "h3", "h4", "h5", "h6"}
_CELL_TAGS = {"td", "th"}
_TABLE_TAGS = {"table", "thead", "tbody", "tfoot", "tr", "td", "th"}
_VOID_TAGS = {"br", "hr"}

# Formatting a report may carry.
_KEPT_TAGS = _BLOCK_TAGS | _TABLE_TAGS | {
    "b", "strong", "i", "em", "u", "s", "del", "strike", "sub", "sup", "small", "code", "span", "ul", "ol",
}
# Seen in text pasted from Word or exported by an older system: the tag goes,
# the words in it stay.
_UNWRAPPED_TAGS = {"a", "font", "center", "big", "tt", "img", "col", "colgroup", "caption", "o:p"}

_ATTR = (
    r"""\s+(?:[a-z_:][-\w:.]*\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'=<>`]+)"""
    r"""|(?:nowrap|noshade|compact|reversed)(?=[\s/>]))"""
)
_NAMES = "|".join(sorted(_KEPT_TAGS | _UNWRAPPED_TAGS, key=len, reverse=True))
_FLAGS = re.IGNORECASE | re.ASCII
_TAG = re.compile(rf"<(?P<end>/?)(?P<name>{_NAMES})(?P<attrs>(?:{_ATTR})*)\s*/?>", _FLAGS)

# Never shown by a browser, so not text either: (start, end) of each. Browsers
# also end a comment at "--!>"; missing that hid the text up to the next "-->".
_HIDDEN = (
    (re.compile(r"<!--"), re.compile(r"--!?>")),
    (re.compile(rf"<style(?:{_ATTR})*\s*>", _FLAGS), re.compile(r"</style\s*>", _FLAGS)),
    (re.compile(rf"<script(?:{_ATTR})*\s*>", _FLAGS), re.compile(r"</script\s*>", _FLAGS)),
)

_BARE_AMPERSAND = re.compile(r"&(?!#\d+;|#x[0-9a-f]+;|[a-z][a-z0-9]*;)", _FLAGS)


def _without_hidden(raw: str) -> str:
    """``raw`` less its comments, style sheets and scripts. One that is never
    closed stays as text: a browser would hide everything after it."""
    for start, end in _HIDDEN:
        kept, pos = [], 0
        while (opened := start.search(raw, pos)) and (closed := end.search(raw, opened.end())):
            kept.append(raw[pos : opened.start()])
            pos = closed.end()
        kept.append(raw[pos:])
        raw = "".join(kept)
    return raw


def has_markup(raw: str | None) -> bool:
    """Whether ``raw`` holds a tag, rather than text with a "<" in it."""
    return bool(raw) and "<" in raw and bool(_TAG.search(raw) or raw != _without_hidden(raw))


def strip_tags(raw: str, replacement: str = "") -> str:
    """``raw`` with its tags replaced. Entities stay as they are."""
    if not has_markup(raw):
        return raw
    return _TAG.sub(replacement, _without_hidden(raw))


def is_blank_html(raw: str | None) -> bool:
    """Whether nothing would be seen — an emptied editor still saves "<p></p>"."""
    return not html.unescape(strip_tags(raw or "")).strip()


def html_or_plain_text_to_lines(raw: str | None) -> str:
    """Plain text with real line breaks, from either kind of value. HTML is
    decoded, one line per paragraph; plain text comes back as it was typed."""
    if not raw:
        return ""
    if not has_markup(raw):
        return raw.strip()

    def as_text(tag: re.Match) -> str:
        name = tag["name"].lower()
        if name in _BLOCK_TAGS:
            return "\n"
        return " " if name in _CELL_TAGS else ""

    text = html.unescape(_TAG.sub(as_text, _without_hidden(raw)))
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())


def html_to_one_line(raw: str | None) -> str:
    """The words alone, for a prompt, a table cell or a comparison."""
    return " ".join(html_or_plain_text_to_lines(raw).split())


def escape_text(text: str | None) -> str:
    """A plain-text value for use inside report HTML."""
    return html.escape(text or "", quote=False)


def text_to_escaped_html_br(text: str) -> str:
    """Escape a plain-text string for safe interpolation into a `| safe`
    Jinja2/WeasyPrint HTML context, converting real line breaks to <br/>.
    """
    return escape_text(text).replace("\n", "<br/>")


# ── Formatting a report may carry ────────────────────────────────────────────

# The one class the builders write (app/utils/report_round_heading.py). The
# templates' own classes stay out: "watermark cancelled" would stamp the page.
_CLASSES = {"report-round-heading"}

_LENGTH = r"(?:0|\d{1,2}(?:\.\d+)?(?:px|pt)|[0-3](?:\.\d+)?r?em)"
_COLOR = r"(?:#[0-9a-f]{3}|#[0-9a-f]{6}|rgb\(\s*\d{1,3}\s*(?:,\s*\d{1,3}\s*){2}\)|(?!transparent)[a-z]+)"
_BORDER = rf"(?:0|none|(?:[0-4](?:\.\d+)?px\s+)?(?:solid|dashed|dotted|double)(?:\s+{_COLOR})?)"
_BOX = rf"{_LENGTH}(?:\s+{_LENGTH}){{0,3}}"
# What a style may set, and to what. None of these reaches past the text it is
# on: nothing is positioned, overlaid or pulled up over another section.
_STYLES = {
    prop: re.compile(rf"{value}\Z", re.IGNORECASE)
    for prop, value in {
        **dict.fromkeys(("margin", "padding"), _BOX),
        **dict.fromkeys((f"{box}-{side}" for box in ("margin", "padding") for side in ("top", "right", "bottom", "left")), _LENGTH),
        **dict.fromkeys(("border", "border-top", "border-right", "border-bottom", "border-left"), _BORDER),
        **dict.fromkeys(("color", "background-color"), _COLOR),
        "border-collapse": r"(?:collapse|separate)",
        "display": r"inline",
        "font-size": r"(?:[89]|[1-3]\d)(?:\.\d+)?(?:px|pt)",
        "font-style": r"(?:normal|italic|oblique)",
        "font-weight": r"(?:normal|bold|bolder|lighter|[1-9]00)",
        "line-height": r"(?:normal|[1-3](?:\.\d+)?)",
        "text-align": r"(?:left|right|center|justify)",
        "text-decoration": r"(?:none|underline|line-through)",
        "vertical-align": r"(?:top|middle|bottom|baseline|sub|super)",
        "white-space": r"(?:normal|pre-line|pre-wrap)",
    }.items()
}
_ATTR_PARTS = re.compile(r"""([a-z_:][-\w:.]*)\s*=\s*("[^"]*"|'[^']*'|[^\s"'=<>`]+)""", re.IGNORECASE)

# A list, heading, table… cannot sit in a paragraph: it ends the paragraph.
_ENDS_PARAGRAPH = (_BLOCK_TAGS - {"br", "tr"}) | {"ul", "ol", "table"}
_ROW_GROUPS = {"thead", "tbody", "tfoot"}
# The table tags each one goes straight into.
_TABLE_PARENTS = {
    **dict.fromkeys(_ROW_GROUPS, {"table"}),
    "tr": _ROW_GROUPS | {"table"},
    **dict.fromkeys(_CELL_TAGS, _ROW_GROUPS | {"table", "tr"}),
}
# Deeper than any report goes. Past it the words stay and the tag goes.
_MAX_DEPTH = 50


def _clean_style(style: str) -> str:
    kept = []
    for declaration in style.split(";"):
        prop, _, value = declaration.partition(":")
        prop, value = prop.strip().lower(), value.strip()
        if prop in _STYLES and _STYLES[prop].match(value):
            kept.append(f"{prop}: {value};")
    return " ".join(kept)


def _clean_attrs(name: str, attrs: str) -> str:
    kept = []
    for attr, value in _ATTR_PARTS.findall(attrs):
        attr = attr.lower()
        if value[0] in "\"'":
            value = value[1:-1]
        value = html.unescape(value).strip()
        if attr == "style":
            value = _clean_style(value)
        elif attr == "class":
            value = " ".join(c for c in value.split() if c in _CLASSES)
        elif not (
            (attr in ("colspan", "rowspan") and name in _CELL_TAGS and re.fullmatch(r"[1-9]\d?", value))
            or (attr == "start" and name == "ol" and re.fullmatch(r"\d{1,4}", value))
            or (attr == "type" and name == "ol" and value in ("1", "a", "A", "i", "I"))
        ):
            continue
        if value:
            kept.append(f' {attr}="{html.escape(value)}"')
    return "".join(kept)


def clean_report_html(raw: str | None) -> str | None:
    """``raw`` as it may go into a report unescaped: the editors' formatting
    and nothing else. Any other "<" or "&" prints as the character it is, and
    every tag is closed in here, so the value cannot reach past its own place
    on the page. Cleaning twice changes nothing."""
    if not raw:
        return raw
    text = _without_hidden(raw)
    out: list[str] = []
    open_tags: list[str] = []

    def add_text(piece: str) -> None:
        out.append(_BARE_AMPERSAND.sub("&amp;", piece).replace("<", "&lt;").replace(">", "&gt;"))

    def last_open(names, start: int = 0) -> int:
        return max((i for i, t in enumerate(open_tags) if i >= start and t in names), default=-1)

    def close_from(index: int) -> None:
        while len(open_tags) > index:
            out.append(f"</{open_tags.pop()}>")

    pos = 0
    for tag in _TAG.finditer(text):
        add_text(text[pos : tag.start()])
        pos = tag.end()
        name = tag["name"].lower()
        if name in _UNWRAPPED_TAGS:
            continue
        cell = last_open(_CELL_TAGS)
        if tag["end"] and name != "br":  # browsers read </br> as <br>
            # A stray end tag goes, and one in a table cell ends nothing outside it.
            index = last_open({name}, 0 if name in _TABLE_TAGS else cell + 1)
            if index >= 0:
                close_from(index)
            continue

        # Browsers end some tags by themselves when the next one starts. Doing
        # it here keeps the end tags written below matched to what is open.
        in_table = last_open(_TABLE_TAGS)
        if name in _TABLE_PARENTS:
            if in_table < 0:
                continue
            close_from(last_open(_TABLE_PARENTS[name]) + 1)
        elif in_table > cell:
            continue  # loose in a table, outside its cells
        else:
            paragraph = last_open({"p"}, cell + 1)
            if name in _ENDS_PARAGRAPH and paragraph >= 0:
                close_from(paragraph)
            item = last_open({"li"}, cell + 1)
            if name == "li" and item > last_open({"ul", "ol"}):
                close_from(item)

        attrs = _clean_attrs(name, tag["attrs"])
        if name in _VOID_TAGS:
            out.append(f"<{name}{attrs}/>")
        elif len(open_tags) < _MAX_DEPTH:
            out.append(f"<{name}{attrs}>")
            open_tags.append(name)
    add_text(text[pos:])
    close_from(0)
    return "".join(out)
