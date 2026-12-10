"""fetch e failure_status: retry, timeout e rótulo de falha dos downloads do bob."""

from __future__ import annotations

import http.client
import urllib.error
import urllib.request

import pytest

from bob_quality import http_fetch
from bob_quality.http_fetch import failure_status, fetch

_URL = "https://example.test/asset"


class _Body:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    def __enter__(self) -> _Body:
        return self

    def __exit__(self, *_exc: object) -> bool:
        return False

    def read(self) -> bytes:
        return self._payload


class _Net:
    def __init__(self, items: list[bytes | BaseException]) -> None:
        self.items = items
        self.calls: list[tuple[str, dict[str, str], float]] = []

    def urlopen(self, request: urllib.request.Request, timeout: float) -> _Body:
        self.calls.append((request.full_url, dict(request.header_items()), timeout))
        item = self.items.pop(0)
        if isinstance(item, BaseException):
            raise item
        return _Body(item)


def _http(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(_URL, code, "x", {}, None)


@pytest.fixture
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    recorded: list[float] = []
    monkeypatch.setattr(http_fetch.time, "sleep", recorded.append)
    return recorded


def _net(monkeypatch: pytest.MonkeyPatch, items: list[bytes | BaseException]) -> _Net:
    double = _Net(items)
    monkeypatch.setattr(http_fetch.urllib.request, "urlopen", double.urlopen)
    return double


def test_fetch_returns_the_body_with_headers_and_a_30_s_timeout(
    monkeypatch: pytest.MonkeyPatch, sleeps: list[float]
) -> None:
    net = _net(monkeypatch, [b"ok"])
    assert fetch(_URL, {"Accept": "application/json"}) == b"ok"
    assert net.calls == [(_URL, {"Accept": "application/json"}, 30)]
    assert sleeps == []


def test_fetch_without_headers_sends_none(
    monkeypatch: pytest.MonkeyPatch, sleeps: list[float]
) -> None:
    net = _net(monkeypatch, [b"ok"])
    assert fetch(_URL) == b"ok"
    assert net.calls == [(_URL, {}, 30)]


@pytest.mark.parametrize(
    "failure",
    [
        _http(500),
        urllib.error.URLError(ConnectionRefusedError()),
        TimeoutError("slow"),
        ConnectionResetError(),
        http.client.RemoteDisconnected(),
    ],
    ids=("500", "url", "timeout", "reset", "http-exception"),
)
def test_fetch_retries_a_transient_failure_after_a_pause(
    monkeypatch: pytest.MonkeyPatch, sleeps: list[float], failure: BaseException
) -> None:
    net = _net(monkeypatch, [failure, b"ok"])
    assert fetch(_URL) == b"ok"
    assert len(net.calls) == 2
    assert sleeps == [1.0]


def test_fetch_gives_up_after_three_attempts_with_the_last_failure(
    monkeypatch: pytest.MonkeyPatch, sleeps: list[float]
) -> None:
    last = _http(503)
    net = _net(monkeypatch, [_http(502), _http(500), last])
    assert fetch(_URL) is last
    assert len(net.calls) == 3
    assert sleeps == [1.0, 1.0]


@pytest.mark.parametrize("code", [404, 429, 499])
def test_fetch_does_not_retry_a_client_error(
    monkeypatch: pytest.MonkeyPatch, sleeps: list[float], code: int
) -> None:
    failure = _http(code)
    net = _net(monkeypatch, [failure])
    assert fetch(_URL) is failure
    assert len(net.calls) == 1
    assert sleeps == []


def test_fetch_lets_a_non_network_error_escape(
    monkeypatch: pytest.MonkeyPatch, sleeps: list[float]
) -> None:
    _net(monkeypatch, [ValueError("bad")])
    with pytest.raises(ValueError):
        fetch(_URL)


@pytest.mark.parametrize(
    ("exc", "label"),
    [
        (_http(404), "HTTP 404"),
        (urllib.error.URLError(ConnectionRefusedError()), "ConnectionRefusedError"),
        (urllib.error.URLError("no host"), "str"),
        (TimeoutError("slow"), "TimeoutError"),
    ],
)
def test_failure_status_labels_the_failure(exc: BaseException, label: str) -> None:
    assert failure_status(exc) == label

