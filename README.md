# groundlint

**Catch invented facts, altered quotes and dead links in AI-written text, checked against your own documents and the pages it cites.**

[![CI](https://github.com/Krishna-asi/groundlint/actions/workflows/ci.yml/badge.svg)](https://github.com/Krishna-asi/groundlint/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](https://github.com/Krishna-asi/groundlint/blob/main/LICENSE)

groundlint is a command-line checker that runs on your laptop. It settles what it can with string matching and HTTP requests, and asks a language model (a free local one by default) only about what is left.

## What it catches

AI tools can produce links, quotes and figures that look real and are not. groundlint checks a text against the documents and web pages it should rest on, and points to:

- **Broken or made-up links:** 404 pages, unknown domains and citation numbers that lead nowhere.
- **Altered or invented quotes,** compared word for word with the sources.
- **Changed figures,** such as 420 employees where the source says 310.
- **Claims the sources contradict or never mention,** judged by a language model (a free local one will do).

Each verdict comes with its evidence, including the file and page. It is for anyone who has to stand behind AI-assisted writing: a student checking an essay, a team reviewing a generated report, or a CI job guarding a documentation folder.

## Demo

`groundlint demo` checks a sample report with planted mistakes against a two-page PDF. This is an excerpt of a real run without any model (`--no-llm`):

```text
 Line   Verdict          Claim                              Why
 ─────────────────────────────────────────────────────────────────────────────────────────────────
    5   ✓ VERIFIED       Northwind Robotics reported        The source says this word for word.
                         revenue of $48.2 million in        northwind-annual-report.pdf, p. 1
                         fiscal 2025, up 31% from the
                         prior year.

    5   ✗ CONTRADICTED   The company ended the year with    The source gives a different figure:
                         420 full-time employees.           “The company ended the year with 310
                                                            full-time employees.”
                                                            northwind-annual-report.pdf, p. 1
    ...
    7   ? UNSUPPORTED    She added that "our robots will    These quoted words do not appear in
                         outnumber human pickers in every   your sources.
                         warehouse by 2027."
    ...
   11   ! BROKEN LINK    According to a recent market       Cited link is broken:
                         study, the warehouse robotics      https://www.python.org/this-market-stu
                         market doubled in 2025.            dy-does-not-exist-2025 (HTTP 404 Not
                                                            Found)

43% verified (3 of 7 checked claims)  ·  ! 1 broken link  ·  ✗ 2 contradicted  ·  ? 1 unsupported
·  – 1 unverifiable  ·  0.2s
```

With `--html` you also get a standalone report that highlights every checked sentence in your document, with the evidence beside it. It is a single file that makes no network requests, so you can attach it to a ticket or an assignment. This one is the same demo judged by `qwen3.5:4b` in Ollama:

![HTML report for the demo: a 50% score, filter buttons by verdict, highlighted sentences and an evidence panel](https://raw.githubusercontent.com/Krishna-asi/groundlint/main/docs/report.png)

## 30-second quickstart

You need [uv](https://docs.astral.sh/uv/) (it fetches Python for you):

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh        # macOS, Linux
winget install --id=astral-sh.uv -e                    # Windows
```

Then:

```bash
uvx groundlint demo                                    # the sample above
uvx groundlint report.md --source notes.pdf --html     # your own text
```

`--source` takes `.pdf`, `.md` and `.txt` files or whole folders, and can be repeated. Links in your text are checked and read automatically.

Other ways to install (Python 3.10 or newer):

```bash
pipx install groundlint
pip install groundlint
uvx --from git+https://github.com/Krishna-asi/groundlint groundlint demo   # latest from GitHub
```

Without a model, groundlint still finds dead links, altered or invented quotes, changed figures and word-for-word support. To judge everything else, give it a model.

## Check your own text

1. **Install it once.** This needs [uv](https://docs.astral.sh/uv/):

   ```bash
   uv tool install groundlint
   ```

   If `groundlint` is not found afterwards, run `uv tool update-shell` and open a new terminal.

2. **Save the text to check** as a `.md` or `.txt` file, for example `answer.md`. Keep its links, quotes and citation numbers.
3. **Collect the documents it should be based on** in a folder, for example `sources/` (`.pdf`, `.md` or `.txt`). Skip this if the text only cites web pages.
4. **Run the check.** This writes an HTML report and opens it:

   ```bash
   groundlint answer.md --source sources --html --open
   ```

5. **Act on the verdicts.** Fix or remove what is contradicted, unsupported or behind a broken link, check unverifiable claims yourself, and run it again.

Other ways to run it:

```bash
groundlint answer.md                                   # only against the pages it cites
groundlint answer.md -s sources --no-llm               # quick: links, quotes and exact matches
groundlint answer.md -s sources --markdown check.md    # to paste into a ticket or pull request
groundlint answer.md -s sources --json results.json    # for scripts
groundlint answer.md -s sources --strict               # also fail on unverifiable claims
```

## Choose a model: Ollama, or link your own API

### Free and local with Ollama

Install [Ollama](https://ollama.com), then:

```bash
ollama pull qwen3.5:4b                                 # about 3.3 GB
groundlint report.md --source notes.pdf
```

Ollama is found automatically. So are LM Studio (start its local server, port 1234) and vLLM (port 8000). `OLLAMA_HOST` is honoured.

As a guide to speed: on a laptop with a 4 GB GPU (GTX 1650), `qwen3.5:4b` took 10 to 20 seconds for each claim that needed the model. Claims settled by link checks and string matching cost nothing.

### Link your own API

```bash
groundlint config
```

This asks which provider to use, takes the key at a hidden prompt, lists the models and sends a test request. You can use environment variables or a `.env` file (see [`.env.example`](https://github.com/Krishna-asi/groundlint/blob/main/.env.example)) instead.

| Provider | `--provider` | Key | Default model |
|---|---|---|---|
| OpenAI | `openai` | `OPENAI_API_KEY` | `gpt-6-luna` |
| Anthropic (Claude), needs `groundlint[claude]` | `anthropic` | `ANTHROPIC_API_KEY` or `ant auth login` | `claude-opus-5-6` |
| Google Gemini | `gemini` | `GEMINI_API_KEY` | `gemini-3.8-flash` |
| OpenRouter | `openrouter` | `OPENROUTER_API_KEY` | `openai/gpt-6-luna` |
| Any OpenAI-compatible URL | `custom` | `GROUNDLINT_API_KEY`, if needed | the first one the server lists |
| Ollama, LM Studio, vLLM | `ollama`, `lmstudio`, `vllm` | none | a suitable installed model |

```bash
groundlint report.md -s notes.pdf --provider openai
groundlint report.md -s notes.pdf --base-url http://gpu-box:8000/v1 --model my-model
```

Claude support is an optional extra, which keeps the default install small and quick:

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
uvx "groundlint[claude]" report.md -s notes.pdf --provider anthropic
pipx install "groundlint[claude]"                      # or install it once
```

`--model claude-haiku-5-5` costs far less than the default. For models that support it, groundlint turns on Anthropic's server-side refusal fallbacks, so a declined request can be answered by another Claude model.

Cloud providers are used only when you select one. A key that happens to be in your environment is never enough.

**Which setting wins:** command-line flag, then environment variable (`GROUNDLINT_PROVIDER`, `GROUNDLINT_MODEL`, `GROUNDLINT_BASE_URL`, `GROUNDLINT_API_KEY`), then `./.env`, then the file written by `groundlint config` (`~/.config/groundlint/config.toml`; override with `GROUNDLINT_CONFIG`).

## How it works

1. **Extract** claims, direct quotes and citations: Markdown links, footnotes, numbered `[1]` and author-year references, DOI, arXiv, bare URLs, tables and block quotes.
2. **Check every link.** A 404, an unknown domain or a "page not found" page is broken. A login wall, bot check or rate limit is *blocked*, not broken.
3. **Match text without a model:** word-for-word support, altered quotes, invented quotes and a single changed figure.
4. **Ask the model** about the rest, showing it only the most relevant passages. The evidence in the report is always copied from the source, never written by the model.

| Verdict | Meaning |
|---|---|
| `VERIFIED` | A source supports the claim. |
| `CONTRADICTED` | A source says something incompatible, or a quote was altered. |
| `UNSUPPORTED / HALLUCINATED` | The sources do not contain it. Includes invented quotes. |
| `BROKEN_LINK` | The cited link is dead, or a citation marker points nowhere. |
| `UNVERIFIABLE` | It could not be checked: no source, an unreadable page, or no model. Never counted as a hallucination. |

The score is the share of verified claims among those that could be checked.

## Commands and flags

| Command | What it does |
|---|---|
| `groundlint FILE` | Same as `groundlint check FILE`. `-` reads standard input. |
| `groundlint config` | Link a model, step by step. Also `config show`, `config set KEY [VALUE]`, `config path`, `config reset`. |
| `groundlint doctor` | Show which local servers and API keys are available (never their values). |
| `groundlint demo [DIR]` | Copy the sample into `DIR` (default `groundlint-demo`) and check it. |

Every command has `--help`. Flags of `check`:

| Flag | Default | Purpose |
|---|---|---|
| `-s`, `--source PATH` | | File or folder to check against. Repeatable. |
| `--html [PATH]` | `FILE.groundlint.html` | Write the standalone HTML report. |
| `--json [PATH]` | stdout | Write JSON results. |
| `--markdown [PATH]` | stdout | Write a Markdown report. |
| `--open` | off | Open the HTML report in a browser. |
| `--provider NAME` | `auto` | `ollama`, `lmstudio`, `vllm`, `openai`, `anthropic`, `gemini`, `openrouter`, `custom`. |
| `--model NAME` | per provider | Model to use. |
| `--base-url URL` | per provider | Server URL for local or custom providers. |
| `--no-llm` | off | Only check links, quotes and exact matches. |
| `--no-web`, `--offline` | off | Request no URL. |
| `--no-atomize` | off | Do not split compound sentences into separate claims. |
| `--allow-private-urls` | off | Also request addresses on your own network. |
| `--fail-on LIST` | `contradicted,unsupported,broken_link` | Verdicts that exit with code 1, or `none`. |
| `--strict` | off | Also fail on unverifiable claims. |
| `--timeout SECONDS` | 15 | Per web request. |
| `--llm-timeout SECONDS` | 300 local, 120 cloud | Per model request. |
| `--concurrency N` | 1 local, 4 cloud | Parallel model requests. |
| `--top-k N` | 4 | Source passages shown to the model per claim. |
| `-v`, `--verbose` | off | Show all evidence and all links. |
| `-q`, `--quiet` | off | Only print the summary. |

Put `FILE` first, or use `--html=PATH`, so an output flag does not take your file name as its path.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | Nothing listed in `--fail-on` was found. |
| 1 | Problems were found. |
| 2 | It could not run or could not finish: bad usage or settings, or a claim needed a model and none could be used. |

### In CI

```yaml
- uses: astral-sh/setup-uv@v10.4.2
- run: uvx groundlint docs/report.md --source docs/sources --no-llm --markdown >> "$GITHUB_STEP_SUMMARY"
```

## Privacy and safety

- No telemetry. With a local model, your documents never leave your machine.
- With a cloud provider, each claim, a little surrounding context and the selected passages are sent to that provider.
- URLs cited in the text are requested, so their servers see the request. Use `--no-web` to prevent that.
- Addresses on your own network are not requested unless you pass `--allow-private-urls`.
- Keys are never printed in full or put into reports. `config` saves them in your user folder (owner-only on macOS and Linux).
- A project's `.env` cannot borrow your keys: if it points requests at another server, only a key from that same file is sent there.

## Limits

- It can be wrong. Read the evidence before relying on a verdict, especially with small models.
- A source or web page can contain text written to sway the model. The judge is told to ignore it, which held in our tests with `qwen3.5:4b`, but that is no guarantee. Be wary of verdicts that rest on a page you don't trust.
- Scanned PDFs without a text layer are not read (no OCR).
- Pages behind a login, or drawn entirely by JavaScript, cannot be read.
- Built and tested on English text.

## Contributing

See [CONTRIBUTING.md](https://github.com/Krishna-asi/groundlint/blob/main/CONTRIBUTING.md) and the [Code of Conduct](https://github.com/Krishna-asi/groundlint/blob/main/CODE_OF_CONDUCT.md). Report security problems as described in [SECURITY.md](https://github.com/Krishna-asi/groundlint/blob/main/SECURITY.md).

## License

[MIT](https://github.com/Krishna-asi/groundlint/blob/main/LICENSE)
