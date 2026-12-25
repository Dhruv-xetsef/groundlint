"""Read a Word document (.docx) as Markdown, using only the standard library.

A .docx file is a zip of XML parts. Headings, lists, tables, links and footnotes are
kept, because claims and citations depend on them.
"""

from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Iterator
from xml.etree import ElementTree

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
_MAX_PART = 50_000_000  # unpacked size of one XML part

# Settings, deleted and moved-away text, and the duplicate copy of a text box.
_SKIPPED = frozenset({f"{_W}pPr", f"{_W}rPr", f"{_W}del", f"{_W}moveFrom", f"{_MC}Fallback"})
# Content controls and custom XML can wrap paragraphs, rows and cells.
_WRAPPERS = frozenset({f"{_W}sdt", f"{_W}sdtContent", f"{_W}customXml"})
_SPACES = frozenset({f"{_W}tab", f"{_W}ptab", f"{_W}br", f"{_W}cr"})
_HEADING_STYLE = re.compile(r"^(?:heading ?([1-9])|title)$", re.IGNORECASE)
_CONTENTS_STYLE = re.compile(r"^toc ?[1-9]$", re.IGNORECASE)  # only repeats the headings
_FIELD_LINK = re.compile(r'\s*HYPERLINK\s+"(https?://[^"]+)"', re.IGNORECASE)
# A field's instruction sits between \x01 marks and \x02 ends the field. XML text
# cannot contain either character.
_FIELD = re.compile("\x01([^\x01]*)\x01([^\x01\x02]*)\x02")
_FIELD_LEFTOVERS = re.compile("\x01[^\x01]*\x01|[\x01\x02]")
_NOTE_PARTS = (("footnotes", "footnote", ""), ("endnotes", "endnote", "e"))


