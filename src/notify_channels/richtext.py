"""Dependency-free rich-text helpers: a safe Markdown subset to HTML, and HTML to plain text.

Supported Markdown subset:

* ATX headings (``#`` .. ``######``), paragraphs (blank-line separated; single newlines become ``<br>``)
* ``**bold**``/``__bold__``, ``*italic*``/``_italic_``, ``***both***``, ``~~strike~~``
* inline code (`` `code` ``) and fenced code blocks (```` ``` ```` or ``~~~``, optional language)
* unordered (``-``/``*``/``+``) and ordered (``1.``/``1)``) lists (flat), horizontal rules
* links ``[label](url)``; only ``http``, ``https`` and ``mailto`` URLs become links, other
  schemes (``javascript:``, ``data:``...) render as the plain label

All text is HTML-escaped, so raw HTML in the source is shown literally rather than interpreted.
"""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from typing import List, Match, Optional, Tuple

__all__ = ["markdown_to_html", "html_to_text"]

_SAFE_URL = re.compile(r"(?:https?://|mailto:)[^\s<>\"'`\\\x00-\x1f\x7f]+", re.IGNORECASE)
_PLACEHOLDER = re.compile(r"\x00(\d+)\x00")
_CODE_SPAN = re.compile(r"(`+)(.+?)(?<!`)\1(?!`)", re.DOTALL)
_LINK = re.compile(r"\[([^\[\]\n]+)\]\(\s*((?:[^()\s]|\([^()\s]*\))+)\s*\)")
_EMPHASIS: Tuple[Tuple["re.Pattern[str]", str, str], ...] = (
    (re.compile(r"\*\*\*(?=\S)(.+?)(?<=\S)\*\*\*", re.DOTALL), "<strong><em>", "</em></strong>"),
    (re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", re.DOTALL), "<strong>", "</strong>"),
    (re.compile(r"(?<!\w)__(?=\S)(.+?)(?<=\S)__(?!\w)", re.DOTALL), "<strong>", "</strong>"),
    (re.compile(r"~~(?=\S)(.+?)(?<=\S)~~", re.DOTALL), "<del>", "</del>"),
    (re.compile(r"\*(?=[^\s*])(.+?)(?<=[^\s*])\*", re.DOTALL), "<em>", "</em>"),
    (re.compile(r"(?<!\w)_(?=[^\s_])(.+?)(?<=[^\s_])_(?!\w)", re.DOTALL), "<em>", "</em>"),
)

_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*([^\s`]*)[^`]*$")
_HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$")
_HR = re.compile(r"^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
_UL_ITEM = re.compile(r"^[ \t]*[-*+][ \t]+(.*)$")
_OL_ITEM = re.compile(r"^[ \t]*(\d{1,9})[.)][ \t]+(.*)$")
_LANG = re.compile(r"[A-Za-z0-9_+#.-]+")


class _InlineRenderer:
    """Renders inline Markdown. Finished HTML fragments are stashed behind ``\\x00N\\x00``
    placeholders so later passes can neither re-escape them nor match across them."""

    def __init__(self) -> None:
        self._stash: List[str] = []

    def _keep(self, fragment: str) -> str:
        self._stash.append(fragment)
        return f"\x00{len(self._stash) - 1}\x00"

    def render(self, text: str) -> str:
        text = _CODE_SPAN.sub(self._code, text)
        text = _LINK.sub(self._link, text)
        text = self._emphasis(html.escape(text, quote=False))
        while _PLACEHOLDER.search(text):
            text = _PLACEHOLDER.sub(lambda m: self._stash[int(m.group(1))], text)
        return text

    def _code(self, match: Match[str]) -> str:
        content = match.group(2)
        if content.strip():
            content = content.strip()
        return self._keep(f"<code>{html.escape(content, quote=False)}</code>")

    def _link(self, match: Match[str]) -> str:
        label = self._emphasis(html.escape(match.group(1), quote=False))
        url = match.group(2)
        if not _SAFE_URL.fullmatch(url):
            return self._keep(label)
        return self._keep(f'<a href="{html.escape(url, quote=True)}">{label}</a>')

    def _emphasis(self, text: str, start: int = 0) -> str:
        for index in range(start, len(_EMPHASIS)):
            pattern, open_tag, close_tag = _EMPHASIS[index]
            text = pattern.sub(
                lambda m: self._keep(open_tag + self._emphasis(m.group(1), index + 1) + close_tag), text
            )
        return text


def _inline(text: str) -> str:
    return _InlineRenderer().render(text).replace("\n", "<br>\n")


def markdown_to_html(source: str) -> str:
    """Convert the supported Markdown subset to an HTML fragment (see module docs)."""
    if not isinstance(source, str):
        raise TypeError("source must be a string")
    lines = source.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "\ufffd").split("\n")
    out: List[str] = []
    paragraph: List[str] = []

    def flush_paragraph() -> None:
        if paragraph:
            out.append(f"<p>{_inline(chr(10).join(paragraph))}</p>")
            paragraph.clear()

    i = 0
    while i < len(lines):
        line = lines[i]
        fence = _FENCE.match(line)
        if fence:
            flush_paragraph()
            marker = fence.group(1)
            closing = re.compile(rf"^ {{0,3}}{re.escape(marker[0])}{{{len(marker)},}}[ \t]*$")
            body: List[str] = []
            i += 1
            while i < len(lines) and not closing.match(lines[i]):
                body.append(lines[i])
                i += 1
            i += 1
            lang = fence.group(2)
            attr = f' class="language-{html.escape(lang)}"' if lang and _LANG.fullmatch(lang) else ""
            out.append(f"<pre><code{attr}>{html.escape(chr(10).join(body), quote=False)}</code></pre>")
            continue
        if not line.strip():
            flush_paragraph()
            i += 1
            continue
        if _HR.match(line):
            flush_paragraph()
            out.append("<hr>")
            i += 1
            continue
        heading = _HEADING.match(line)
        if heading:
            flush_paragraph()
            level = len(heading.group(1))
            out.append(f"<h{level}>{_inline(heading.group(2))}</h{level}>")
            i += 1
            continue
        if _UL_ITEM.match(line) or _OL_ITEM.match(line):
            flush_paragraph()
            i = _parse_list(lines, i, out)
            continue
        paragraph.append(line)
        i += 1
    flush_paragraph()
    return "\n".join(out)


def _parse_list(lines: List[str], i: int, out: List[str]) -> int:
    ordered = _UL_ITEM.match(lines[i]) is None
    item_re = _OL_ITEM if ordered else _UL_ITEM
    items: List[List[str]] = []
    start: Optional[int] = None
    while i < len(lines):
        line = lines[i]
        match = item_re.match(line)
        if match and not _HR.match(line):
            if ordered:
                if start is None:
                    start = int(match.group(1))
                items.append([match.group(2)])
            else:
                items.append([match.group(1)])
        elif items and line[:1] in (" ", "\t") and line.strip() and not (_UL_ITEM.match(line) or _OL_ITEM.match(line)):
            items[-1].append(line.strip())
        else:
            break
        i += 1
    tag = "ol" if ordered else "ul"
    attr = f' start="{start}"' if ordered and start not in (None, 1) else ""
    rendered = "".join(f"<li>{_inline(chr(10).join(item))}</li>" for item in items)
    out.append(f"<{tag}{attr}>{rendered}</{tag}>")
    return i


# Spaces/tabs inside <pre> are swapped for these sentinels so line stripping keeps indentation.
_PRE_SPACE, _PRE_TAB = "\x01", "\x02"


class _TextExtractor(HTMLParser):
    _PARAGRAPH = frozenset(
        "address article aside blockquote dl footer h1 h2 h3 h4 h5 h6 header hr ol p pre section table ul".split()
    )
    _LINE = frozenset({"br", "dd", "div", "dt", "li", "tr"})
    _SKIP = frozenset({"head", "script", "style", "template"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: List[str] = []
        self._skip = 0
        self._pre = 0
        self._links: List[Tuple[Optional[str], int]] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        if tag in self._SKIP:
            self._skip += 1
            return
        if tag in self._PARAGRAPH:
            self.parts.append("\n\n")
        elif tag in self._LINE:
            self.parts.append("\n")
        if tag == "pre":
            self._pre += 1
        elif tag == "li":
            self.parts.append("- ")
        elif tag == "a":
            self._links.append((dict(attrs).get("href"), len(self.parts)))

    def handle_startendtag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        if tag not in self._SKIP:
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP:
            self._skip = max(0, self._skip - 1)
            return
        if tag == "pre":
            self._pre = max(0, self._pre - 1)
        elif tag == "a" and self._links:
            href, start = self._links.pop()
            label = "".join(self.parts[start:]).strip()
            if href and _SAFE_URL.fullmatch(href) and href not in label:
                self.parts.append(f" ({href})")
        if tag in self._PARAGRAPH:
            self.parts.append("\n\n")
        elif tag in ("div", "tr", "dd", "dt"):
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        data = data.replace(_PRE_SPACE, "").replace(_PRE_TAB, "")
        if self._pre:
            self.parts.append(data.replace(" ", _PRE_SPACE).replace("\t", _PRE_TAB))
        else:
            self.parts.append(re.sub(r"\s+", " ", data))


def html_to_text(source: str) -> str:
    """Best-effort plain-text rendering of HTML (for ``text/plain`` fallbacks)."""
    parser = _TextExtractor()
    parser.feed(source)
    parser.close()
    text = "\n".join(line.strip() for line in "".join(parser.parts).split("\n"))
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text.replace(_PRE_SPACE, " ").replace(_PRE_TAB, "\t")
