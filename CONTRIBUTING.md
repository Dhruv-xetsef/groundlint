# Contributing to groundlint

Thanks for helping. Bug reports, small fixes, new test cases and documentation are all welcome.

## Set up

You need Python 3.10 or newer and git.

```bash
git clone https://github.com/Krishna-asi/groundlint
cd groundlint
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\Activate.ps1
pip install -e ".[dev]"
groundlint demo
```

## Check your change

```bash
pytest                             # offline, a few seconds
pytest -m "claude_sdk or not claude_sdk"   # also the tests that import the Anthropic SDK
ruff check .
ruff format .
mypy
```

CI runs all of these on Linux and Windows, and a separate workflow tries them on macOS.

The tests never touch the network: web pages are served by a mock transport and model replies are faked (see `tests/conftest.py`). Please keep it that way.

## Where things live

| Path | Contents |
|---|---|
| `src/groundlint/extract.py` | Turns a document into claims, quotes and citations |
| `src/groundlint/web.py`, `sources.py` | Fetch links and read local files |
| `src/groundlint/matching.py`, `retrieval.py` | Checks that need no model, and passage search |
| `src/groundlint/judge.py`, `llm/` | Prompts, reply parsing and model providers |
| `src/groundlint/pipeline.py` | Decides each verdict |
| `src/groundlint/report/` | Terminal, HTML, JSON and Markdown output |
| `scripts/make_demo_pdf.py` | Rebuilds the demo PDF |

## Ground rules

- **Cheap checks first.** Do not call a model for something string matching or an HTTP status can settle.
- **Never call a claim hallucinated because it could not be checked.** That is what `UNVERIFIABLE` is for.
- **Keep the dependency list short.** `uvx groundlint` should start in seconds.
- **All input is hostile.** Documents, web pages and model replies must not inject into the terminal, the HTML report or the prompt, and must not reach private network addresses.
- **No telemetry.** Never log or transmit documents or API keys.

## Pull requests

1. Open an issue first for anything larger than a small fix.
2. Add a test that fails without your change.
3. Update `README.md` if you add or change a flag, setting or install step, and add a line to `CHANGELOG.md`.
4. Keep the pull request to one topic.

A wrong verdict is the most useful bug you can report. Include the smallest sentence and source passage that reproduce it.
