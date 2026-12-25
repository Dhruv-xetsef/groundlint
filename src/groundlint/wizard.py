"""The interactive ``groundlint config`` questions."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

import click

from .config import mask, read_user_config, write_user_config
from .judge import SUPPORTED, judge_claim
from .llm import (
    PROVIDERS,
    SUGGESTED_OLLAMA_MODEL,
    LLMError,
    create_provider,
    ollama_url,
)
from .retrieval import Chunk

_SERVERS = ("ollama", "lmstudio", "vllm", "custom")  # ask for a URL
_SHOWN_MODELS = 15


def run(path: Path, env: Mapping[str, str]) -> None:
    current = read_user_config(path)
    names = list(PROVIDERS)
    click.echo("Which model should judge claims?")
    for number, name in enumerate(names, 1):
        click.echo(f"  {number}. {PROVIDERS[name].label}")
    previous = current.get("provider", "ollama")
    default = names.index(previous) + 1 if previous in names else 1
    name = names[click.prompt("Choose", type=click.IntRange(1, len(names)), default=default) - 1]
    spec = PROVIDERS[name]
    kept = current if current.get("provider") == name else {}
    values: dict[str, str] = {"provider": name}

    url = spec.base_url
    if name in _SERVERS:
        fallback = ollama_url(env) if name == "ollama" else spec.base_url
        url = click.prompt("Server URL", default=kept.get("base_url") or fallback or None).strip()
        if url != spec.base_url:
            values["base_url"] = url

    key = None
    if name != "ollama":
        key = _ask_key(name, env, kept.get("api_key"))
        if key:
            values["api_key"] = key
    key = key or next((env[v] for v in spec.key_variables if env.get(v)), None)

    model = _ask_model(name, url, key, kept.get("model") or spec.default_model)
    if model:
        values["model"] = model
    write_user_config(values, path)
    click.secho(f"Saved to {path}", fg="green")

    cloud = name not in _SERVERS
    note = " (a few tokens are billed)" if cloud else ""
    if click.confirm(f"Send a test request now?{note}", default=True):
        _test(name, model, url, key)


def _ask_key(name: str, env: Mapping[str, str], saved: str | None) -> str | None:
    spec = PROVIDERS[name]
    variable = next((v for v in spec.key_variables if env.get(v)), None)
    if name == "anthropic":
        click.echo("No key is needed if you signed in with `ant auth login`.")
    if saved:
        click.echo(f"Saved key: {mask(saved)}")
        hint = "press Enter to keep it"
    elif variable:
        hint = f"press Enter to use ${variable}"
    else:
        hint = "press Enter to skip"
    entered = click.prompt(f"API key ({hint})", default="", hide_input=True, show_default=False)
    return entered.strip() or saved


def _ask_model(name: str, url: str, key: str | None, default: str | None) -> str | None:
    models: list[str] = []
    try:
        # Any placeholder model will do for listing.
        provider = create_provider(name, model=default or "-", base_url=url or None, api_key=key)
        try:
            models = provider.list_models()
        finally:
            provider.close()
    except LLMError as exc:
        click.secho(f"Could not list models: {exc}", fg="yellow")
    models = [m for m in models if "embed" not in m.lower()]
    if models:
        if default in models:
            models.insert(0, models.pop(models.index(default)))
        click.echo("Models:")
        for number, model in enumerate(models[:_SHOWN_MODELS], 1):
            click.echo(f"  {number}. {model}")
        if len(models) > _SHOWN_MODELS:
            click.echo(f"  … and {len(models) - _SHOWN_MODELS} more (type the name)")
        default = default or models[0]
    elif name == "ollama":
        click.echo(f"No model installed yet. Run: ollama pull {SUGGESTED_OLLAMA_MODEL}")
        default = default or SUGGESTED_OLLAMA_MODEL
    answer = click.prompt(
        "Model (number or name)", default=default or "", show_default=bool(default)
    )
    answer = answer.strip()
    if answer.isdigit() and 0 < int(answer) <= min(len(models), _SHOWN_MODELS):
        return models[int(answer) - 1]
    return answer or None


def _test(name: str, model: str | None, url: str, key: str | None) -> None:
    passage = [Chunk("test", "The Eiffel Tower is in Paris.")]
    try:
        provider = create_provider(name, model=model, base_url=url or None, api_key=key)
        try:
            judgement = judge_claim(provider, "The Eiffel Tower is in Paris.", "", passage)
        finally:
            provider.close()
    except LLMError as exc:
        click.secho(f"Test failed: {exc}", fg="red")
        return
    if judgement.label == SUPPORTED:
        click.secho("The model answered correctly. You are ready.", fg="green")
    else:
        click.secho(
            "The model replied but misjudged a simple claim. A larger model is recommended.",
            fg="yellow",
        )
