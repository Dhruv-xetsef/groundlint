import json
from collections.abc import Callable
from pathlib import Path

import httpx2
import pytest

from conftest import (
    DEMO,
    FakeProvider,
    claim_in,
    demo_web,
    make_fetcher,
    verdict,
)
from groundlint.llm import LLMError
from groundlint.models import Report, Verdict
from groundlint.pipeline import DEFAULT_FAIL_ON, verify
from groundlint.sources import load_sources

REPORT = (DEMO / "report.md").read_text(encoding="utf-8")


def judge_demo(system: str, user: str) -> str:
    assert "Monty Python's Flying Circus" in claim_in(user)  # the only claim left for the model
    return verdict("SUPPORTED", "he decided to call the language Python")


def run(text: str = REPORT, sources: bool = True, **options: object) -> Report:
    documents = load_sources([DEMO / "sources"])[0] if sources else []
    options.setdefault("fetcher", make_fetcher(demo_web()))
    return verify(text, "report.md", documents=documents, **options)


def verdicts(report: Report) -> list[str]:
    return [r.verdict.value for r in report.results]


def test_demo_with_a_model() -> None:
    provider = FakeProvider(judge_demo)
    report = run(provider=provider, judge_expected=True)
    assert verdicts(report) == [
        "VERIFIED",
        "CONTRADICTED",
        "VERIFIED",
        "CONTRADICTED",
        "UNSUPPORTED",
        "VERIFIED",
        "VERIFIED",
        "BROKEN_LINK",
    ]
    assert len(provider.prompts) == 1  # everything else was settled without the model
    monty = report.results[6]
    assert monty.method == "llm" and monty.evidence[0].url.endswith("general.html")
    assert report.exit_code(DEFAULT_FAIL_ON) == 1
    assert report.score == pytest.approx(4 / 8)


def test_without_a_model_only_judged_claims_are_unverifiable() -> None:
    report = run()
    assert verdicts(report).count("UNVERIFIABLE") == 1 and not report.judge_failed
    wanted = run(judge_expected=True, no_judge_reason="no server")
    assert wanted.judge_failed and "no server" in wanted.warnings[0]


def test_without_web_access_links_are_not_judged_broken() -> None:
    report = run(fetcher=None)
    assert "BROKEN_LINK" not in verdicts(report) and not report.broken_links
    market = report.results[-1]
    assert "cited page was not read" in market.warnings[0] and "--no-web" in market.warnings[0]


CLEAN = (
    "Northwind Robotics reported revenue of $48.2 million in fiscal 2025, "
    "up 31% from the prior year."
)


def test_exit_codes() -> None:
    assert run(CLEAN).exit_code(DEFAULT_FAIL_ON) == 0
    unjudged = run("Northwind sells umbrellas to penguins.", judge_expected=True)
    assert unjudged.exit_code(DEFAULT_FAIL_ON) == 2
    assert unjudged.exit_code({Verdict.UNVERIFIABLE}) == 1


def web_claim(url: str, claim: str = "The language has a comedy name") -> str:
    return f"{claim} [here]({url}).\n"


def test_cited_page_that_cannot_be_read_is_not_called_a_hallucination() -> None:
    url = "https://paywalled.example/a"
    pages = {url: httpx2.Response(403)}
    provider = FakeProvider(lambda s, u: verdict("NOT_FOUND"))
    report = run(web_claim(url), fetcher=make_fetcher(pages), provider=provider)
    assert verdicts(report) == ["UNVERIFIABLE"] and "403" in report.results[0].reason


def test_wrong_citation_is_reported_when_local_sources_do_support_it() -> None:
    url = "https://other.example/page"
    pages = {url: httpx2.Response(200, text="This page is about gardening and nothing else. " * 9)}
    text = f"The Nimbus control software is [written]({url}) in Python, the team says."

    def reply(system: str, user: str) -> str:
        if "gardening" in user:
            return verdict("NOT_FOUND")
        return verdict("SUPPORTED", "The Nimbus control software is written in Python.")

    report = run(text, fetcher=make_fetcher(pages), provider=FakeProvider(reply))
    result = report.results[0]
    assert result.verdict is Verdict.UNSUPPORTED
    assert "the citation is wrong" in result.warnings[0]


