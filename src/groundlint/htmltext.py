"""The readable text of an HTML page, for cited web pages and saved .html sources."""

from __future__ import annotations

import re
from html.parser import HTMLParser

_CITATION_MARK = re.compile(r"^\s*\[[^\]]{0,20}\]\s*$")

_HIDDEN_TAGS = frozenset({"script", "style", "noscript", "template", "svg", "iframe", "canvas"})
_CHROME_TAGS = frozenset({"nav", "header", "footer", "aside", "form"})
_BLOCK_TAGS = frozenset(
    [
        "address",
        "article",
        "aside",
        "blockquote",
        "br",
        "caption",
        "dd",
        "div",
        "dl",
        "dt",
        "figcaption",
        "figure",
        "footer",
        "form",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hr",
        "li",
        "main",
        "nav",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "td",
        "th",
        "tr",
        "ul",
    ]
)


class _TextExtractor(HTMLParser):
    """Collect the readable text of an HTML page, one line per block element."""

    def __init__(self, hidden: frozenset[str]):
        super().__init__(convert_charrefs=True)
        self.title = ""
        self._hidden = hidden
        self._open: list[str] = []  # hidden elements we are currently inside
        self._parts: list[str] = []
        self._in_title = False
        self._preformatted = 0
        self._superscript: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._hidden:
            self._open.append(tag)
        elif tag == "title" and not self._open:
            self._in_title = True
        elif tag == "pre":
            self._preformatted += 1
        elif tag == "sup":
            self._superscript = []
        if tag in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        elif tag in self._open:
            del self._open[len(self._open) - 1 - self._open[::-1].index(tag) :]
        elif tag == "pre" and self._preformatted:
            self._preformatted -= 1
        elif tag == "sup" and self._superscript is not None:
            content = "".join(self._superscript)
            self._superscript = None
            if not _CITATION_MARK.match(content):  # drop footnote markers like [3]
                self._parts.append(content)
        if tag in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        elif not self._open:
            data = data.replace("¶", "")  # heading anchors in generated documentation
            data = data if self._preformatted else data.replace("\n", " ")
            (self._superscript if self._superscript is not None else self._parts).append(data)

    def text(self) -> str:
        rest = "".join(self._superscript or [])
        lines = (" ".join(line.split()) for line in ("".join(self._parts) + rest).split("\n"))
        return "\n".join(line for line in lines if line)


def html_to_text(markup: str) -> tuple[str, str]:
    """Return ``(title, text)``. Navigation chrome is dropped unless nothing is left."""
    title = text = ""
    for hidden in (_HIDDEN_TAGS | _CHROME_TAGS, _HIDDEN_TAGS):
        parser = _TextExtractor(hidden)
        try:
            parser.feed(markup)
            parser.close()
        except Exception:  # broken markup: keep what was read so far
            pass
        title, text = parser.title, parser.text()
        if len(text) >= 200:
            break
    return title, text
