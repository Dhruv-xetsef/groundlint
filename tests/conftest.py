"""Shared fixtures. Every test runs offline: real connections are refused."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import shutil
import socket
import zipfile
from collections.abc import Callable
from pathlib import Path

import httpx2
import pytest

from groundlint.llm import Provider
from groundlint.web import Fetcher

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "src" / "groundlint" / "demo"
DEMO_PDF = DEMO / "sources" / "northwind-annual-report.pdf"

FAQ_URL = "https://docs.python.org/3/faq/general.html"
DEAD_URL = "https://www.python.org/this-market-study-does-not-exist-2025"
FAQ_HTML = """<html><head><title>General Python FAQ</title></head><body>
<nav>Index | Modules</nav><h2>Why is it called Python?<a class="headerlink">¶</a></h2>
<p>When he began implementing Python, Guido van Rossum was also reading the published scripts
from “Monty Python’s Flying Circus”, a BBC comedy series from the 1970s. Van Rossum thought he
needed a name that was short, unique, and slightly mysterious, so he decided to call the
language Python.<sup><a>[1]</a></sup></p></body></html>"""


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No user settings, no keys, no proxies, no network, and a throw-away directory."""
    for name in list(os.environ):
        upper = name.upper()
        if (
            upper.startswith(("GROUNDLINT_", "ANTHROPIC_"))
            or upper.endswith(("_API_KEY", "_PROXY"))
            or upper == "OLLAMA_HOST"
        ):
            monkeypatch.delenv(name)
    monkeypatch.setenv("GROUNDLINT_CONFIG", str(tmp_path / "config.toml"))
    monkeypatch.chdir(tmp_path)

    def refuse(*args: object, **kwargs: object) -> None:
        raise ConnectionRefusedError("the tests run offline")

    def no_dns(*args: object, **kwargs: object) -> None:
        raise socket.gaierror("the tests run offline")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", no_dns)


def resolve_public(host: str, port: int, **kwargs: object) -> list:
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]


def make_fetcher(pages: dict[str, httpx2.Response] | Callable, **options: object) -> Fetcher:
    """A Fetcher whose web is the given ``{url: response}`` table (or a handler)."""

    def from_table(request: httpx2.Request) -> httpx2.Response:
        url = str(request.url)
        return pages[url] if url in pages else httpx2.Response(404)

    handler = pages if callable(pages) else from_table
    options.setdefault("resolver", resolve_public)
    options.setdefault("retry_delay", 0.0)
    return Fetcher(transport=httpx2.MockTransport(handler), **options)


def demo_web() -> dict[str, httpx2.Response]:
    return {
        FAQ_URL: httpx2.Response(200, html=FAQ_HTML),
        DEAD_URL: httpx2.Response(404),
    }


_WORD_NAMESPACES = (
    'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
    'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"'
)


def word_paragraph(text: str, style: str = "", numbered: bool = False) -> str:
    properties = f'<w:pStyle w:val="{style}"/>' if style else ""
    if numbered:
        properties += '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>'
    return f"<w:p><w:pPr>{properties}</w:pPr><w:r><w:t>{text}</w:t></w:r></w:p>"


def word_document(body: str, links: dict[str, str] | None = None, footnotes: str = "") -> bytes:
    """A minimal .docx with the given body XML."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "word/document.xml",
            f"<w:document {_WORD_NAMESPACES}><w:body>{body}</w:body></w:document>",
        )
        if links:
            items = "".join(
                f'<Relationship Id="{key}" Target="{url}" TargetMode="External"/>'
                for key, url in links.items()
            )
            archive.writestr(
                "word/_rels/document.xml.rels", f"<Relationships>{items}</Relationships>"
            )
        if footnotes:
            archive.writestr(
                "word/footnotes.xml", f"<w:footnotes {_WORD_NAMESPACES}>{footnotes}</w:footnotes>"
            )
    return buffer.getvalue()


def verdict(label: str, quote: str = "", passage: int = 1, reason: str = "Because.") -> str:
    """What a judge model replies."""
    return json.dumps({"reason": reason, "passage": passage, "quote": quote, "verdict": label})


class FakeProvider(Provider):
    """A model whose replies come from a function of the prompt."""

    def __init__(self, reply: Callable[[str, str], str]):
        super().__init__("ollama", "fake-model", "http://localhost:11434")
        self.reply = reply
        self.prompts: list[str] = []

    def complete_json(self, system: str, user: str, schema: dict) -> str:
        self.prompts.append(user)
        return self.reply(system, user)

    def list_models(self) -> list[str]:
        return [self.model]


def claim_in(prompt: str) -> str:
    return prompt.split("<claim>\n")[1].split("\n</claim>")[0]


@pytest.fixture
def demo_dir(tmp_path: Path) -> Path:
    shutil.copytree(DEMO, tmp_path / "demo")
    return tmp_path / "demo"


@pytest.fixture
def make_pdf(tmp_path: Path) -> Callable[..., Path]:
    """``make_pdf("page one text", "page two text")`` writes a real PDF."""
    spec = importlib.util.spec_from_file_location(
        "make_demo_pdf", ROOT / "scripts/make_demo_pdf.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def make(*pages: str, name: str = "sample.pdf") -> Path:
        path = tmp_path / name
        path.write_bytes(module.build([[(False, text)] for text in pages]))
        return path

    return make
