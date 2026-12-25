"""Read an OpenDocument text file (.odt) as Markdown with the standard library."""

from __future__ import annotations

import io
import zipfile
from collections.abc import Iterator
from xml.etree import ElementTree

_O = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"
_T = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
_TABLE = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
_XLINK = "{http://www.w3.org/1999/xlink}"
_MAX_PART = 50_000_000  # unpacked size of the content.xml part, like Word
# These are metadata or non-document text, not the displayed value of an inline field.
_SKIPPED = frozenset(
    f"{_T}{tag}"
    for tag in (
        "script",
        "note-citation",
        "note-body",
        "tracked-changes",
        "changed-region",
        "deletion",
        "change",
        "change-start",
        "change-end",
        "soft-page-break",
    )
)


class _TextTree(ElementTree.TreeBuilder):
    def doctype(self, name: str, pubid: str | None, system: str | None) -> None:
        raise ValueError("OpenDocument contains unsafe XML")


class _Notes:
    def __init__(self) -> None:
        self.counts = {"": 0, "e": 0}
        self.contents: dict[str, str] = {}

    def add(self, element: ElementTree.Element) -> str:
        body = element.find(f"{_T}note-body")
        if body is None:
            return ""
        prefix = "e" if element.get(f"{_T}note-class") == "endnote" else ""
        self.counts[prefix] += 1
        label = f"{prefix}{self.counts[prefix]}"
        # Reserve the label before reading the body, even if it includes another note.
        self.contents[label] = ""
        text = " ".join(" ".join(_blocks(body, self)).split())
        if not text:
            del self.contents[label]
            return ""
        self.contents[label] = text
        return f"[^{label}]"


def odt_to_markdown(data: bytes) -> str:
    """Keep the document's text structure. Raises ValueError with a readable reason."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if "content.xml" not in archive.namelist():
                raise ValueError("not an OpenDocument text document")
            info = archive.getinfo("content.xml")
            if info.file_size > _MAX_PART:
                raise ValueError("OpenDocument is too large")
            parser = ElementTree.XMLParser(target=_TextTree())
            root = ElementTree.fromstring(archive.read(info), parser=parser)
        body = root.find(f"{_O}body/{_O}text")
        if root.tag != f"{_O}document-content" or body is None:
            raise ValueError("not an OpenDocument text document")
        notes = _Notes()
        blocks = _blocks(body, notes)
        blocks.extend(f"[^{label}]: {text}" for label, text in notes.contents.items())
        return "\n\n".join(blocks) + "\n"
    except ValueError:
        raise
    except Exception as exc:  # damaged, password-protected, or not a zip at all
        raise ValueError(
            f"not a readable OpenDocument text document ({type(exc).__name__})"
        ) from exc


def _inline(element: ElementTree.Element, notes: _Notes) -> str:
    """Read mixed content in a paragraph, including the text after each span."""
    out = [element.text or ""]
    for child in element:
        if child.tag in (f"{_T}s", f"{_T}tab", f"{_T}line-break"):
            # As in Word, preserve a word boundary without expanding repeated spaces.
            out.append(" ")
        elif child.tag == f"{_T}note":
            out.append(notes.add(child))
        elif child.tag == f"{_T}a":
            text = _inline(child, notes)
            url = child.get(f"{_XLINK}href", "")
            if text.strip() and url.lower().startswith(("http://", "https://")):
                text = f"[{text.replace('[', '(').replace(']', ')')}]({url.replace(' ', '%20')})"
            out.append(text)
        elif child.tag.startswith(_T) and child.tag not in _SKIPPED:
            # Keep the displayed text of fields without evaluating their instructions.
            # Office annotations, scripts and drawings in other namespaces stay excluded.
            out.append(_inline(child, notes))
        out.append(child.tail or "")
    return "".join(out)


def _paragraph(element: ElementTree.Element, notes: _Notes) -> str:
    text = " ".join(_inline(element, notes).split())
    if text and element.tag == f"{_T}h":
        try:
            level = int(element.get(f"{_T}outline-level", "1"))
        except ValueError:
            level = 1
        text = f"{'#' * min(max(level, 1), 6)} {text}"
    return text


def _list(element: ElementTree.Element, notes: _Notes, depth: int = 0) -> list[str]:
    blocks = []
    indent = "  " * depth
    for item in element:
        if item.tag not in (f"{_T}list-item", f"{_T}list-header"):
            continue
        first = True
        for child in item:
            if child.tag in (f"{_T}p", f"{_T}h"):
                if text := _paragraph(child, notes):
                    marker = "- " if first and item.tag == f"{_T}list-item" else "  "
                    blocks.append(f"{indent}{marker}{text}")
                    first = False
            elif child.tag == f"{_T}list":
                blocks.extend(_list(child, notes, depth + 1))
    return blocks


def _rows(element: ElementTree.Element) -> Iterator[ElementTree.Element]:
    for child in element:
        if child.tag == f"{_TABLE}table-row":
            yield child
        elif child.tag in (
            f"{_TABLE}table-header-rows",
            f"{_TABLE}table-rows",
            f"{_TABLE}table-row-group",
        ):
            yield from _rows(child)


def _table(element: ElementTree.Element, notes: _Notes) -> list[str]:
    rows: list[list[list[str]]] = []
    for row_element in _rows(element):
        cells: list[list[str]] = []
        for cell in row_element:
            if cell.tag == f"{_TABLE}table-cell":
                cells.append(_blocks(cell, notes))
            elif cell.tag == f"{_TABLE}covered-table-cell":
                cells.append([])
        # Read explicit text once, rather than expanding potentially large ODF repeats.
        if any(cells):
            rows.append(cells)
    if len(rows) < 2:  # a layout box, not a table of data, as in Word
        return [block for row in rows for cell in row for block in cell]
    lines = []
    for row in rows:
        rendered = (" ".join(" ".join(cell).split()).replace("|", "\\|") for cell in row)
        lines.append(f"| {' | '.join(rendered)} |")
    lines.insert(1, "|" + "---|" * len(rows[0]))
    return ["\n".join(lines)]


def _blocks(element: ElementTree.Element, notes: _Notes) -> list[str]:
    blocks: list[str] = []
    for child in element:
        if child.tag in (f"{_T}p", f"{_T}h"):
            if text := _paragraph(child, notes):
                blocks.append(text)
        elif child.tag == f"{_T}list":
            blocks.extend(_list(child, notes))
        elif child.tag == f"{_TABLE}table":
            blocks.extend(_table(child, notes))
        elif child.tag in (
            f"{_T}section",
            f"{_T}bibliography",
            f"{_T}index-body",
            f"{_T}index-title",
        ):
            blocks.extend(_blocks(child, notes))
    return blocks
