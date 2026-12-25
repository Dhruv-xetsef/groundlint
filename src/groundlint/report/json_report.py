"""Machine-readable results for scripts and CI."""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import Any

from .. import __version__
from ..models import Report

SCHEMA_VERSION = 1


def to_dict(report: Report, exit_code: int) -> dict[str, Any]:
    counts = report.counts()
    return {
        "schema_version": SCHEMA_VERSION,
        "tool": {"name": "groundlint", "version": __version__},
        "input": report.input_name,
        "generated_at": report.generated_at,
        "summary": {
            "claims": len(report.results),
            "checked": report.checked,
            "verified_ratio": None if report.score is None else round(report.score, 4),
            "verdicts": {verdict.value: count for verdict, count in counts.items()},
            "broken_links": len(report.broken_links),
            "skipped_sentences": report.skipped,
            "elapsed_seconds": round(report.elapsed, 3),
            "exit_code": exit_code,
        },
        "judge": asdict(report.judge) if report.judge else None,
        "sources": [asdict(source) for source in report.sources],
        "claims": [
            {
                "id": r.claim.id,
                "line": r.claim.line,
                "text": r.claim.text,
                "verdict": r.verdict.value,
                "reason": r.reason,
                "method": r.method,
                "citations": r.claim.urls,
                "evidence": [asdict(e) for e in r.evidence],
                "warnings": r.warnings,
            }
            for r in report.results
        ],
        "links": [
            {
                "url": link.url,
                "status": link.status.value,
                "http_status": link.http_status,
                "detail": link.detail,
                "final_url": link.final_url,
                "title": link.title,
                "lines": report.link_lines.get(link.url, []),
            }
            for link in report.links
        ],
        "warnings": report.warnings,
    }


def render(report: Report, exit_code: int) -> str:
    return json.dumps(to_dict(report, exit_code), indent=2, ensure_ascii=False) + "\n"