def docx_to_markdown(data: bytes) -> str:
    """Raises ValueError with a readable reason."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return _document(archive)
    except ValueError:
        raise
    except Exception as exc:  # damaged, password-protected, or not a zip at all
        raise ValueError(f"not a readable Word document ({type(exc).__name__})") from exc


def _part(archive: zipfile.ZipFile, name: str) -> ElementTree.Element | None:
    if name not in archive.namelist():
        return None
    if archive.getinfo(name).file_size > _MAX_PART:
        raise ValueError("Word document is too large")
    content = archive.read(name)
    if b"<!DOCTYPE" in content or b"<!ENTITY" in content:  # Word never writes these
        raise ValueError("Word document contains unsafe XML")
    return ElementTree.fromstring(content)


def _links(archive: zipfile.ZipFile, part: str) -> dict[str, str]:
    """Relationship id -> web address, for the hyperlinks of one part."""
    root = _part(archive, f"word/_rels/{part}.xml.rels")
    found = {}
    for item in [] if root is None else root:
        target = item.get("Target", "")
        if target.lower().startswith(("http://", "https://")):
            found[item.get("Id", "")] = target
    return found


def _link(text: str, url: str) -> str:
    if not text.strip():
        return text
    return f"[{text.replace('[', '(').replace(']', ')')}]({url.replace(' ', '%20')})"


def _hidden(run: ElementTree.Element) -> bool:
    mark = run.find(f"{_W}rPr/{_W}vanish")
    return mark is not None and mark.get(f"{_W}val", "true") not in ("0", "false", "off")


def _inline(
    element: ElementTree.Element, links: dict[str, str], boxes: list[ElementTree.Element]
) -> str:
    """The text of one paragraph. Text boxes found in it are added to ``boxes``."""
    out = []
    for child in element:
        tag = child.tag
        if tag in _SKIPPED or (tag == f"{_W}r" and _hidden(child)):
            continue
        if tag == f"{_W}t":
            out.append(child.text or "")
        elif tag == f"{_W}instrText":
            out.append(f"\x01{child.text or ''}\x01")
        elif tag == f"{_W}fldChar":
            if child.get(f"{_W}fldCharType") == "end":
                out.append("\x02")
        elif tag in _SPACES:
            out.append(" ")
        elif tag == f"{_W}noBreakHyphen":
            out.append("-")
        elif tag in (f"{_W}footnoteReference", f"{_W}endnoteReference"):
            prefix = "e" if tag == f"{_W}endnoteReference" else ""
            out.append(f"[^{prefix}{child.get(f'{_W}id')}]")
        elif tag == f"{_W}txbxContent":  # a text box holds paragraphs of its own
            boxes.append(child)
        else:
            text = _inline(child, links, boxes)
            url = None
            if tag == f"{_W}hyperlink":
                url = links.get(child.get(f"{_R}id", ""))
            elif tag == f"{_W}fldSimple":
                match = _FIELD_LINK.match(child.get(f"{_W}instr", ""))
                url = match[1] if match else None
            out.append(_link(text, url) if url else text)
    return "".join(out)


def _field_link(match: re.Match[str]) -> str:
    url = _FIELD_LINK.match(match[1])
    return _link(match[2], url[1]) if url else match[2]


def _paragraph(element: ElementTree.Element, links: dict[str, str]) -> list[str]:
    """The paragraph as Markdown, then the content of any text box anchored to it."""
    boxes: list[ElementTree.Element] = []
    text = _inline(element, links, boxes)
    # An instruction may be split over several runs.
    text = _FIELD.sub(_field_link, text.replace("\x01\x01", ""))
    text = " ".join(_FIELD_LEFTOVERS.sub("", text).split())

    style = element.find(f"{_W}pPr/{_W}pStyle")
    name = "" if style is None else style.get(f"{_W}val", "")
    if _CONTENTS_STYLE.match(name):
        text = ""
    elif text and (heading := _HEADING_STYLE.match(name)):
        text = f"{'#' * min(int(heading[1] or 1), 6)} {text}"
    elif text and element.find(f"{_W}pPr/{_W}numPr") is not None:
        level = element.find(f"{_W}pPr/{_W}numPr/{_W}ilvl")
        depth = 0 if level is None else int(level.get(f"{_W}val", "0"))
        text = f"{'  ' * depth}- {text}"

    inside = [block for box in boxes for block in _blocks(box, links)]
    return [text, *inside] if text else inside


def _children(element: ElementTree.Element, *tags: str) -> Iterator[ElementTree.Element]:
    """Children with one of ``tags``, looking through content controls."""
    for child in element:
        if child.tag in tags:
            yield child
        elif child.tag in _WRAPPERS:
            yield from _children(child, *tags)


def _table(element: ElementTree.Element, links: dict[str, str]) -> list[str]:
    rows = [
        [_blocks(cell, links) for cell in _children(row, f"{_W}tc")]
        for row in _children(element, f"{_W}tr")
    ]
    rows = [row for row in rows if any(row)]
    if len(rows) < 2:  # a layout box, not a table of data
        return [block for row in rows for cell in row for block in cell]
    lines = []
    for row in rows:
        cells = (" ".join(" ".join(cell).split()).replace("|", "\\|") for cell in row)
        lines.append(f"| {' | '.join(cells)} |")
    lines.insert(1, "|" + "---|" * len(rows[0]))
    return ["\n".join(lines)]


def _blocks(element: ElementTree.Element, links: dict[str, str]) -> list[str]:
    blocks: list[str] = []
    for child in _children(element, f"{_W}p", f"{_W}tbl"):
        read = _paragraph if child.tag == f"{_W}p" else _table
        blocks.extend(read(child, links))
    return blocks


def _document(archive: zipfile.ZipFile) -> str:
    root = _part(archive, "word/document.xml")
    body = None if root is None else root.find(f"{_W}body")
    if body is None:
        raise ValueError("not a Word document")
    blocks = _blocks(body, _links(archive, "document"))

    for part, tag, prefix in _NOTE_PARTS:
        notes = _part(archive, f"word/{part}.xml")
        links = _links(archive, part)
        for note in [] if notes is None else notes.findall(f"{_W}{tag}"):
            if note.get(f"{_W}type"):  # separator lines, not real notes
                continue
            if text := " ".join(" ".join(_blocks(note, links)).split()):
                blocks.append(f"[^{prefix}{note.get(f'{_W}id')}]: {text}")
    return "\n\n".join(blocks) + "\n"
