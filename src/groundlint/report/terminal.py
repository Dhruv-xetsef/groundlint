"""The colour-coded terminal report.

Everything shown comes from untrusted files, so it is passed to rich as plain
``Text`` and never parsed as markup.
"""

from __future__ import annotations

from dataclasses import replace

from rich import box
from rich.console import Console
from rich.table import Table
from rich.text import Text

from .. import __version__
from ..models import ClaimResult, LinkStatus, Report, Verdict
from ..textutil import truncate
from . import SHORT_NAMES, VERDICT_ORDER, evidence_label, judge_text, score_text

_STYLES = {
    Verdict.VERIFIED: ("✓", "+", "green"),
    Verdict.BROKEN_LINK: ("!", "!", "yellow"),
    Verdict.CONTRADICTED: ("✗", "x", "red"),
    Verdict.UNSUPPORTED: ("?", "?", "dark_orange"),
    Verdict.UNVERIFIABLE: ("–", "-", "bright_black"),
}
_WIDE = 96  # narrower terminals get one block per claim instead of a table


def _symbol(console: Console, verdict: Verdict) -> str:
    fancy, plain, _ = _STYLES[verdict]
    # Only the old Windows console lacks these glyphs; files and pipes take UTF-8.
    return plain if console.legacy_windows and console.is_terminal else fancy


def _badge(console: Console, verdict: Verdict) -> Text:
    name = verdict.value.replace("_", " ")
    return Text(f"{_symbol(console, verdict)} {name}", style=f"bold {_STYLES[verdict][2]}")


def _short_names(report: Report) -> dict[str, str]:
    """File names without folders, wherever that is still unambiguous."""
    files = {source.name: source.name.rsplit("/", 1)[-1] for source in report.sources}
    taken = list(files.values())
    return {path: name for path, name in files.items() if taken.count(name) == 1}


def _explanation(result: ClaimResult, verbose: bool, names: dict[str, str]) -> Text:
    text = Text(result.reason)
    for evidence in result.evidence[: None if verbose else 1]:
        if not verbose and evidence.source in names:
            evidence = replace(evidence, source=names[evidence.source])
        text.append(f"\n{evidence_label(evidence)}", style="cyan")
        if verbose:
            text.append(f": “{truncate(evidence.snippet, 400)}”", style="dim")
    for warning in result.warnings:
        text.append(f"\nnote: {warning}", style="yellow")
    return text


def render(report: Report, console: Console, *, verbose: bool = False, quiet: bool = False) -> None:
    if not quiet:
        _header(report, console)
        if report.results:
            _claims(report, console, verbose)
        _links(report, console, verbose)
    for warning in report.warnings:
        console.print(Text(f"warning: {warning}", style="yellow"))
    _summary(report, console)


def _header(report: Report, console: Console) -> None:
    title = Text("groundlint ", style="bold")
    title.append(f"{__version__}  ", style="dim")
    title.append(report.input_name, style="bold cyan")
    console.print(title)
    facts = f"judge: {judge_text(report)}"
    if report.sources:
        loaded = sum(1 for s in report.sources if not s.error)
        facts += f"  ·  sources: {loaded} of {len(report.sources)} loaded"
    facts += f"  ·  links: {len(report.links)}"
    console.print(Text(facts, style="dim"))
    for source in report.sources:
        if source.error:
            console.print(Text(f"skipped source {source.name}: {source.error}", style="yellow"))


def _claims(report: Report, console: Console, verbose: bool) -> None:
    names = _short_names(report)
    if console.width < _WIDE:
        console.print()
        for result in report.results:
            line = _badge(console, result.verdict)
            line.append(f"  line {result.claim.line}", style="dim")
            console.print(line)
            console.print(Text(f"  {result.claim.text}"))
            detail = _explanation(result, verbose, names)
            for part in detail.split("\n"):
                console.print(Text("  ").append_text(part), style="dim")
            console.print()
        return
    table = Table(box=box.SIMPLE_HEAD, expand=True, pad_edge=False, header_style="bold")
    table.add_column("Line", justify="right", style="dim", no_wrap=True)
    table.add_column("Verdict", no_wrap=True)
    table.add_column("Claim", ratio=5, overflow="fold")
    table.add_column("Why", ratio=6, overflow="fold")
    for index, result in enumerate(report.results):
        if index:
            table.add_row("", "", "", "")
        table.add_row(
            str(result.claim.line),
            _badge(console, result.verdict),
            Text(result.claim.text),
            _explanation(result, verbose, names),
        )
    console.print(table)


def _links(report: Report, console: Console, verbose: bool) -> None:
    shown = [
        link
        for link in report.links
        if verbose or link.status in (LinkStatus.BROKEN, LinkStatus.BLOCKED, LinkStatus.ERROR)
    ]
    if not shown:
        return
    console.print(Text("Links", style="bold"))
    colours = {LinkStatus.OK: "green", LinkStatus.BROKEN: "red", LinkStatus.SKIPPED: "bright_black"}
    for link in shown:
        lines = ", ".join(map(str, report.link_lines.get(link.url, [])))
        row = Text(f"  {link.status.value:<8}", style=colours.get(link.status, "yellow"))
        row.append(link.url)
        console.print(row, soft_wrap=True)  # keep URLs whole so they stay clickable
        note = link.detail or (f"HTTP {link.http_status}" if link.http_status else "")
        where = f"line {lines}" if lines else ""
        console.print(Text(" " * 10 + " · ".join(filter(None, [note, where])), style="dim"))
    console.print()


def _summary(report: Report, console: Console) -> None:
    counts = report.counts()
    line = Text()
    if report.score is None:
        line.append("No claim could be checked", style="bold")
    else:
        line.append(f"{score_text(report)} verified", style="bold")
        line.append(f" ({counts[Verdict.VERIFIED]} of {report.checked} checked claims)")
    for verdict in VERDICT_ORDER[1:]:
        if counts[verdict]:
            line.append("  ·  ")
            label = f"{_symbol(console, verdict)} {counts[verdict]} {SHORT_NAMES[verdict]}"
            line.append(label, style=_STYLES[verdict][2])
    broken = len(report.broken_links)
    if broken and not counts[Verdict.BROKEN_LINK]:
        line.append(f"  ·  {broken} dead link{'s' if broken > 1 else ''}", style="yellow")
    line.append(f"  ·  {report.elapsed:.1f}s", style="dim")
    console.print(line)
