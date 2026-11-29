"""Cleaning untrusted text before it reaches the LLM, the terminal or a report.

Everything that comes from GitHub (README, description, topics) and
everything the LLM writes back is treated as untrusted.
"""

from __future__ import annotations

import re
import unicodedata

# Hidden text is the usual carrier for prompt injection.
_HTML_COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.S)
_HTML_TAG = re.compile(r"</?[A-Za-z][^>]{0,2000}>")
_MD_IMAGE = re.compile(r"!\[[^\]]{0,500}\]\([^)]{0,2000}\)")
_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)?|[@-Z\\-_])")
_BLANK_LINES = re.compile(r"\n{3,}")

# Zero-width, bidi overrides and other invisible format characters.
_INVISIBLE = {
    *range(0x200B, 0x2010),  # zero-width space .. right-to-left mark
    *range(0x202A, 0x202F),  # bidi embeddings / overrides
    *range(0x2060, 0x2070),  # word joiner, invisible operators, bidi isolates
    0x00AD,                  # soft hyphen
    0x034F,                  # combining grapheme joiner
    0x061C,                  # arabic letter mark
    0x180E,                  # mongolian vowel separator
    0xFEFF,                  # BOM / zero-width no-break space
}


def _is_hidden(ch: str) -> bool:
    cp = ord(ch)
    if cp in _INVISIBLE:
        return True
    if 0xE0000 <= cp <= 0xE007F:  # Unicode "tag" characters: invisible ASCII
        return True
    if 0xFE00 <= cp <= 0xFE0F or 0xE0100 <= cp <= 0xE01EF:  # variation selectors
        return True
    cat = unicodedata.category(ch)
    if cat == "Cc" and ch not in "\n\t":
        return True
    return cat in ("Co", "Cn")  # private use / unassigned


def strip_hidden(text: str) -> str:
    text = _ANSI.sub("", text)
    return "".join(ch for ch in text if not _is_hidden(ch))


def clean_readme(text: str, max_chars: int = 20_000) -> tuple:
    """Return (cleaned_text, was_truncated, removed_hidden_chars).

    Removes HTML comments and tags, markdown images, ANSI escapes and
    invisible Unicode, then truncates. The count of removed hidden
    characters is reported so the caller can flag a suspicious README.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _HTML_COMMENT.sub("", text)
    before = len(text)
    text = strip_hidden(text)
    removed = before - len(text)
    text = _MD_IMAGE.sub("", text)
    text = _HTML_TAG.sub("", text)
    text = _BLANK_LINES.sub("\n\n", text).strip()
    truncated = len(text) > max_chars
    if truncated:
        text = text[:max_chars]
    return text, truncated, removed


_MD_SPECIAL = re.compile(r"([\\`*_\[\]()<>!#|])")
_WS = re.compile(r"\s+")
_URL_SCHEME = re.compile(r"(?i)\b(https?|ftps?|file|javascript|data|mailto|vbscript):")
_WWW = re.compile(r"(?i)\b(www)\.")


def safe_line(text: str, max_len: int = 300) -> str:
    """One line of untrusted text, safe to print to a terminal."""
    text = strip_hidden(str(text))
    text = _WS.sub(" ", text).strip()
    if len(text) > max_len:
        text = text[: max_len - 1].rstrip() + "…"
    return text


def safe_inline(text: str, max_len: int = 300) -> str:
    """One line of untrusted text, safe for a terminal and for Markdown.

    No control characters, no newlines, and Markdown syntax is escaped so
    the text cannot become a link, an image (tracking pixel) or raw HTML.
    """
    text = _MD_SPECIAL.sub(r"\\\1", safe_line(text, max_len))
    # GitHub-flavored Markdown turns bare URLs into links ("autolinks").
    # A zero-width space after the scheme or "www" stops that.
    text = _URL_SCHEME.sub("\\1\u200b:", text)
    return _WWW.sub("\\1\u200b.", text)
