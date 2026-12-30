from __future__ import annotations

import time

import pytest

from notify_channels import html_to_text, markdown_to_html


class TestMarkdownBlocks:
    @pytest.mark.parametrize(
        "source, expected",
        [
            ("# H1", "<h1>H1</h1>"),
            ("###### H6 ##", "<h6>H6</h6>"),
            ("####### seven", "<p>####### seven</p>"),
            ("#no-space", "<p>#no-space</p>"),
            ("line1\nline2", "<p>line1<br>\nline2</p>"),
            ("p1\n\n\np2", "<p>p1</p>\n<p>p2</p>"),
            ("---", "<hr>"),
            ("* * *", "<hr>"),
            ("- a\n- b", "<ul><li>a</li><li>b</li></ul>"),
            ("* a\n+ b", "<ul><li>a</li><li>b</li></ul>"),
            ("1. a\n2) b", "<ol><li>a</li><li>b</li></ol>"),
            ("3. a\n4. b", '<ol start="3"><li>a</li><li>b</li></ol>'),
            ("- a\n  more", "<ul><li>a<br>\nmore</li></ul>"),
            ("- a\n1. b", "<ul><li>a</li></ul>\n<ol><li>b</li></ol>"),
            ("text\n- item", "<p>text</p>\n<ul><li>item</li></ul>"),
            ("# T\nbody", "<h1>T</h1>\n<p>body</p>"),
        ],
    )
    def test_blocks(self, source: str, expected: str) -> None:
        assert markdown_to_html(source) == expected

    def test_fenced_code_block_is_escaped_and_verbatim(self) -> None:
        source = "```python\nif a < b and c > d:\n    print('**x** & <y>')\n```\nafter"
        assert markdown_to_html(source) == (
            '<pre><code class="language-python">if a &lt; b and c &gt; d:\n'
            "    print('**x** &amp; &lt;y&gt;')</code></pre>\n<p>after</p>"
        )

    def test_tilde_fence_and_unterminated_fence(self) -> None:
        assert markdown_to_html("~~~\n# not heading\n~~~") == "<pre><code># not heading</code></pre>"
        assert markdown_to_html("```\nopen <b>") == "<pre><code>open &lt;b&gt;</code></pre>"

    def test_fence_language_is_sanitized(self) -> None:
        assert markdown_to_html('```"><script>\nx\n```') == "<pre><code>x</code></pre>"

    def test_crlf_and_nul(self) -> None:
        assert markdown_to_html("a\r\nb\x00") == "<p>a<br>\nb\ufffd</p>"

    def test_requires_string(self) -> None:
        with pytest.raises(TypeError):
            markdown_to_html(None)  # type: ignore[arg-type]


class TestMarkdownInline:
    @pytest.mark.parametrize(
        "source, expected",
        [
            ("**b** __B__", "<strong>b</strong> <strong>B</strong>"),
            ("*i* _I_", "<em>i</em> <em>I</em>"),
            ("***bi***", "<strong><em>bi</em></strong>"),
            ("~~gone~~", "<del>gone</del>"),
            ("**bold *em* bold**", "<strong>bold <em>em</em> bold</strong>"),
            ("*em **st** em*", "<em>em <strong>st</strong> em</em>"),
            ("snake_case_name", "snake_case_name"),
            ("a * not em * b", "a * not em * b"),
            ("`a<b>` and ``x `y` z``", "<code>a&lt;b&gt;</code> and <code>x `y` z</code>"),
            ("`**raw**`", "<code>**raw**</code>"),
            ("[site](https://example.com/a?b=1&c=2)", '<a href="https://example.com/a?b=1&amp;c=2">site</a>'),
            ("[w](https://en.wikipedia.org/wiki/A_(b))", '<a href="https://en.wikipedia.org/wiki/A_(b)">w</a>'),
            ("[mail](mailto:a@example.com)", '<a href="mailto:a@example.com">mail</a>'),
            ("[**b** l](http://x.y)", '<a href="http://x.y"><strong>b</strong> l</a>'),
            ("a & b < c", "a &amp; b &lt; c"),
        ],
    )
    def test_inline(self, source: str, expected: str) -> None:
        assert markdown_to_html(source) == f"<p>{expected}</p>"


