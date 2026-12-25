import io
import zipfile
from pathlib import Path

import pytest

from conftest import word_document, word_paragraph
from groundlint.matching import EXACT, Corpus
from groundlint.sources import load_sources
from groundlint.word import docx_to_markdown


def test_keeps_headings_lists_tables_links_and_footnotes() -> None:
    body = (
        word_paragraph("Annual results", style="Heading2")
        # Word splits sentences into runs and keeps deleted text around.
        + "<w:p><w:r><w:t xml:space='preserve'>Reve</w:t></w:r><w:r><w:t>nue rose</w:t></w:r>"
        "<w:del><w:r><w:delText> sharply</w:delText></w:r></w:del>"
        "<w:r><w:t xml:space='preserve'>, says </w:t></w:r>"
        "<w:hyperlink r:id='rId7'><w:r><w:t>the filing</w:t></w:r></w:hyperlink>"
        "<w:r><w:footnoteReference w:id='2'/></w:r><w:r><w:t>.</w:t></w:r></w:p>"
        + word_paragraph("Staff: 310", numbered=True)
        + "<w:tbl>"
        + "".join(
            "<w:tr>" + "".join(f"<w:tc>{word_paragraph(c)}</w:tc>" for c in row) + "</w:tr>"
            for row in (("Year", "Revenue"), ("2025", "$48 | 2"))
        )
        + "</w:tbl>"
    )
    footnotes = (
        "<w:footnote w:id='-1' w:type='separator'><w:p/></w:footnote>"
        "<w:footnote w:id='2'>" + word_paragraph("Page 4 of the filing") + "</w:footnote>"
    )
    data = word_document(body, {"rId7": "https://example.com/a filing"}, footnotes)

    assert docx_to_markdown(data) == (
        "## Annual results\n\n"
        "Revenue rose, says [the filing](https://example.com/a%20filing)[^2].\n\n"
        "- Staff: 310\n\n"
        "| Year | Revenue |\n|---|---|\n| 2025 | $48 \\| 2 |\n\n"
        "[^2]: Page 4 of the filing\n"
    )


def test_text_boxes_field_links_hidden_text_and_wrapped_rows() -> None:
    lines = word_paragraph("Sidebar one.") + word_paragraph("Sidebar two.")
    box = (
        f"<mc:AlternateContent><mc:Choice Requires='wps'><w:txbxContent>{lines}</w:txbxContent>"
        f"</mc:Choice><mc:Fallback><w:txbxContent>{lines}</w:txbxContent></mc:Fallback>"
        "</mc:AlternateContent>"
    )
    # Word can store a link as a "field", with its instruction split over runs.
    field = (
        "<w:r><w:fldChar w:fldCharType='begin'/></w:r>"
        "<w:r><w:instrText xml:space='preserve'> HYPERLINK \"https://exa</w:instrText></w:r>"
        '<w:r><w:instrText>mple.com/old" </w:instrText></w:r>'
        "<w:r><w:fldChar w:fldCharType='separate'/></w:r>"
        "<w:r><w:t>the old page</w:t></w:r>"
        "<w:r><w:fldChar w:fldCharType='end'/></w:r>"
    )
    cell = "<w:tr><w:tc>{}</w:tc></w:tr>"
    body = (
        f"<w:p><w:r><w:t>Anchor line.</w:t></w:r><w:r>{box}</w:r></w:p>"
        f"<w:p><w:r><w:t xml:space='preserve'>See </w:t></w:r>{field}"
        "<w:r><w:t xml:space='preserve'> and </w:t></w:r>"
        "<w:fldSimple w:instr=' HYPERLINK \"https://example.com/new\" '>"
        "<w:r><w:t>the new one</w:t></w:r></w:fldSimple></w:p>"
        "<w:p><w:r><w:rPr><w:vanish/></w:rPr><w:t>Invisible claim.</w:t></w:r></w:p>"
        + word_paragraph("Results 4", style="TOC1")
        + "<w:tbl>"
        + cell.format(word_paragraph("Year"))
        + f"<w:sdt><w:sdtContent>{cell.format(word_paragraph('2025'))}</w:sdtContent></w:sdt>"
        + "</w:tbl>"
    )

    assert docx_to_markdown(word_document(body)) == (
        "Anchor line.\n\nSidebar one.\n\nSidebar two.\n\n"
        "See [the old page](https://example.com/old) and [the new one](https://example.com/new)"
        "\n\n| Year |\n|---|\n| 2025 |\n"
    )


def _zip(name: str, content: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(name, content)
    return buffer.getvalue()


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (b"an old .doc or a locked file", "not a readable Word document"),
        (_zip("other.xml", "<a/>"), "not a Word document"),
        (_zip("word/document.xml", "<!DOCTYPE a [<!ENTITY b 'c'>]><a/>"), "unsafe XML"),
        (_zip("word/document.xml", "<broken"), "not a readable Word document"),
    ],
)
def test_unreadable_files_get_a_reason(data: bytes, reason: str) -> None:
    with pytest.raises(ValueError, match=reason):
        docx_to_markdown(data)


def test_word_and_html_files_work_as_sources(tmp_path: Path) -> None:
    sentence = (
        "<w:p><w:r><w:t>The company ended the year</w:t></w:r>"
        "<w:r><w:footnoteReference w:id='1'/></w:r>"
        "<w:r><w:t xml:space='preserve'> with 310 full-time employees.</w:t></w:r></w:p>"
    )
    (tmp_path / "filing.docx").write_bytes(word_document(sentence))
    (tmp_path / "page.html").write_text(
        "<p>Revenue was $48.2 million in fiscal <b>2025</b>, the company said.</p>",
        encoding="utf-8",
    )
    documents, summaries = load_sources([tmp_path])

    assert [s.error for s in summaries] == [None, None]
    corpus = Corpus(documents)
    # The footnote number must not turn an exact quote into a misquote.
    quote = corpus.find_quote("ended the year with 310 full-time employees")
    assert quote.status == EXACT
    assert corpus.find_quote("Revenue was $48.2 million in fiscal 2025").status == EXACT
