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

import bisect
import html
import re
from html.parser import HTMLParser
from typing import Callable, Dict, List, Match, Optional, Tuple

__all__ = ["markdown_to_html", "html_to_text"]

_SAFE_URL = re.compile(r"(?:https?://|mailto:)[^\s<>\"'`\\\x00-\x1f\x7f]+", re.IGNORECASE)
_PLACEHOLDER = re.compile(r"\x00(\d+)\x00")
_BACKTICK_RUN = re.compile(r"`+")
_LINK = re.compile(r"\[([^\[\]\n]+)\]\(\s*((?:[^()\s]|\([^()\s]*\))+)\s*\)")


def _is_word(ch: str) -> bool:
    return ch.isalnum() or ch == "_"


class _Delimiter:
    """An emphasis rule ``DELIM inner DELIM`` (inner non-empty, never starting/ending with
    whitespace or any char in ``edge``; ``intraword=False`` forbids word chars just outside).

    Matching is equivalent to the lazy regex ``DELIM(?=..)(.+?)(?<=..)DELIM`` applied left to
    right, but runs in O(n log n): all valid closer positions are found in one pass and the
    nearest one after each opener is located by binary search, so unmatched delimiters cannot
    cause backtracking blow-ups.
    """

    def __init__(self, delim: str, open_tag: str, close_tag: str, *, edge: str = "", intraword: bool = True) -> None:
        self.delim = delim
        self.open_tag = open_tag
        self.close_tag = close_tag
        self.edge = edge
        self.intraword = intraword

    def _inner_edge_ok(self, ch: str) -> bool:
        return not ch.isspace() and ch not in self.edge

    def _closers(self, text: str) -> List[int]:
        size, positions, start = len(self.delim), [], text.find(self.delim, 1)
        while start != -1:
            after = start + size
            if self._inner_edge_ok(text[start - 1]) and (
                self.intraword or after == len(text) or not _is_word(text[after])
            ):
                positions.append(start)
            start = text.find(self.delim, start + 1)
        return positions

    def sub(self, text: str, render: Callable[[str], str]) -> str:
        if self.delim not in text:
            return text
        size, closers = len(self.delim), self._closers(text)
        out: List[str] = []
        i = last = 0
        while True:
            i = text.find(self.delim, i)
            if i == -1:
                break
            inner_start = i + size
            if (
                inner_start < len(text)
                and self._inner_edge_ok(text[inner_start])
                and (self.intraword or i == 0 or not _is_word(text[i - 1]))
            ):
                k = bisect.bisect_left(closers, inner_start + 1)
                if k < len(closers):
                    end = closers[k]
                    out.append(text[last:i])
                    out.append(render(text[inner_start:end]))
                    i = last = end + size
                    continue
                # No closer beyond this opener means none beyond any later opener either.
                break
            i += 1
        out.append(text[last:])
        return "".join(out)


_EMPHASIS: Tuple[_Delimiter, ...] = (
    _Delimiter("***", "<strong><em>", "</em></strong>"),
    _Delimiter("**", "<strong>", "</strong>"),
    _Delimiter("__", "<strong>", "</strong>", intraword=False),
    _Delimiter("~~", "<del>", "</del>"),
    _Delimiter("*", "<em>", "</em>", edge="*"),
    _Delimiter("_", "<em>", "</em>", edge="_", intraword=False),
)

_FENCE_OPEN = re.compile(r" {0,3}(`{3,}|~{3,})")
_HEADING = re.compile(r" {0,3}(#{1,6})[ \t]+(.*)")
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
        text = self._code_spans(text)
        text = _LINK.sub(self._link, text)
        text = self._emphasis(html.escape(text, quote=False))
        while _PLACEHOLDER.search(text):
            text = _PLACEHOLDER.sub(lambda m: self._stash[int(m.group(1))], text)
        return text

    def _code_spans(self, text: str) -> str:
        """Replace code spans in linear time: a backtick run opens a span that is closed by the
        next run of exactly the same length; runs without such a partner stay literal."""
        runs = [(m.start(), m.end() - m.start()) for m in _BACKTICK_RUN.finditer(text)]
        if not runs:
            return text
        by_length: Dict[int, List[int]] = {}
        for index, (_, length) in enumerate(runs):
            by_length.setdefault(length, []).append(index)
        cursor = {length: 0 for length in by_length}
        out: List[str] = []
        last = k = 0
        while k < len(runs):
            start, length = runs[k]
            same, pos = by_length[length], cursor[length]
            while pos < len(same) and same[pos] <= k:
                pos += 1
            cursor[length] = pos
            if pos == len(same):
                k += 1
                continue
            closer = same[pos]
            content = text[start + length : runs[closer][0]]
            if content.strip():
                content = content.strip()
            out.append(text[last:start])
            out.append(self._keep(f"<code>{html.escape(content, quote=False)}</code>"))
            last = runs[closer][0] + length
            k = closer + 1
        out.append(text[last:])
        return "".join(out)

    def _link(self, match: Match[str]) -> str:
        label = self._emphasis(html.escape(match.group(1), quote=False))
        url = match.group(2)
        if not _SAFE_URL.fullmatch(url):
            return self._keep(label)
        return self._keep(f'<a href="{html.escape(url, quote=True)}">{label}</a>')

    def _emphasis(self, text: str, start: int = 0) -> str:
        for index in range(start, len(_EMPHASIS)):
            rule = _EMPHASIS[index]
            text = rule.sub(
                text,
                lambda inner: self._keep(rule.open_tag + self._emphasis(inner, index + 1) + rule.close_tag),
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
        fence = _FENCE_OPEN.match(line)
        info = line[fence.end():] if fence else ""
        if fence and "`" not in info:
            flush_paragraph()
            marker = fence.group(1)
            closing = re.compile(rf"^ {{0,3}}{re.escape(marker[0])}{{{len(marker)},}}[ \t]*$")
            body: List[str] = []
            i += 1
            while i < len(lines) and not closing.match(lines[i]):
                body.append(lines[i])
                i += 1
            i += 1
            words = info.split(None, 1)
            lang = words[0] if words else ""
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
        content = _heading_text(heading.group(2)) if heading else ""
        if heading and content:
            flush_paragraph()
            level = len(heading.group(1))
            out.append(f"<h{level}>{_inline(content)}</h{level}>")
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


def _heading_text(raw: str) -> str:
    """Heading text without trailing whitespace and an optional closing ``#`` sequence."""
    text = raw.rstrip(" \t")
    without_closing = text.rstrip("#")
    if without_closing != text and without_closing[-1:] in (" ", "\t"):
        text = without_closing.rstrip(" \t")
    return text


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
        if self._skip:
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
        if self._skip:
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
