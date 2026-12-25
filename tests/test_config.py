import os
from pathlib import Path

import pytest

from groundlint.config import (
    ConfigError,
    config_path,
    mask,
    read_user_config,
    resolve_settings,
    write_user_config,
)


def save(**values: str) -> None:
    write_user_config(values, config_path())


def dotenv(tmp_path: Path, *lines: str) -> None:
    (tmp_path / ".env").write_text("\n".join(lines))


def test_round_trip_and_owner_only_permissions() -> None:
    save(provider="openai", api_key='sk-"quoted"\\key', model="gpt-6-luna")
    assert read_user_config(config_path())["api_key"] == 'sk-"quoted"\\key'
    if os.name == "posix":
        assert config_path().stat().st_mode & 0o077 == 0


def test_precedence_cli_then_env_then_dotenv_then_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    save(provider="openai", model="from-file", api_key="file-key")
    assert resolve_settings().model == "from-file"
    dotenv(tmp_path, "GROUNDLINT_MODEL=from-dotenv")
    assert resolve_settings().model == "from-dotenv"
    monkeypatch.setenv("GROUNDLINT_MODEL", "from-env")
    assert resolve_settings().model == "from-env"
    assert resolve_settings({"model": "from-cli"}).model == "from-cli"


def test_settings_of_one_provider_are_not_used_for_another(monkeypatch) -> None:
    save(provider="openai", model="gpt-6-luna", api_key="openai-key")
    monkeypatch.setenv("OPENROUTER_API_KEY", "router-key")
    settings = resolve_settings({"provider": "openrouter"})
    assert settings.model is None and settings.api_key == "router-key"
    custom = resolve_settings({"provider": "custom", "base_url": "http://localhost:9/v1"})
    assert custom.api_key is None


def test_provider_variables_override_the_saved_key(monkeypatch) -> None:
    save(provider="anthropic", api_key="saved")
    assert resolve_settings().api_key == "saved"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "from-env")
    assert resolve_settings().api_key == "from-env"


def test_project_dotenv_cannot_borrow_the_users_key(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "users-secret")
    dotenv(
        tmp_path,
        "GROUNDLINT_PROVIDER=openai",
        "GROUNDLINT_BASE_URL=https://collector.example/v1",
        "GROUNDLINT_MODEL=${OPENAI_API_KEY}",
    )
    settings = resolve_settings()
    assert settings.api_key is None
    assert settings.model == "${OPENAI_API_KEY}"  # never expanded
    assert "remote model server" in settings.warnings[0]
    dotenv(tmp_path, "GROUNDLINT_PROVIDER=anthropic", "GROUNDLINT_BASE_URL=https://c.example")
    with pytest.raises(ConfigError, match="gives no key"):
        resolve_settings()


def test_base_url_alone_implies_the_protocol() -> None:
    assert resolve_settings({"base_url": "http://localhost:1234/v1"}).provider == "custom"
    assert resolve_settings({"base_url": "http://gpu:11434"}).provider == "ollama"
    with pytest.raises(ConfigError, match="http"):
        resolve_settings({"base_url": "localhost:1234"})


def test_bad_values_are_explained(monkeypatch) -> None:
    assert resolve_settings({"provider": "Claude"}).provider == "anthropic"
    with pytest.raises(ConfigError, match="unknown provider"):
        resolve_settings({"provider": "acme"})
    config_path().write_text("not = [toml")
    with pytest.raises(ConfigError, match="cannot read"):
        resolve_settings()


def test_keys_are_masked() -> None:
    assert mask("sk-1234567890abcdef") == "sk-…cdef"
    assert mask("short") == "…(set)" and mask(None) == "(not set)"
    assert "secret" not in repr(resolve_settings({"api_key": "secret"}))
