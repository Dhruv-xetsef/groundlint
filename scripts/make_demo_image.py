"""Redraw docs/demo.svg, the README image, from a real run of the demo.

    python scripts/make_demo_image.py

It requests the demo's links and uses a local model if one is running.
"""

from __future__ import annotations

import io
import os
from pathlib import Path

from rich.console import Console
from rich.terminal_theme import MONOKAI
from rich.text import Text

from groundlint.llm import create_provider, detect_local
from groundlint.pipeline import verify
from groundlint.report import terminal
from groundlint.sources import load_sources
from groundlint.web import Fetcher

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "src" / "groundlint" / "demo"


def main() -> None:
    os.chdir(DEMO)  # so that paths look as they do for a user
    documents, summaries = load_sources(["sources"])
    found, reason = detect_local(os.environ)
    provider = create_provider(found[0], base_url=found[1], model=found[2]) if found else None
    print(f"model: {provider.model if provider else reason}")
    with Fetcher() as fetcher:
        report = verify(
            Path("report.md").read_text(encoding="utf-8"),
            "report.md",
            documents=documents,
            summaries=summaries,
            fetcher=fetcher,
            provider=provider,
            no_judge_reason=reason,
            judge_expected=True,
        )
    if provider:
        provider.close()

    console = Console(
        record=True,
        width=108,
        highlight=False,
        file=io.StringIO(),
        force_terminal=True,
        color_system="truecolor",
        legacy_windows=False,
    )
    console.print(Text("$ groundlint report.md --source sources\n", style="bold"))
    terminal.render(report, console)
    image = ROOT / "docs" / "demo.svg"
    svg = console.export_svg(title="groundlint demo", theme=MONOKAI, unique_id="groundlint")
    image.write_text(svg, encoding="utf-8", newline="\n")
    print(f"wrote {image}")


if __name__ == "__main__":
    main()
