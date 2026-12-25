"""A Markdown summary, suited to pull-request comments and CI job summaries."""

from __future__ import annotations

from .. import __version__
from ..models import ClaimResult, Report, Verdict
from ..sources import REPORT_MARKER
from ..textutil import collapse
from . import SHORT_NAMES, VERDICT_ORDER, evidence_label, judge_text, score_text

_ICONS = {
    Verdict.VERIFIED: "✅",
    Verdict.BROKEN_LINK: "🔗",
    Verdict.CONTRADICTED: "❌",
    Verdict.UNSUPPORTED: "🟠",
    Verdict.UNVERIFIABLE: "⚪",
}


def _safe(text: str) -> str:
    """Keep quoted material from becoming markup, table breaks or user mentions."""
    text = collapse(text).replace("&", "&amp;").replace("<", "&lt;")
    return text.replace("|", "\\|").replace("@", "&#64;").replace("![", "!\\[")


def _detail(result: ClaimResult) -> list[str]:
    out = [
        f"### {_ICONS[result.verdict]} {result.verdict.label} (line {result.claim.line})",
        "",
        f"> {_safe(result.claim.text)}",
        "",
        _safe(result.reason),
        "",
    ]
    for evidence in result.evidence:
        out += [f"*{_safe(evidence_label(evidence))}:* “{_safe(evidence.snippet)}”", ""]
    out += [f"- ⚠️ {_safe(w)}" for w in result.warnings]
    return [*out, ""] if result.warnings else out


def render(report: Report) -> str:
    counts = report.counts()
    tally = " · ".join(f"{counts[v]} {SHORT_NAMES[v]}" for v in VERDICT_ORDER)
    out = [
        REPORT_MARKER,
        f"# groundlint report: {_safe(report.input_name)}",
        "",
        f"**{score_text(report)} verified** of {report.checked} checked claims. {tally}.",
        "",
        f"Judge: {_safe(judge_text(report))}. Generated {report.generated_at} "
        f"by groundlint {__version__}.",
        "",
    ]
    out += [f"> ⚠️ {_safe(warning)}" for warning in report.warnings]
    problems = [r for r in report.results if r.verdict is not Verdict.VERIFIED]
    if problems:
        out += ["", "## Needs attention", ""]
        for result in problems:
            out += _detail(result)
    if report.results:
        out += ["## All claims", "", "| Line | Verdict | Claim | Why |", "|---|---|---|---|"]
        out += [
            f"| {r.claim.line} | {_ICONS[r.verdict]} {SHORT_NAMES[r.verdict]} "
            f"| {_safe(r.claim.text)} | {_safe(r.reason)} |"
            for r in report.results
        ]
        out.append("")
    if report.links:
        out += ["## Links", "", "| Status | URL | Detail |", "|---|---|---|"]
        out += [
            f"| {link.status.value} | {_safe(link.url)} | {_safe(link.detail)} |"
            for link in report.links
        ]
        out.append("")
    if report.sources:
        out += ["## Sources", ""]
        out += [
            f"- {_safe(s.name)}: {_safe(s.error) if s.error else f'{s.pages} page(s)'}"
            for s in report.sources
        ]
        out.append("")
    out.append("_Automated check. Read the evidence before relying on a verdict._")
    return "\n".join(out) + "\n"
