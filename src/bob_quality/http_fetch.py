"""Download HTTP com retry, comum ao gitleaks e ao bob update."""

from __future__ import annotations

import http.client
import time
import urllib.error
import urllib.request
from collections.abc import Mapping

TIMEOUT_S = 30
AUTHORIZATION = "Authorization"
ATTEMPTS = 3
PAUSE_S = 1.0
RETRYABLE = (
    urllib.error.URLError,
    TimeoutError,
    ConnectionError,
    http.client.HTTPException,
)
_FIRST_SERVER_ERROR = 500


def failure_status(exc: BaseException) -> str:
    """Rótulo curto da falha: `HTTP <código>`, a causa do URLError ou o tipo."""
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTP {exc.code}"
    if isinstance(exc, urllib.error.URLError):
        return type(exc.reason).__name__
    return type(exc).__name__


def _client_error(exc: BaseException) -> bool:
    return isinstance(exc, urllib.error.HTTPError) and exc.code < _FIRST_SERVER_ERROR


def _read(url: str, headers: Mapping[str, str]) -> bytes:
    request = urllib.request.Request(url)
    for name, value in headers.items():
        if name.lower() == AUTHORIZATION.lower():
            request.add_unredirected_header(name, value)
        else:
            request.add_header(name, value)
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
        return response.read()


def fetch(url: str, headers: Mapping[str, str] | None = None) -> bytes | BaseException:
    """Corpo da resposta, ou a última falha; erro 4xx não tenta de novo."""
    for attempt in range(ATTEMPTS):
        try:
            return _read(url, headers or {})
        except RETRYABLE as exc:
            failure = exc
        if _client_error(failure) or attempt + 1 == ATTEMPTS:
            return failure
        time.sleep(PAUSE_S)
