"""The one interface every model backend implements."""

from __future__ import annotations

import ipaddress
import time
from abc import ABC, abstractmethod
from typing import Any
from urllib.parse import urlsplit

import httpx2

Schema = dict[str, Any]


class LLMError(Exception):
    """A model request failed; the message is shown to the user.

    ``fatal`` means later requests would fail the same way (bad key, missing
    model, server not running). ``refusal`` means the model declined this input.
    """

    def __init__(self, message: str, *, fatal: bool = False, refusal: bool = False):
        super().__init__(message)
        self.fatal = fatal
        self.refusal = refusal


class Provider(ABC):
    def __init__(self, name: str, model: str, base_url: str):
        self.name = name
        self.model = model
        self.base_url = base_url.rstrip("/")

    @property
    def local(self) -> bool:
        return is_local_url(self.base_url)

    @abstractmethod
    def complete_json(self, system: str, user: str, schema: Schema) -> str:
        """Send one prompt and return the reply, which should be JSON matching ``schema``."""

    @abstractmethod
    def list_models(self) -> list[str]: ...

    def close(self) -> None:
        return None


def is_local_url(url: str) -> bool:
    """Does the URL stay on this machine or network?"""
    host = (urlsplit(url).hostname or "").lower()
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return bool(host) and ("." not in host or host.endswith((".local", ".internal", ".lan")))
    return address.is_loopback or address.is_private or address.is_link_local


def make_client(
    base_url: str,
    timeout: float | httpx2.Timeout,
    headers: dict[str, str] | None = None,
    transport: httpx2.BaseTransport | None = None,
) -> httpx2.Client:
    if not isinstance(timeout, httpx2.Timeout):
        timeout = httpx2.Timeout(timeout, connect=min(timeout, 10.0))
    return httpx2.Client(
        base_url=base_url.rstrip("/") + "/",
        headers=headers,
        timeout=timeout,
        transport=transport,
        trust_env=not is_local_url(base_url),  # never send localhost traffic to a proxy
    )


def send(
    client: httpx2.Client,
    method: str,
    path: str,
    *,
    body: dict[str, Any] | None = None,
    server: str,
    retries: int = 2,
    retry_delay: float = 2.0,
) -> httpx2.Response:
    """One HTTP request with retries for rate limits and brief server errors."""
    for attempt in range(retries + 1):
        try:
            response = client.request(method, path, json=body)
        except httpx2.TimeoutException as exc:
            raise LLMError("the model did not answer in time (see --llm-timeout)") from exc
        except httpx2.ConnectError as exc:
            raise LLMError(f"cannot connect to {server}", fatal=True) from exc
        except (httpx2.HTTPError, httpx2.InvalidURL) as exc:
            raise LLMError(f"request to {server} failed ({type(exc).__name__})") from exc
        if response.status_code not in (429, 502, 503, 529) or attempt == retries:
            break
        try:
            wait = float(response.headers.get("retry-after", ""))
        except ValueError:
            wait = retry_delay * (attempt + 1)
        time.sleep(min(wait, 30.0))
    return response


def error_message(response: httpx2.Response) -> str:
    """The server's own explanation, shortened."""
    try:
        data = response.json()
        error = data.get("error", data) if isinstance(data, dict) else data
        if isinstance(error, list) and error:  # Gemini wraps errors in a list
            error = error[0].get("error", error[0])
        text = error.get("message", error) if isinstance(error, dict) else error
    except (ValueError, AttributeError):
        text = response.text
    return " ".join(str(text).split())[:300] or response.reason_phrase
