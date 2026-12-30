from __future__ import annotations

import hashlib
import io
import urllib.error
from email.message import Message
from pathlib import Path

import pytest

from faber.drivers import kotlin_helper

JAR = b"jar"
DIGEST = hashlib.sha256(JAR).hexdigest()


def http_error(code: int, **headers: str) -> urllib.error.HTTPError:
    message = Message()
    for name, value in headers.items():
        message[name.replace("_", "-")] = value
    return urllib.error.HTTPError("url", code, "error", message, None)


@pytest.fixture
def maven(monkeypatch: pytest.MonkeyPatch) -> tuple[list, list[float]]:
    responses: list = []
    delays: list[float] = []

    def urlopen(url: str, timeout: int) -> io.BytesIO:
        response = responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return io.BytesIO(response)

    monkeypatch.delenv("FABER_KTAST_LIBS", raising=False)
    monkeypatch.setattr(kotlin_helper.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(kotlin_helper.time, "sleep", delays.append)
    return responses, delays


def test_download_retries_transient_errors(maven, tmp_path: Path) -> None:
    responses, delays = maven
    responses += [
        http_error(429, Retry_After="7"),
        http_error(503, Retry_After="3600"),
        TimeoutError(),
        JAR,
    ]

    kotlin_helper._fetch_lib("a/b.jar", DIGEST, tmp_path / "b.jar")

    assert (tmp_path / "b.jar").read_bytes() == JAR
    assert delays == [7, 60, 8]


@pytest.mark.parametrize(("code", "attempts"), [(404, 1), (429, 4)])
def test_download_gives_up(
    maven, tmp_path: Path, code: int, attempts: int
) -> None:
    responses, delays = maven
    responses += [http_error(code) for _ in range(attempts)]

    with pytest.raises(kotlin_helper.KotlinToolchainError, match=str(code)):
        kotlin_helper._fetch_lib("a/b.jar", DIGEST, tmp_path / "b.jar")

    assert not responses
    assert len(delays) == attempts - 1
