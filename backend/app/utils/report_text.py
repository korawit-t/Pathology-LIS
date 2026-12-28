"""Comparing report text by its words rather than its markup.

The editor may re-wrap text nobody touched, so two saves of the same report can
differ in their HTML alone.
"""

import html
from typing import Any

from app.utils.html_text import strip_tags


def words(value: Any) -> Any:
    """``value`` without markup or spacing. Anything but text is itself, and
    None counts as empty. "<5 mm and >3 mm" and "<inferior margin>" are text:
    taking them for a tag would hide a change to them."""
    if isinstance(value, str):
        return " ".join(html.unescape(strip_tags(value, " ")).split())
    return "" if value is None else value


def text_changed(row, update: dict, fields) -> bool:
    """Whether ``update`` gives ``row`` other words in any of ``fields``."""
    return any(f in update and words(update[f]) != words(getattr(row, f)) for f in fields)
