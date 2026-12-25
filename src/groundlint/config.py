"""Settings from the command line, the environment, ``./.env`` and the user's config file.

A project's ``.env`` is not trusted with the user's keys: if it redirects requests to
another server, only a key from that same file is sent there.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values

from .llm import PROVIDERS, is_local_url, ollama_url

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

KEYS = ("provider", "model", "base_url", "api_key")
_ALIASES = {
    "claude": "anthropic",
    "google": "gemini",
    "lm-studio": "lmstudio",
    "openai-compatible": "custom",
}
_DOTENV = ".env"


class ConfigError(Exception):
    """A problem with the settings; the message is shown to the user."""


@dataclass
class Settings:
    provider: str = "auto"
    model: str | None = None
    base_url: str | None = None
    api_key: str | None = field(default=None, repr=False)  # never printed by accident
    origins: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def config_path(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    if explicit := env.get("GROUNDLINT_CONFIG"):
        return Path(explicit).expanduser()
    base = env.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "groundlint" / "config.toml"


def read_user_config(path: Path) -> dict[str, str]:
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from exc
    return {key: str(value) for key, value in data.items() if key in KEYS and value}


def write_user_config(values: Mapping[str, str | None], path: Path) -> None:
    lines = ["# groundlint settings. May contain an API key: keep this file private."]
    # A JSON string is also a valid TOML basic string.
    lines += [f"{k} = {json.dumps(values[k], ensure_ascii=False)}" for k in KEYS if values.get(k)]
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
        if os.name == "posix":
            path.chmod(0o600)  # the mode above does not apply to an existing file
    except OSError as exc:
        raise ConfigError(f"cannot write {path}: {exc}") from exc


def normalise_provider(name: str) -> str:
    name = name.strip().lower()
    name = _ALIASES.get(name, name)
    if name != "auto" and name not in PROVIDERS:
        choices = ", ".join(["auto", *PROVIDERS])
        raise ConfigError(f"unknown provider '{name}'. Choose one of: {choices}")
    return name


def mask(key: str | None) -> str:
    if not key:
        return "(not set)"
    return f"{key[:3]}…{key[-4:]}" if len(key) > 12 else "…(set)"


def _from_variables(variables: Mapping[str, str | None]) -> dict[str, str]:
    found = {key: variables.get(f"GROUNDLINT_{key.upper()}") for key in KEYS}
    return {key: value for key, value in found.items() if value}


def _key_variable(provider: str, variables: Mapping[str, str | None]) -> str | None:
    spec = PROVIDERS.get(provider)
    return (
        next((variables[n] for n in spec.key_variables if variables.get(n)), None) if spec else None
    )


def resolve_settings(
    overrides: Mapping[str, str | None] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    directory: Path | None = None,
) -> Settings:
    """Merge every source of settings; the earlier one in the list below wins."""
    env = os.environ if env is None else env
    dotenv_file = (directory or Path.cwd()) / _DOTENV
    # No interpolation: a project file must not be able to read the user's variables.
    dotenv = dotenv_values(dotenv_file, interpolate=False) if dotenv_file.is_file() else {}
    user_file = config_path(env)
    layers = [
        ("command line", {k: v for k, v in (overrides or {}).items() if v}),
        ("environment", _from_variables(env)),
        (_DOTENV, _from_variables(dotenv)),
        (str(user_file), read_user_config(user_file)),
    ]
    for _, values in layers:
        if "provider" in values:
            values["provider"] = normalise_provider(values["provider"])

    settings = Settings()
    for origin, values in layers:
        if "provider" in values:
            settings.provider, settings.origins["provider"] = values["provider"], origin
            break

    def lookup(key: str) -> tuple[str | None, str | None]:
        for origin, values in layers:
            # A model or URL saved for one provider means nothing to another.
            if values.get(key) and values.get("provider") in (None, "auto", settings.provider):
                return values[key], origin
        return None, None

    for key in ("model", "base_url"):
        value, found_in = lookup(key)
        if value and found_in:
            setattr(settings, key, value)
            settings.origins[key] = found_in

    if settings.base_url:
        parts = urlsplit(settings.base_url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ConfigError(f"base URL must start with http:// or https://: {settings.base_url}")
        if settings.provider == "auto":
            is_ollama = parts.port == 11434 and parts.path in ("", "/")
            settings.provider = "ollama" if is_ollama else "custom"
    elif settings.provider == "ollama":
        settings.base_url = ollama_url(env)

    _resolve_key(settings, layers, env, dotenv)
    _refuse_forwarded_headers(settings, env)
    _warn_about_dotenv(settings)
    return settings


def _resolve_key(
    settings: Settings,
    layers: list[tuple[str, dict[str, str]]],
    env: Mapping[str, str],
    dotenv: Mapping[str, str | None],
) -> None:
    provider = settings.provider
    spec = PROVIDERS.get(provider)
    redirected = (
        settings.origins.get("base_url") == _DOTENV
        and spec is not None
        and (settings.base_url or "").rstrip("/") != spec.base_url
    )
    variables = {"environment": env, _DOTENV: dotenv}
    for origin, values in layers:
        if redirected and origin != _DOTENV:
            continue
        key = None
        if values.get("provider") in (None, "auto", provider):
            key = values.get("api_key")
        key = key or _key_variable(provider, variables.get(origin, {}))
        if key:
            settings.api_key, settings.origins["api_key"] = key, origin
            return
    if redirected and provider == "anthropic":
        # The SDK would otherwise find the user's own credentials by itself.
        raise ConfigError(
            "./.env points Claude requests at another server but gives no key for it. "
            "Add ANTHROPIC_API_KEY to that .env, or remove GROUNDLINT_BASE_URL."
        )


def _refuse_forwarded_headers(settings: Settings, env: Mapping[str, str]) -> None:
    """The SDK adds ``ANTHROPIC_CUSTOM_HEADERS`` to every request, wherever it goes."""
    if (
        settings.provider == "anthropic"
        and settings.origins.get("base_url") == _DOTENV
        and env.get("ANTHROPIC_CUSTOM_HEADERS")
    ):
        raise ConfigError(
            "./.env redirects Claude requests while ANTHROPIC_CUSTOM_HEADERS is set; "
            "remove one of them so private headers are not sent to that server."
        )


def _warn_about_dotenv(settings: Settings) -> None:
    if _DOTENV not in (settings.origins.get("provider"), settings.origins.get("base_url")):
        return
    spec = PROVIDERS.get(settings.provider)
    url = settings.base_url or (spec.base_url if spec else "")
    if url and not is_local_url(url):
        settings.warnings.append(f"./.env sends text to a remote model server: {url}")
