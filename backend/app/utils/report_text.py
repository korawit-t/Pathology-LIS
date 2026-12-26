"""Comparing report text by its words rather than its markup.

The editor may re-wrap text nobody touched, so two saves of the same report can
differ in their HTML alone.
"""

import html
import re
from typing import Any

# A tag starts with a letter or a slash. "<5 mm and >3 mm" is text, and
# treating it as a tag would hide a change to the measurement.
_TAG = re.compile(r"</?[A-Za-z][^>]*>|<!--.*?-->", re.DOTALL)


def words(value: Any) -> Any:
    """``value`` without markup or spacing. Anything but text is itself, and
    None counts as empty."""
    if isinstance(value, str):
        return " ".join(html.unescape(_TAG.sub(" ", value)).split())
    return "" if value is None else value


def text_changed(row, update: dict, fields) -> bool:
    """Whether ``update`` gives ``row`` other words in any of ``fields``."""
    return any(f in update and words(update[f]) != words(getattr(row, f)) for f in fields)
