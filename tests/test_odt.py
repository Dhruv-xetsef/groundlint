import io
import json
import zipfile
from pathlib import Path

import pytest
from click.testing import CliRunner

import groundlint.cli
from groundlint import odt
from groundlint.cli import cli
from groundlint.extract import parse_document
from groundlint.matching import EXACT, Corpus
from groundlint.sources import SourceError, load_sources, read_text

_NAMESPACES = (
    'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
    'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
    'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
    'xmlns:xlink="http://www.w3.org/1999/xlink" '
    'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"'
)
_URL = "https://example.invalid/filing"


def odt_archive(content: str | None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("mimetype", "application/vnd.oasis.opendocument.text")
        if content is not None:
            archive.writestr("content.xml", content)
    return buffer.getvalue()


def odt_document(body: str) -> bytes:
    return odt_archive(
        f"<office:document-content {_NAMESPACES}><office:body><office:text>"
        f"{body}</office:text></office:body></office:document-content>"
    )


def test_odt_preserves_headings_lists_tables_and_links() -> None:
    body = (
        '<text:section text:name="Synthetic">'
        '<text:h text:outline-level="2">Annual results</text:h>'
        '<text:p>Reve<text:span>nue</text:span><text:s text:c="2"/>rose<text:tab/>'
        f'to 42 units, says <text:a xlink:href="{_URL} with space">the filing</text:a>.'
        "<text:line-break/>Read it.</text:p>"
        "<text:list><text:list-item><text:p>Staff: 7</text:p>"
        "<text:list><text:list-item><text:p>Nested item</text:p></text:list-item></text:list>"
        "</text:list-item><text:list-item><text:p>Second item</text:p></text:list-item></text:list>"
        '<table:table table:name="Results"><table:table-header-rows><table:table-row>'
        "<table:table-cell><text:p>Year</text:p></table:table-cell>"
        "<table:table-cell><text:p>Units</text:p></table:table-cell>"
        "</table:table-row></table:table-header-rows><table:table-rows><table:table-row>"
        "<table:table-cell><text:p>2026</text:p></table:table-cell>"
        "<table:table-cell><text:p>42 | 1</text:p></table:table-cell>"
        "</table:table-row></table:table-rows></table:table></text:section>"
    )
    assert read_text(Path("results.odt"), odt_document(body)) == (
        "## Annual results\n\n"
        f"Revenue rose to 42 units, says [the filing]({_URL}%20with%20space). Read it.\n\n"
        "- Staff: 7\n\n  - Nested item\n\n- Second item\n\n"
        "| Year | Units |\n|---|---|\n| 2026 | 42 \\| 1 |\n"
    )


@pytest.mark.parametrize("folder", [False, True])
def test_odt_source_uses_visible_link_text(tmp_path: Path, folder: bool) -> None:
    data = odt_document(
        f'<text:p>Revenue rose to 42 units, says <text:a xlink:href="{_URL}">'
        "the filing</text:a>.</text:p>"
    )
    file = tmp_path / "filing.ODT"
    file.write_bytes(data)
    documents, summaries = load_sources([tmp_path if folder else file])
    assert len(documents) == 1 and summaries[0].error is None
    assert _URL not in documents[0].pages[0].text
    assert Corpus(documents).find_quote("Revenue rose to 42 units, says the filing").status == EXACT


@pytest.mark.parametrize("folder", [False, True])
def test_odt_is_input_and_source_in_real_cli(tmp_path: Path, folder: bool) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    refs = docs / "refs"
    refs.mkdir()
    essay = docs / "answer.ODT"
    essay.write_bytes(
        odt_document(
            "<text:p>The synthetic warehouse contains 42 units.</text:p>"
            f'<text:p>See <text:a xlink:href="{_URL}">the filing</text:a>.</text:p>'
        )
    )
    filing = refs / "filing.odt"
    filing.write_bytes(odt_document("<text:p>The synthetic warehouse contains 42 units.</text:p>"))
    result = CliRunner().invoke(
        cli,
        [
            "check",
            str(docs if folder else essay),
            "-s",
            str(refs if folder else filing),
            "--no-llm",
            "--no-web",
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    report = json.loads(result.stdout)
    if folder:
        assert len(report["files"]) == 1
        report = report["files"][0]
    assert report["input"].endswith("answer.ODT")
    assert any(claim["verdict"] == "VERIFIED" for claim in report["claims"])
    assert any(link["url"] == _URL for link in report["links"])


@pytest.mark.parametrize("data", [b"not an ODT", b"PK broken"])
def test_bad_odt_has_readable_error(data: bytes) -> None:
    with pytest.raises(SourceError, match="OpenDocument"):
        read_text(Path("bad.odt"), data)


@pytest.mark.parametrize(
    "data",
    [
        odt_archive(None),
        odt_archive("<broken"),
        odt_archive("<document/>"),
        odt_archive("<!DOCTYPE document><document/>"),
    ],
)
def test_bad_content_part_has_readable_error(data: bytes) -> None:
    with pytest.raises(SourceError, match="OpenDocument"):
        read_text(Path("bad.odt"), data)


def test_odt_limits_content_part_before_reading(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(odt, "_MAX_PART", 10)
    with pytest.raises(SourceError, match="too large"):
        read_text(Path("large.odt"), odt_document("<text:p>Text</text:p>"))


def test_repeated_layout_does_not_expand() -> None:
    body = (
        '<text:p>Alpha<text:s text:c="1000"/>beta '
        '<text:a xlink:href="#local">internal link</text:a>.</text:p>'
        '<table:table><table:table-row table:number-rows-repeated="1000">'
        '<table:table-cell table:number-columns-repeated="1000">'
        "<text:p>Cell</text:p></table:table-cell>"
        "</table:table-row></table:table>"
    )
    assert read_text(Path("layout.odt"), odt_document(body)) == (
        "Alpha beta internal link.\n\nCell\n"
    )


def test_odt_input_uses_archive_limit_and_keeps_text_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(groundlint.cli, "_MAX_INPUT_BYTES", 80)
    path = tmp_path / "sample.odt"
    data = odt_document("<text:p>Short text.</text:p>")
    assert len(data) > 80
    path.write_bytes(data)
    assert groundlint.cli._read_input(str(path))[0] == "Short text.\n"
    path.write_bytes(odt_document("<text:p>" + "Long text. " * 20 + "</text:p>"))
    result = CliRunner().invoke(cli, ["check", str(path), "--no-llm", "--no-web"])
    assert result.exit_code == 2 and "holds more than 5 MB of text" in result.output


def test_output_cannot_replace_another_odt(tmp_path: Path) -> None:
    essay = tmp_path / "essay.md"
    essay.write_text("The synthetic warehouse contains 42 units.\n", encoding="utf-8")
    other = tmp_path / "notes.ODT"
    data = odt_document("<text:p>Synthetic notes.</text:p>")
    other.write_bytes(data)
    result = CliRunner().invoke(
        cli, ["check", str(essay), "--no-llm", "--no-web", "--json", str(other)]
    )
    assert result.exit_code == 2 and "not a groundlint report" in result.output
    assert other.read_bytes() == data


def test_odt_preserves_footnotes_endnotes_and_note_links() -> None:
    body = (
        "<text:p>The warehouse held 42 units"
        '<text:note text:note-class="footnote"><text:note-citation>1</text:note-citation>'
        "<text:note-body><text:p>Page 4 of "
        f'<text:a xlink:href="{_URL}">the filing</text:a>.</text:p>'
        "<text:p>Final count.</text:p></text:note-body></text:note>.</text:p>"
        "<text:list><text:list-item><text:p>The warehouse employed 7 people"
        '<text:note text:note-class="endnote"><text:note-citation>1</text:note-citation>'
        "<text:note-body><text:p>Staff register.</text:p></text:note-body>"
        "</text:note>.</text:p></text:list-item></text:list>"
        "<text:p>Storage was full"
        '<text:note text:note-class="footnote"><text:note-citation>*</text:note-citation>'
        "<text:note-body><text:p>Second footnote.</text:p></text:note-body></text:note>."
        '<text:note text:note-class="footnote"><text:note-citation>3</text:note-citation>'
        "<text:note-body><text:p/></text:note-body></text:note></text:p>"
    )
    markdown = odt.odt_to_markdown(odt_document(body))
    assert markdown == (
        "The warehouse held 42 units[^1].\n\n"
        "- The warehouse employed 7 people[^e1].\n\n"
        "Storage was full[^2].\n\n"
        f"[^1]: Page 4 of [the filing]({_URL}). Final count.\n\n"
        "[^e1]: Staff register.\n\n[^2]: Second footnote.\n"
    )
    parsed = parse_document(markdown)
    assert parsed.references["^1"].urls == [_URL]
    assert "Final count." in parsed.references["^1"].text
    assert parsed.references["^e1"].text == "Staff register."
    assert parsed.references["^2"].text == "Second footnote."
    assert _URL in parsed.url_lines


def test_odt_keeps_displayed_fields_and_generated_bibliography() -> None:
    body = (
        '<text:p>On <text:date text:date-value="2026-01-02">2 January 2026</text:date>, '
        "table <text:sequence>4</text:sequence> and section "
        '<text:bookmark-ref text:ref-name="section">2.1</text:bookmark-ref> '
        'cite <text:bibliography-mark text:identifier="study">[1]</text:bibliography-mark>.'
        "<office:annotation><text:p>private comment</text:p></office:annotation>"
        "<text:span><text:script>invisible script</text:script>"
        "<draw:frame><draw:text-box><text:p>text box</text:p></draw:text-box></draw:frame>"
        " Visible tail.</text:span></text:p>"
        "<text:bibliography><text:bibliography-source>"
        "<text:bibliography-entry-template><text:index-entry-span>template metadata"
        "</text:index-entry-span></text:bibliography-entry-template></text:bibliography-source>"
        "<text:index-body><text:index-title><text:p>References</text:p></text:index-title>"
        f'<text:p>[1] Synthetic study <text:a xlink:href="{_URL}">the filing</text:a>.</text:p>'
        "</text:index-body></text:bibliography>"
    )
    markdown = odt.odt_to_markdown(odt_document(body))
    assert markdown == (
        "On 2 January 2026, table 4 and section 2.1 cite [1]. Visible tail.\n\n"
        f"References\n\n[1] Synthetic study [the filing]({_URL}).\n"
    )
    assert parse_document(markdown).references["1"].urls == [_URL]


def test_odt_one_row_table_text_is_checked(tmp_path: Path) -> None:
    sentence = "The synthetic warehouse contains 42 units."
    second = "The synthetic warehouse employs 7 workers."
    body = (
        "<table:table><table:table-row><table:table-cell><text:p/>"
        "</table:table-cell></table:table-row>"
        "<table:table-row><table:table-cell>"
        f"<text:p>{sentence}</text:p><text:p>{second}</text:p>"
        "</table:table-cell><table:table-cell><text:p>Left | right</text:p>"
        "</table:table-cell></table:table-row></table:table>"
    )
    data = odt_document(body)
    assert odt.odt_to_markdown(data) == f"{sentence}\n\n{second}\n\nLeft | right\n"
    path = tmp_path / "layout.odt"
    path.write_bytes(data)
    source = tmp_path / "evidence.txt"
    source.write_text(f"{sentence}\n{second}\n", encoding="utf-8")
    result = CliRunner().invoke(
        cli, ["check", str(path), "-s", str(source), "--no-llm", "--no-web", "--json"]
    )
    assert result.exit_code == 0, result.output
    claims = json.loads(result.stdout)["claims"]
    assert sum(claim["verdict"] == "VERIFIED" for claim in claims) >= 2
