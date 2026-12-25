"""Report formats and the wording they share."""

from __future__ import annotations

from ..models import Evidence, Report, Verdict

# Display order. It keeps similar status colours apart in the HTML score bar.
VERDICT_ORDER = (
    Verdict.VERIFIED,
    Verdict.BROKEN_LINK,
    Verdict.CONTRADICTED,
    Verdict.UNSUPPORTED,
    Verdict.UNVERIFIABLE,
)
SHORT_NAMES = {
    Verdict.VERIFIED: "verified",
    Verdict.BROKEN_LINK: "broken link",
    Verdict.CONTRADICTED: "contradicted",
    Verdict.UNSUPPORTED: "unsupported",
    Verdict.UNVERIFIABLE: "unverifiable",
}


def evidence_label(evidence: Evidence) -> str:
    return evidence.source + (f", p. {evidence.page}" if evidence.page else "")


def score_text(report: Report) -> str:
    if report.score is None:
        return "n/a"
    percent = round(report.score * 100)
    if report.score < 1:
        percent = min(percent, 99)  # never round a failure up to a clean sheet
    return f"{percent}%"


def judge_text(report: Report) -> str:
    if report.judge is None:
        return "none (links and string matching only)"
    where = "local" if report.judge.local else "remote"
    return f"{report.judge.provider} {report.judge.model} ({where})"
