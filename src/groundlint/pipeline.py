"""Run every claim through link checks, string matching and, only if needed, the judge."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import replace
from datetime import datetime

from .extract import ParsedDocument, parse_document
from .judge import (
    CONTRADICTED,
    NOT_CHECKABLE,
    NOT_FOUND,
    Judgement,
    is_compound,
    judge_claim,
    split_claims,
)
from .llm import LLMError, Provider
from .matching import ALTERED, MISSING, Corpus
from .models import (
    Claim,
    ClaimResult,
    Evidence,
    JudgeInfo,
    LinkResult,
    LinkStatus,
    Report,
    SourceDoc,
    SourceSummary,
    Verdict,
)
from .retrieval import Chunk, Retriever, chunk_document
from .textutil import missing_numbers, truncate
from .web import Fetcher

DEFAULT_FAIL_ON = (Verdict.CONTRADICTED, Verdict.UNSUPPORTED, Verdict.BROKEN_LINK)
_FAILURES_BEFORE_GIVING_UP = 3

# progress(stage, done, total) with stage "links" or "claims"
Progress = Callable[[str, int, int], None]


def _no_progress(stage: str, done: int, total: int) -> None:
    return None


def verify(
    text: str,
    input_name: str,
    *,
    documents: list[SourceDoc],
    summaries: list[SourceSummary] | None = None,
    fetcher: Fetcher | None = None,
    provider: Provider | None = None,
    no_judge_reason: str = "model checks are off (--no-llm)",
    judge_expected: bool = False,
    atomize: bool = True,
    top_k: int = 4,
    concurrency: int = 1,
    progress: Progress = _no_progress,
) -> Report:
    """Check ``text`` against local ``documents`` and the pages it cites.

    ``fetcher=None`` turns web checks off. ``judge_expected`` marks the run as
    incomplete (exit code 2) if a claim needed a model and none could be used.
    """
    started = time.monotonic()
    parsed = parse_document(text)
    warnings: list[str] = []

    links = _check_links(parsed, fetcher, progress)
    verifier = _Verifier(documents, links, provider, no_judge_reason, top_k)
    claims = parsed.claims
    if provider and atomize:
        claims = verifier.split_compound(parsed, warnings)

    results: list[ClaimResult] = []
    skipped = parsed.skipped
    pool = ThreadPoolExecutor(max_workers=max(1, concurrency))
    try:
        futures = [pool.submit(verifier.verify_claim, claim) for claim in claims]
        for done, future in enumerate(as_completed(futures), 1):
            result = future.result()
            if result is None:
                skipped += 1
            else:
                results.append(result)
            progress("claims", done, len(futures))
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    results.sort(key=lambda r: r.claim.id)

    if parsed.orphan_markers:
        warnings.append(
            f"{parsed.orphan_markers} citation marker(s) like [1] have no reference list, "
            "so they could not be followed."
        )
    judge = None
    if provider:
        judge = JudgeInfo(provider.name, provider.model, provider.base_url, provider.local)
    failed = judge_expected and verifier.judge_needed_but_missing
    if failed and verifier.last_error:
        warnings.append(f"Some claims were not judged: {verifier.last_error}")

    return Report(
        input_name=input_name,
        generated_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        blocks=parsed.blocks,
        results=results,
        links=list(links.values()),
        link_lines=parsed.url_lines,
        sources=summaries or [],
        judge=judge,
        warnings=warnings,
        skipped=skipped,
        elapsed=time.monotonic() - started,
        judge_failed=failed,
    )


def _check_links(
    parsed: ParsedDocument, fetcher: Fetcher | None, progress: Progress
) -> dict[str, LinkResult]:
    urls = list(parsed.url_lines)
    if fetcher is None:
        detail = "web checks are off (--no-web)"
        return {url: LinkResult(url, LinkStatus.SKIPPED, detail) for url in urls}
    done = 0

    def finished(_: LinkResult) -> None:
        nonlocal done
        done += 1
        progress("links", done, len(urls))

    if urls:
        progress("links", 0, len(urls))
    return fetcher.fetch_all(urls, on_result=finished)


def _quoted(evidence: Evidence) -> str:
    return f"“{truncate(evidence.snippet, 200)}”"


class _Verifier:
    def __init__(
        self,
        documents: list[SourceDoc],
        links: dict[str, LinkResult],
        provider: Provider | None,
        no_judge_reason: str,
        top_k: int,
    ):
        self.documents = documents
        self.links = links
        self.provider = provider
        self.top_k = top_k
        self.judge_needed_but_missing = False
        self.last_error = "" if provider else no_judge_reason
        self._failures = 0
        self._gave_up = False
        self._lock = threading.RLock()  # guards the caches and the failure count
        self._corpora: dict[tuple[int, ...], Corpus] = {}
        self._retrievers: dict[tuple[int, ...], Retriever] = {}
        self._chunks: dict[int, list[Chunk]] = {}

    # --- atomic claims -------------------------------------------------------

    def split_compound(self, parsed: ParsedDocument, warnings: list[str]) -> list[Claim]:
        """Break compound sentences from paragraphs and lists into atomic claims."""
        prose = {
            s.id for b in parsed.blocks if b.kind in ("paragraph", "item") for s in b.sentences
        }
        targets = [
            c
            for c in parsed.claims
            if c.sentence_id in prose and not c.quotes and is_compound(c.text)
        ]
        if not targets or self.provider is None:
            return parsed.claims
        try:
            splits = split_claims(self.provider, [(c.text, c.context) for c in targets])
        except LLMError as exc:
            if exc.fatal:
                self._record_failure(exc)
            warnings.append(f"Compound sentences were checked whole: {exc}")
            return parsed.claims

        replacements = {c.id: parts for c, parts in zip(targets, splits, strict=True) if parts}
        claims: list[Claim] = []
        for claim in parsed.claims:
            for part in replacements.get(claim.id, [claim.text]):
                claims.append(replace(claim, id=len(claims) + 1, text=part))
        return claims

    # --- one claim -----------------------------------------------------------

    def verify_claim(self, claim: Claim) -> ClaimResult | None:
        """The verdict for one claim, or None if it turns out not to be checkable."""
        cited = claim.urls
        dead = [u for u in cited if self.links[u].status is LinkStatus.BROKEN]
        readable = [doc for u in cited if (doc := self.links[u].document)]
        unread = [u for u in cited if u not in dead and not self.links[u].document]
        if cited and not readable and not unread:
            return self._all_links_dead(claim, dead)

        web = [link.document for link in self.links.values() if link.document]
        if cited:
            pool, where = (
                (readable, "the cited page")
                if readable
                else (
                    self.documents,
                    "your sources",
                )
            )
        else:
            pool, where = (
                self.documents + web,
                "your sources" if self.documents else "the cited pages",
            )

        if pool:
            result = self._check(claim, pool, where)
            if result is None:
                return None
        else:
            why = "No source to check it against. Add --source files or cite a URL."
            if unread:
                why = f"The cited page could not be read ({self.links[unread[0]].detail})."
            result = ClaimResult(claim, Verdict.UNVERIFIABLE, why, "none")

        if readable and result.verdict is Verdict.UNSUPPORTED:
            self._cited_page_lacks_it(claim, result, unread)
        elif cited and not readable and pool:
            problem = self.links[unread[0]].detail
            if result.verdict is Verdict.UNSUPPORTED:
                result.verdict = Verdict.UNVERIFIABLE
                result.reason = (
                    f"The cited page could not be read ({problem}), "
                    "and your sources do not mention this."
                )
            else:
                result.warnings.append(f"The cited page was not read: {problem}")
        elif not cited and not self.documents and result.verdict is Verdict.UNSUPPORTED:
            result.verdict = Verdict.UNVERIFIABLE
            result.reason = (
                "Not found on the pages this document cites. Add --source files to check it."
            )
        self._apply_bad_citations(claim, result, dead)
        return result

    def _cited_page_lacks_it(self, claim: Claim, result: ClaimResult, unread: list[str]) -> None:
        if unread:
            result.verdict = Verdict.UNVERIFIABLE
            result.reason = (
                "The cited page that could be read does not support this, "
                f"and another could not be read ({self.links[unread[0]].detail})."
            )
        elif self.documents:
            local = self._check(claim, self.documents, "your sources")
            if local and local.verdict is Verdict.VERIFIED and local.evidence:
                result.warnings.append(
                    f"Not on the cited page, but {local.evidence[0].source} supports it: "
                    "the citation is wrong."
                )
                result.evidence.extend(local.evidence)

    def _apply_bad_citations(self, claim: Claim, result: ClaimResult, dead: list[str]) -> None:
        problems = [f"Broken link: {u} ({self.links[u].detail})" for u in dead]
        if claim.dangling:
            markers = ", ".join(claim.dangling)
            problems.append(f"Citation {markers} is not in the reference list.")
        if not problems:
            return
        if result.verdict in (Verdict.UNSUPPORTED, Verdict.UNVERIFIABLE):
            result.warnings.append(result.reason)
            result.verdict, result.reason, result.method = Verdict.BROKEN_LINK, problems[0], "link"
            result.warnings.extend(problems[1:])
        else:
            result.warnings.extend(problems)

    def _all_links_dead(self, claim: Claim, dead: list[str]) -> ClaimResult:
        detail = "; ".join(f"{u} ({self.links[u].detail})" for u in dead)
        result = ClaimResult(claim, Verdict.BROKEN_LINK, f"Cited link is broken: {detail}", "link")
        if not self.documents:
            return result
        # String matching only: the claim is already settled, so no model call is spent on it.
        local, _ = self._check_text(claim, self.documents, "your sources")
        if local and local.verdict is Verdict.CONTRADICTED:
            local.warnings.append(result.reason)
            return local
        if local and local.verdict is Verdict.VERIFIED and local.evidence:
            result.warnings.append(
                f"{local.evidence[0].source} does support the claim; only the link is wrong."
            )
            result.evidence = local.evidence
        return result

    # --- checking against a set of documents ----------------------------------

    def _check(self, claim: Claim, pool: list[SourceDoc], where: str) -> ClaimResult | None:
        decided, quoted = self._check_text(claim, pool, where)
        if decided:
            return decided
        missing = self._judge_missing()
        if missing:
            self.judge_needed_but_missing = True
            if claim.quotes:
                reason = "The quoted words are in the source. The rest was not checked (no model)."
                return ClaimResult(claim, Verdict.VERIFIED, reason, "quote", quoted)
            reason = f"Needs a model to judge it: {missing}"
            return ClaimResult(claim, Verdict.UNVERIFIABLE, reason, "none")
        return self._ask_judge(claim, pool, where, quoted)

    def _check_text(
        self, claim: Claim, pool: list[SourceDoc], where: str
    ) -> tuple[ClaimResult | None, list[Evidence]]:
        """String matching only. Returns a verdict if it settles the claim."""
        with self._lock:
            corpus = self._corpus(pool)
            matches = [corpus.find_quote(q) for q in claim.quotes]
            quoted = [m.evidence for m in matches if m.evidence]
            for match in matches:
                if match.status == ALTERED and match.evidence:
                    reason = f"Misquote. The source says: {_quoted(match.evidence)}"
                    found = [match.evidence]
                    return ClaimResult(claim, Verdict.CONTRADICTED, reason, "quote", found), found
            if any(m.status == MISSING for m in matches):
                reason = f"These quoted words do not appear in {where}."
                return ClaimResult(claim, Verdict.UNSUPPORTED, reason, "quote", quoted), quoted
            if same := corpus.find_sentence(claim.text):
                reason = "The source says this word for word."
                return ClaimResult(claim, Verdict.VERIFIED, reason, "exact", [same]), quoted
            if claim.bare_quote and matches:
                reason = f"The quotation appears in {where}."
                return ClaimResult(claim, Verdict.VERIFIED, reason, "quote", quoted), quoted
            if other := corpus.find_number_conflict(claim.text):
                reason = f"The source gives a different figure: {_quoted(other)}"
                return ClaimResult(claim, Verdict.CONTRADICTED, reason, "exact", [other]), quoted
        return None, quoted

    def _ask_judge(
        self, claim: Claim, pool: list[SourceDoc], where: str, quoted: list[Evidence]
    ) -> ClaimResult | None:
        assert self.provider is not None
        with self._lock:
            chunks = self._retriever(pool).search(claim.text, self.top_k)
        try:
            judgement = judge_claim(self.provider, claim.text, claim.context, chunks)
        except LLMError as exc:
            if not exc.refusal:
                self._record_failure(exc)
                self.judge_needed_but_missing = True
            reason = f"The model could not judge this: {exc}"
            return ClaimResult(claim, Verdict.UNVERIFIABLE, reason, "none", quoted)
        with self._lock:
            self._failures = 0
        return self._from_judgement(claim, judgement, chunks, where, quoted)

    def _from_judgement(
        self,
        claim: Claim,
        judgement: Judgement,
        chunks: list[Chunk],
        where: str,
        quoted: list[Evidence],
    ) -> ClaimResult | None:
        label, reason = judgement.label, judgement.reason
        evidence = [judgement.evidence] if judgement.evidence else quoted
        if label == NOT_CHECKABLE:
            if not (claim.urls or claim.quotes or any(c.isdigit() for c in claim.text)):
                return None
            reason = reason or "The model does not consider this a checkable fact."
            return ClaimResult(claim, Verdict.UNVERIFIABLE, reason, "llm")
        if label == NOT_FOUND:
            reason = reason or f"Nothing in {where} supports this."
            return ClaimResult(claim, Verdict.UNSUPPORTED, reason, "llm", quoted)
        if label == CONTRADICTED:
            reason = reason or "A source says otherwise."
            result = ClaimResult(claim, Verdict.CONTRADICTED, reason, "llm", evidence)
        else:
            reason = reason or "A source supports this."
            result = ClaimResult(claim, Verdict.VERIFIED, reason, "llm", evidence)
            seen = " ".join(chunk.text for chunk in chunks)
            if figures := missing_numbers(claim.text, seen):
                result.warnings.append(
                    f"Double-check {', '.join(figures)}: not found in the passages the model read."
                )
        if not judgement.quoted:
            result.warnings.append("The model did not quote its evidence exactly; double-check it.")
        return result

    # --- shared state ----------------------------------------------------------

    def _judge_missing(self) -> str:
        if self.provider is None or self._gave_up:
            return self.last_error
        return ""

    def _record_failure(self, error: LLMError) -> None:
        with self._lock:
            self._failures += 1
            self.last_error = str(error)
            if error.fatal or self._failures >= _FAILURES_BEFORE_GIVING_UP:
                self._gave_up = True

    def _corpus(self, pool: list[SourceDoc]) -> Corpus:
        key = tuple(map(id, pool))
        if key not in self._corpora:
            self._corpora[key] = Corpus(pool)
        return self._corpora[key]

    def _retriever(self, pool: list[SourceDoc]) -> Retriever:
        key = tuple(map(id, pool))
        if key not in self._retrievers:
            chunks: list[Chunk] = []
            for document in pool:
                if id(document) not in self._chunks:
                    self._chunks[id(document)] = chunk_document(document)
                chunks.extend(self._chunks[id(document)])
            self._retrievers[key] = Retriever(chunks)
        return self._retrievers[key]
