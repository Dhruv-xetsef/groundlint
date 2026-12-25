"""Plain data types shared across groundlint."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import Enum


class Verdict(str, Enum):
    """Outcome of checking one claim."""

    VERIFIED = "VERIFIED"
    CONTRADICTED = "CONTRADICTED"
    UNSUPPORTED = "UNSUPPORTED"
    BROKEN_LINK = "BROKEN_LINK"
    UNVERIFIABLE = "UNVERIFIABLE"

    @property
    def label(self) -> str:
        labels = {"UNSUPPORTED": "UNSUPPORTED / HALLUCINATED", "BROKEN_LINK": "BROKEN LINK"}
        return labels.get(self.value, self.value)


class LinkStatus(str, Enum):
    OK = "ok"
    BROKEN = "broken"  # 404/410, unknown domain, soft 404
    BLOCKED = "blocked"  # the site refuses automated requests
    ERROR = "error"  # timeouts, server errors, unreadable content
    SKIPPED = "skipped"  # offline, --no-web, or a private address


@dataclass(frozen=True)
class Page:
    text: str
    number: int | None = None


@dataclass
class SourceDoc:
    """A loaded piece of evidence: a local file or a fetched web page."""

    name: str
    kind: str  # "pdf" | "text" | "web" | "web-pdf"
    pages: list[Page]
    url: str | None = None
    title: str = ""


@dataclass
class LinkResult:
    url: str
    status: LinkStatus
    detail: str = ""
    http_status: int | None = None
    final_url: str | None = None
    title: str = ""
    document: SourceDoc | None = None


@dataclass
class Evidence:
    """A passage copied verbatim from a source. Never model-generated."""

    source: str
    snippet: str
    page: int | None = None
    url: str | None = None


@dataclass
class Claim:
    id: int
    text: str
    sentence_id: int
    line: int
    context: str = ""
    urls: list[str] = field(default_factory=list)
    quotes: list[str] = field(default_factory=list)
    dangling: list[str] = field(default_factory=list)  # citation markers that point nowhere
    bare_quote: bool = False  # a block quote with no attribution


@dataclass
class ClaimResult:
    claim: Claim
    verdict: Verdict
    reason: str
    method: str  # "exact" | "quote" | "llm" | "link" | "none"
    evidence: list[Evidence] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class Sentence:
    id: int
    text: str  # inline Markdown exactly as written
    line: int


@dataclass
class Block:
    """A structural piece of the input, used for parsing and for the HTML report."""

    kind: str  # heading | paragraph | item | quote | code | table | reference | rule
    line: int
    level: int = 0
    marker: str = ""
    text: str = ""
    lines: list[tuple[int, str]] = field(default_factory=list)
    sentences: list[Sentence] = field(default_factory=list)
    header: list[str] = field(default_factory=list)
    rows: list[tuple[int, list[str]]] = field(default_factory=list)


@dataclass
class SourceSummary:
    name: str
    kind: str
    pages: int
    error: str | None = None


@dataclass
class JudgeInfo:
    provider: str
    model: str
    base_url: str
    local: bool


@dataclass
class Report:
    input_name: str
    generated_at: str
    blocks: list[Block]
    results: list[ClaimResult]
    links: list[LinkResult]
    link_lines: dict[str, list[int]]
    sources: list[SourceSummary]
    judge: JudgeInfo | None
    warnings: list[str] = field(default_factory=list)
    skipped: int = 0
    elapsed: float = 0.0
    judge_failed: bool = False  # a judge was wanted but could not be used

    def counts(self) -> dict[Verdict, int]:
        counts = {verdict: 0 for verdict in Verdict}
        for result in self.results:
            counts[result.verdict] += 1
        return counts

    @property
    def checked(self) -> int:
        """Claims that received a real verdict (everything except UNVERIFIABLE)."""
        return sum(1 for r in self.results if r.verdict is not Verdict.UNVERIFIABLE)

    @property
    def score(self) -> float | None:
        """Share of checked claims that are verified, or None if nothing was checked."""
        if not self.checked:
            return None
        return self.counts()[Verdict.VERIFIED] / self.checked

    @property
    def broken_links(self) -> list[LinkResult]:
        return [link for link in self.links if link.status is LinkStatus.BROKEN]

    def exit_code(self, fail_on: Iterable[Verdict]) -> int:
        """0 = clean, 1 = problems found, 2 = the judge was needed but unavailable."""
        wanted = set(fail_on)
        if any(r.verdict in wanted for r in self.results):
            return 1
        if Verdict.BROKEN_LINK in wanted and self.broken_links:
            return 1
        return 2 if self.judge_failed else 0
