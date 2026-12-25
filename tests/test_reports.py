import io
import json
import re

import pytest
from rich.console import Console

from conftest import DEMO, demo_web, make_fetcher
from groundlint.models import Report, Verdict
from groundlint.pipeline import DEFAULT_FAIL_ON, verify
from groundlint.report import html_report, json_report, markdown_report, score_text, terminal
from groundlint.sources import REPORT_MARKER, load_sources

HOSTILE = """# Title <script>alert('h')</script>

Claim one says <script>alert(1)</script> and [a link](javascript:alert(2)) in 2025.

The report said "<img src=x onerror=alert(3)> is real and very big" in 2025.

| <b>Name</b> | Value |
|---|---|
| </td><script>alert(4)</script> | 2025 |

[bold red]Not rich markup[/bold red] appeared 5 times. Mail @everyone | now.
"""


def build(text: str | None = None) -> Report:
    documents, summaries = load_sources([DEMO / "sources"])
    text = text or (DEMO / "report.md").read_text(encoding="utf-8")
    return verify(
        text,
        "report.md",
        documents=documents,
        summaries=summaries,
        fetcher=make_fetcher(demo_web()),
    )


def printed(report: Report, width: int, **options: bool) -> str:
    stream = io.StringIO()
    terminal.render(report, Console(file=stream, width=width, highlight=False), **options)
    return stream.getvalue()


def test_json_has_verdicts_evidence_pages_and_links() -> None:
    report = build()
    data = json.loads(json_report.render(report, report.exit_code(DEFAULT_FAIL_ON)))
    assert data["schema_version"] == 1 and data["summary"]["exit_code"] == 1
    assert data["summary"]["verdicts"]["BROKEN_LINK"] == 1
    assert data["claims"][3]["verdict"] == "CONTRADICTED"
    assert data["claims"][3]["evidence"][0]["page"] == 2
    assert {link["status"] for link in data["links"]} == {"ok", "broken"}
    assert data["judge"] is None


def test_html_is_self_contained_and_highlights_the_document() -> None:
    page = html_report.render(build())
    assert page.startswith("<!DOCTYPE html>") and "Content-Security-Policy" in page
    assert not re.findall(r"<(?:script|img|link|iframe)\b[^>]*\b(?:src|href)=", page)
    assert "@import" not in page and "url(" not in page
    for css_class in ("s v-ok", "s v-bad", "s v-none", "s v-link", "s v-skip"):
        assert f'class="{css_class}"' in page
    assert "page 2" in page and 'class="dead"' in page


def test_hostile_text_stays_text_in_html() -> None:
    page = html_report.render(build(HOSTILE))
    assert "&lt;script&gt;" in page
    assert "<script>alert" not in page and "<img" not in page
    assert 'href="javascript' not in page
    assert page.count("<script>") == 1  # only the report's own


def test_markdown_is_marked_and_escaped() -> None:
    text = markdown_report.render(build(HOSTILE))
    assert text.startswith(REPORT_MARKER)
    assert "<script" not in text and "@everyone" not in text


@pytest.mark.parametrize("width", [70, 140])
def test_terminal_shows_every_claim_and_never_parses_markup(width: int) -> None:
    out = printed(build(), width)
    for word in ("VERIFIED", "CONTRADICTED", "UNSUPPORTED", "BROKEN LINK", "UNVERIFIABLE"):
        assert word in out
    assert "[bold red]" in printed(build(HOSTILE), width)


def test_terminal_quiet_and_verbose() -> None:
    report = build()
    assert "Claim" not in printed(report, 120, quiet=True)
    assert "43% verified" in printed(report, 120, quiet=True)
    assert "general.html" in printed(report, 160, verbose=True)


def test_score_never_rounds_up_to_clean() -> None:
    report = build()
    report.results = report.results[:1] * 299 + report.results[1:2]
    assert report.results[-1].verdict is Verdict.CONTRADICTED
    assert score_text(report) == "99%"
