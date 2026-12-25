from collections.abc import Callable
from pathlib import Path

from pypdf import PdfReader, PdfWriter

from groundlint.sources import REPORT_MARKER, load_sources, reflow


def test_pdf_pages_keep_their_numbers(make_pdf: Callable[..., Path]) -> None:
    documents, summaries = load_sources([make_pdf("First page text.", "Second page text.")])
    assert [(p.number, p.text) for p in documents[0].pages] == [
        (1, "First page text."),
        (2, "Second page text."),
    ]
    assert summaries[0].pages == 2 and summaries[0].error is None


def test_bad_files_are_reported_not_raised(tmp_path: Path, make_pdf: Callable[..., Path]) -> None:
    (tmp_path / "broken.pdf").write_bytes(b"%PDF-1.4 this is not really a pdf")
    (tmp_path / "scan.pdf").write_bytes(make_pdf("", name="x.pdf").read_bytes())
    writer = PdfWriter()
    writer.append(PdfReader(make_pdf("Secret.", name="y.pdf")))
    writer.encrypt("password", algorithm="RC4-128")
    writer.write(tmp_path / "locked.pdf")
    (tmp_path / "data.txt").write_bytes(b"\x00\x01binary")
    (tmp_path / "empty.md").write_text("   \n")
    (tmp_path / "old.md").write_text(f"{REPORT_MARKER}\n# report")

    names = ["broken.pdf", "scan.pdf", "locked.pdf", "data.txt", "empty.md", "old.md", "none.pdf"]
    documents, summaries = load_sources(names)

    assert documents == []
    errors = {s.name: s.error for s in summaries}
    assert "PDF" in errors["broken.pdf"]
    assert "no extractable text" in errors["scan.pdf"]
    assert errors["locked.pdf"] == "password-protected PDF"
    assert "binary" in errors["data.txt"]
    assert errors["empty.md"] == "the file is empty"
    assert "groundlint report" in errors["old.md"]
    assert errors["none.pdf"] == "file not found"


def test_folders_are_walked_skipping_junk_and_the_input(tmp_path: Path) -> None:
    for relative in ["a.md", "sub/b.txt", ".git/c.md", "node_modules/d.md", "image.png", "in.md"]:
        path = tmp_path / "docs" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("Some text.")
    documents, _ = load_sources(["docs", "docs/a.md"], exclude=["docs/in.md"])
    assert [d.name for d in documents] == ["docs/a.md", "docs/sub/b.txt"]


def test_markdown_links_and_legacy_encodings(tmp_path: Path) -> None:
    (tmp_path / "n.md").write_bytes("The [caf\xe9](https://x.example) opened.".encode("cp1252"))
    documents, _ = load_sources(["n.md"])
    assert documents[0].pages[0].text == "The café opened."


def test_reflow_joins_wrapped_lines_only() -> None:
    wrapped = (
        "This sentence was wrapped by the PDF engine because it is far too long for one\n"
        "line of text, and it has a hyphen-\nated word.\nHeading\n- item"
    )
    assert reflow(wrapped) == (
        "This sentence was wrapped by the PDF engine because it is far too long for one line "
        "of text, and it has a hyphenated word.\nHeading\n- item"
    )