class TestCodeSpanBoundaries:
    @pytest.mark.parametrize(
        "source, expected",
        [
            ("x ```a`", "x ```a`"),
            ("``` `a`", "``` <code>a</code>"),
            ("`a`` b", "`a`` b"),
            ("`` ` ``", "<code>`</code>"),
            ("``a`b``", "<code>a`b</code>"),
            ("`a` `b`", "<code>a</code> <code>b</code>"),
            ("`` `x` `` and `y`", "<code>`x`</code> and <code>y</code>"),
            ("a ```` b", "a ```` b"),
            ("a ` b", "a ` b"),
        ],
    )
    def test_runs_must_match_exact_length(self, source: str, expected: str) -> None:
        assert markdown_to_html(source) == f"<p>{expected}</p>"


class TestLinearTime:
    N = 50_000

    @pytest.mark.parametrize(
        "source",
        [
            "x " + "`" * (N // 2) + " " + "a" * (N // 2),
            "`` ` " * (N // 5),
            "```" + "a" * N + "`",
            "```" + " " * N + "`",
            "*a " * (N // 3),
            "**a " * (N // 4),
            "***a " * (N // 5),
            "~~a " * (N // 4),
            " _a" * (N // 3),
            " __a" * (N // 4),
            "*a* **b** ~~c~~ _d_ " * (N // 20),
            "# a" + " " * N + "x",
            "[a](" * (N // 4),
        ],
        ids=lambda s: repr(s[:12]),
    )
    def test_adversarial_input_is_fast(self, source: str) -> None:
        started = time.perf_counter()
        markdown_to_html(source)
        assert time.perf_counter() - started < 1.0


class TestMarkdownXss:
    @pytest.mark.parametrize(
        "url",
        [
            "javascript:alert(1)",
            "JaVaScRiPt:alert(1)",
            "vbscript:msgbox(1)",
            "data:text/html;base64,PHNjcmlwdD4=",
            "/relative/path",
            "//evil.example.com",
            'https://x.com/"onmouseover="alert(1)',
            "https://x.com/'onclick='alert(1)",
            "https://x.com/<script>",
        ],
    )
    def test_unsafe_link_renders_label_only(self, url: str) -> None:
        out = markdown_to_html(f"[click]({url})")
        assert "<a" not in out and "href" not in out
        assert "click" in out

    @pytest.mark.parametrize(
        "source",
        [
            "<script>alert(1)</script>",
            "<img src=x onerror=alert(1)>",
            '<a href="javascript:alert(1)">x</a>',
            "# <svg onload=alert(1)>",
            "- <iframe src=javascript:alert(1)>",
            "**<b onmouseover=alert(1)>**",
        ],
    )
    def test_raw_html_is_escaped(self, source: str) -> None:
        out = markdown_to_html(source)
        assert "<script" not in out and "<img" not in out and "<svg" not in out
        assert "<iframe" not in out and "<b " not in out and '<a href="javascript' not in out
        assert "&lt;" in out

    def test_link_label_and_url_cannot_break_attribute(self) -> None:
        out = markdown_to_html('[x"><script>](https://ok.example/path)')
        assert out == '<p><a href="https://ok.example/path">x"&gt;&lt;script&gt;</a></p>'


class TestHtmlToText:
    def test_structure(self) -> None:
        source = (
            "<html><head><title>T</title><style>p{color:red}</style></head><body>"
            "<h1>Hi</h1><p>a\n   b &amp; c<br>d</p><ul><li>x</li><li>y</li></ul>"
            "<a href='https://e.com'>link</a><script>bad()</script>"
            "<pre>def f():\n    return 1</pre></body></html>"
        )
        assert html_to_text(source) == (
            "Hi\n\na b & c\nd\n\n- x\n- y\n\nlink (https://e.com)\n\ndef f():\n    return 1"
        )

    def test_unsafe_or_duplicate_hrefs_not_appended(self) -> None:
        assert html_to_text('<a href="javascript:alert(1)">x</a>') == "x"
        assert html_to_text('<a href="https://e.com">https://e.com</a>') == "https://e.com"

    @pytest.mark.parametrize(
        "source, expected",
        [
            ('<template><ul><li><a href="https://hidden.example/leak">secret</a></li></ul></template><p>Visible</p>', "Visible"),
            ('<head><a href="https://secret.example/x">h</a></head><body><p>Body</p></body>', "Body"),
            ("<template><pre></template><p>a   b</p>", "a b"),
            ("<head><title>T</title></head><pre>x</pre><p>a   b</p>", "x\n\na b"),
            ("<style><li>x</li></style><script><a href='https://s.example'>s</a></script><p>ok</p>", "ok"),
        ],
    )
    def test_skipped_subtrees_are_fully_suppressed(self, source: str, expected: str) -> None:
        assert html_to_text(source) == expected

    def test_empty(self) -> None:
        assert html_to_text("<p></p><script>x</script>") == ""
