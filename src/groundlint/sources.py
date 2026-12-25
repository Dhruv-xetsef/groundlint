"""Load local evidence: PDF, Word, OpenDocument, HTML, Markdown and plain-text files."""

from __future__ import annotations

import codecs
import io
import logging
import os
import re
from collections.abc import Iterable, Iterator
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import DependencyError

from .htmltext import html_to_text
from .models import Page, SourceDoc, SourceSummary
from .odt import odt_to_markdown
from .textutil import clean_text
from .word import docx_to_markdown

SUFFIXES = frozenset(
    {".pdf", ".docx", ".odt", ".html", ".htm", ".txt", ".md", ".markdown", ".rst", ".text"}
)
USE_THESE = "use .pdf, .docx, .odt, .html, .md or .txt"
_SKIP_DIRS = frozenset({"node_modules", "__pycache__", "venv", ".venv", "dist", "build"})
MAX_BYTES = 50_000_000

# First line of every Markdown report. A report quotes the claims it checked, so
# reading an old one back as a source would "verify" them against themselves.
REPORT_MARKER = "<!-- groundlint-report -->"
IS_A_REPORT = "this is a groundlint report, not a source document"

logging.getLogger("pypdf").setLevel(logging.CRITICAL)

_BLOCK_START = re.compile(r"^(?:[-*+•>|#]|\d{1,3}[.)]\s|```|~~~)")
_MD_IMAGE_OR_LINK = re.compile(r"!?\[((?:[^\[\]]|\[[^\[\]]*\])*)\]\((?:[^()\s]|\([^()\s]*\))*\)")
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
# "[^1]" after a word would make an exact quote of that sentence look altered.
_FOOTNOTE_MARK = re.compile(r"\[\^[^\]\n]{1,40}\](?!:)")


class SourceError(Exception):
    """A source that cannot be used; the message is shown to the user."""


def reflow(text: str) -> str:
    """Undo hard line wrapping so sentences are not cut at the ends of lines."""
    out: list[str] = []
    previous = ""
    for line in text.split("\n"):
        line = line.strip()
        if not line:
            out.append("")
        elif (
            previous
            and not _BLOCK_START.match(line)
            and not previous.startswith(("#", "|"))
            and (
                line[0].islower()
                or (len(previous) >= 60 and not previous.endswith((".", "!", "?", ":", "。")))
            )
        ):
            if previous.endswith("-") and previous[-2:-1].isalpha() and line[0].islower():
                out[-1] = out[-1][:-1] + line
            else:
                out[-1] += " " + line
        else:
            out.append(line)
        previous = line
    return "\n".join(out)


def decode_text(data: bytes) -> str:
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", errors="replace")
    if b"\x00" in data[:8192]:
        raise SourceError("looks like a binary file, not text")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def read_text(path: Path, data: bytes) -> str:
    """The text of a Word, OpenDocument, Markdown or plain-text file."""
    suffix = path.suffix.lower()
    if suffix not in (".docx", ".odt"):
        return decode_text(data)
    try:
        return docx_to_markdown(data) if suffix == ".docx" else odt_to_markdown(data)
    except ValueError as exc:
        raise SourceError(str(exc)) from exc


def pdf_pages(data: bytes) -> list[Page]:
    """Extract text page by page. Raises SourceError with a readable reason."""
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted and not reader.decrypt(""):
            raise SourceError("password-protected PDF")
        total = len(reader.pages)
    except SourceError:
        raise
    except DependencyError as exc:
        raise SourceError(
            "AES-encrypted PDF: run again with `uvx --with cryptography groundlint`"
        ) from exc
    except Exception as exc:  # pypdf raises many types on damaged files
        raise SourceError(f"not a readable PDF ({type(exc).__name__})") from exc

    pages = []
    for index in range(total):
        try:
            text = reader.pages[index].extract_text() or ""
        except Exception:  # one broken page must not lose the others
            continue
        text = reflow(clean_text(text)).strip()
        if text:
            pages.append(Page(text, index + 1))
    if not pages:
        raise SourceError("no extractable text (a scanned PDF? OCR is not supported)")
    return pages


def load_file(path: Path, name: str | None = None) -> SourceDoc:
    name = name or _display_name(path)
    suffix = path.suffix.lower()
    if suffix not in SUFFIXES:
        raise SourceError(f"unsupported file type '{suffix or path.name}' ({USE_THESE})")
    try:
        if path.stat().st_size > MAX_BYTES:
            raise SourceError("larger than 50 MB")
        data = path.read_bytes()
    except OSError as exc:
        raise SourceError(f"could not be read ({exc.strerror or exc})") from exc

    if suffix == ".pdf":
        return SourceDoc(name, "pdf", pdf_pages(data))
    text = read_text(path, data)
    if text.lstrip().startswith(REPORT_MARKER):
        raise SourceError(IS_A_REPORT)
    if suffix in (".html", ".htm"):
        text = html_to_text(text)[1]
    elif suffix in (".md", ".markdown", ".docx", ".odt"):
        text = _MD_IMAGE_OR_LINK.sub(r"\1", _HTML_COMMENT.sub("", text))
        text = _FOOTNOTE_MARK.sub("", text)
    text = reflow(clean_text(text)).strip()
    if not text:
        raise SourceError("the file is empty")
    return SourceDoc(name, "text", [Page(text)])


def load_sources(
    paths: Iterable[str | Path], exclude: Iterable[str | Path] = ()
) -> tuple[list[SourceDoc], list[SourceSummary]]:
    """Load files and folders. Problems are reported in the summaries, not raised."""
    documents: list[SourceDoc] = []
    summaries: list[SourceSummary] = []
    seen = {_identity(Path(p)) for p in exclude}
    for argument in paths:
        path = Path(argument).expanduser()
        if not path.exists():
            summaries.append(SourceSummary(str(argument), "missing", 0, "file not found"))
            continue
        found = list(walk(path)) if path.is_dir() else [path]
        if not found:
            error = "no .pdf, .docx, .odt, .html, .md or .txt files inside"
            summaries.append(SourceSummary(str(argument), "folder", 0, error))
        for file in found:
            key = _identity(file)
            if key in seen:
                continue
            seen.add(key)
            name = _display_name(file)
            try:
                document = load_file(file, name)
            except SourceError as exc:
                kind = "pdf" if file.suffix.lower() == ".pdf" else "text"
                summaries.append(SourceSummary(name, kind, 0, str(exc)))
            else:
                documents.append(document)
                summaries.append(SourceSummary(name, document.kind, len(document.pages)))
    return documents, summaries


def _identity(path: Path) -> str:
    return os.path.normcase(os.path.realpath(path))


def _display_name(path: Path) -> str:
    try:
        return path.resolve().relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def walk(root: Path, suffixes: frozenset[str] = SUFFIXES) -> Iterator[Path]:
    """Files with one of ``suffixes`` under ``root``, skipping hidden and build folders."""
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in _SKIP_DIRS)
        for name in sorted(files):
            if not name.startswith(".") and Path(name).suffix.lower() in suffixes:
                yield Path(folder) / name