def test_dead_link_keeps_a_contradiction_and_flags_the_link() -> None:
    dead = "https://gone.example/x"
    claim = "The company ended the year with 420 full-time employees [1]."
    text = f"{claim}\n\n## References\n\n1. {dead}\n"
    report = run(text, fetcher=make_fetcher({}))
    assert verdicts(report) == ["CONTRADICTED"]
    assert "Cited link is broken" in report.results[0].warnings[0]


def test_dangling_citation_is_broken() -> None:
    text = "Sales grew a great deal in Europe [4].\n\n## References\n\n1. https://x.example\n"
    report = run(text, sources=False, fetcher=make_fetcher({}))
    assert verdicts(report) == ["BROKEN_LINK"] and "[4]" in report.results[0].reason


def test_uncited_claim_without_sources() -> None:
    report = run("Penguins can fly to the moon every winter.", sources=False)
    assert verdicts(report) == ["UNVERIFIABLE"] and "--source" in report.results[0].reason


def test_model_outage_stops_after_a_few_failures() -> None:
    calls = []

    def failing(system: str, user: str) -> str:
        calls.append(1)
        raise LLMError("timed out")

    text = "\n\n".join(f"Penguins invented umbrella number {n}." for n in range(8))
    report = run(text, provider=FakeProvider(failing), judge_expected=True)
    assert len(calls) == 3 and set(verdicts(report)) == {"UNVERIFIABLE"}
    assert report.judge_failed and "timed out" in report.warnings[-1]


def test_refusals_do_not_count_as_an_outage() -> None:
    def refusing(system: str, user: str) -> str:
        raise LLMError("declined", refusal=True)

    text = "\n\n".join(f"Penguins invented umbrella number {n}." for n in range(5))
    provider = FakeProvider(refusing)
    report = run(text, provider=provider, judge_expected=True)
    assert len(provider.prompts) == 5 and not report.judge_failed


def test_opinions_are_dropped_when_the_model_says_so() -> None:
    provider = FakeProvider(lambda s, u: verdict("NOT_CHECKABLE"))
    report = run("This is a truly wonderful product for everyone.", provider=provider)
    assert report.results == [] and report.skipped == 1


def test_compound_sentences_are_checked_claim_by_claim() -> None:
    sentence = "Revenue was $48.2 million in fiscal 2025 and the company had 420 employees."
    parts = ["Revenue was $48.2 million in fiscal 2025.", "The company had 420 employees."]

    def reply(system: str, user: str) -> str:
        if "Split each sentence" in system:
            return json.dumps({"sentences": [{"id": 1, "claims": parts}]})
        label = "CONTRADICTED" if "420" in claim_in(user) else "SUPPORTED"
        return verdict(label, "The company ended the year with 310 full-time employees.")

    report = run(sentence, provider=FakeProvider(reply), concurrency=4)
    assert [(r.claim.text, r.verdict.value) for r in report.results] == [
        (parts[0], "VERIFIED"),
        (parts[1], "CONTRADICTED"),
    ]
    assert report.results[0].claim.sentence_id == report.results[1].claim.sentence_id


def test_unconfirmed_figures_get_a_warning(make_pdf: Callable[..., Path]) -> None:
    documents = load_sources([make_pdf("The depot stores many pallets of goods.")])[0]
    provider = FakeProvider(lambda s, u: verdict("SUPPORTED", "stores many pallets of goods"))
    report = verify("The depot stores 900 pallets.", "r", documents=documents, provider=provider)
    assert "Double-check 900" in report.results[0].warnings[0]
