"""Tests of the update check, with a local fake in place of the network."""

import json
import socket
import urllib.error
import urllib.request
from collections.abc import Callable

import pytest

from fortniterecap import updates
from fortniterecap.updates import Update

PAGE = "https://github.com/Phonksly/FortniteRecap/releases/tag/v0.2.0"


def release(tag: object = "v0.2.0", url: object = PAGE, **more: object) -> bytes:
    """The parts of GitHub's answer about a release that matter here, with some of the fields it also has."""
    return json.dumps({"tag_name": tag, "html_url": url, "name": "FortniteRecap", "draft": False,
                       "prerelease": False, "assets": [], **more}).encode()


class FakeResponse:
    """The part of an http.client response that the check uses."""

    def __init__(self, body: bytes, status: int = 200) -> None:
        self.status = status
        self._body = body

    def read(self, amount: int = -1) -> bytes:
        return self._body if amount < 0 else self._body[:amount]

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class FakeNet:
    """Replaces updates.urlopen: records each request and answers with the given function."""

    def __init__(self, answer: Callable[[urllib.request.Request], FakeResponse]) -> None:
        self.answer = answer
        self.requests: list[urllib.request.Request] = []
        self.timeouts: list[float] = []

    def __call__(self, request: urllib.request.Request, timeout: float) -> FakeResponse:
        self.requests.append(request)
        self.timeouts.append(timeout)
        return self.answer(request)


def install(monkeypatch: pytest.MonkeyPatch, answer: Callable[[urllib.request.Request], FakeResponse]) -> FakeNet:
    net = FakeNet(answer)
    monkeypatch.setattr(updates, "urlopen", net)
    return net


def raise_(error: BaseException) -> Callable[[urllib.request.Request], FakeResponse]:
    def answer(request: urllib.request.Request) -> FakeResponse:
        raise error
    return answer


# Versions -----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("tag, current, newer", [
    ("v0.2.0", "0.1.0", True),
    ("v0.1.1", "0.1.0", True),
    ("v1.0.0", "0.99.99", True),
    ("v0.10.0", "0.9.0", True),  # numbers, not text: "10" > "9"
    ("v0.1.0", "0.1.0", False),
    ("v0.0.9", "0.1.0", False),
    ("v0.1.0", "0.10.0", False),
    ("v0.2.0", "v0.1.0", True),
])
def test_version_comparison(tag: str, current: str, newer: bool) -> None:
    assert updates.is_newer(tag, current) is newer


@pytest.mark.parametrize("tag", [
    None, 5, 0.2, ["v0.2.0"], "", "latest", "0.2.0", "V0.2.0", "v0.2", "v0.2.0.1", "v.0.2.0", " v0.2.0", "v0.2.0 ",
    "v0.2.0\n", "v0.2.x", "v-1.2.0", "v1234567.0.0", "v\uff10.2.0", "v\u0662.2.0",
    # pre-release and build tags are not offered
    "v0.2.0-beta", "v0.2.0-rc.1", "v0.2.0-alpha", "v0.2.0+build.5", "v0.2.0b1",
])
def test_garbage_and_pre_release_tags_are_never_newer(tag: object) -> None:
    assert updates.release_version(tag) is None
    assert updates.is_newer(tag, "0.1.0") is False


def test_the_own_version_is_readable() -> None:
    import fortniterecap

    assert updates.release_version("v" + fortniterecap.__version__) is not None


# The release page ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("url", [
    PAGE,
    "https://github.com/Phonksly/FortniteRecap/releases/tag/v10.20.30",
    "https://github.com/Phonksly/FortniteRecap/releases",
])
def test_release_pages_of_this_repository_are_valid(url: str) -> None:
    assert updates.valid_page(url)


@pytest.mark.parametrize("url", [
    None, 5, "", "https://evil.test/Phonksly/FortniteRecap/releases/tag/v0.2.0",
    "https://github.com.evil.test/Phonksly/FortniteRecap/releases/tag/v0.2.0",
    "https://github.com/Phonksly/FortniteRecap.evil.test/releases/tag/v0.2.0",
    "https://github.com/Phonksly/FortniteRecapX/releases/tag/v0.2.0",
    "https://github.com/someone/FortniteRecap/releases/tag/v0.2.0",
    "https://github.com/Phonksly/FortniteRecap",
    "http://github.com/Phonksly/FortniteRecap/releases/tag/v0.2.0",
    "https://github.com/Phonksly/FortniteRecap/@evil.test/releases",
    "https://github.com/Phonksly/FortniteRecap/../../evil/releases",
    "https://github.com/Phonksly/FortniteRecap/releases/tag/v0.2.0?x=1",
    "https://github.com/Phonksly/FortniteRecap/releases/tag/v0.2.0#x",
    "https://github.com/Phonksly/FortniteRecap/releases/tag/v0.2.0 calc.exe",
    "https://github.com/Phonksly/FortniteRecap/releases/tag/v0.2.0\n",
    "https://github.com/Phonksly/FortniteRecap/" + "a" * 201,
    " https://github.com/Phonksly/FortniteRecap/releases/tag/v0.2.0",
    "file:///C:/Windows/System32/calc.exe",
])
def test_other_addresses_are_not_valid(url: object) -> None:
    assert not updates.valid_page(url)


# The check against a fake network -----------------------------------------------------------------------------------

def test_a_newer_release_is_found(monkeypatch: pytest.MonkeyPatch) -> None:
    net = install(monkeypatch, lambda r: FakeResponse(release()))
    assert updates.check("0.1.0") == Update("v0.2.0", PAGE)
    assert [r.full_url for r in net.requests] == [
        "https://api.github.com/repos/Phonksly/FortniteRecap/releases/latest"]
    request = net.requests[0]
    assert request.get_method() == "GET"
    assert request.data is None
    assert sorted(request.header_items()) == [("Accept", "application/vnd.github+json"),
                                              ("User-agent", "FortniteRecap")]
    assert net.timeouts == [updates.TIMEOUT_S] and updates.TIMEOUT_S <= 10


@pytest.mark.parametrize("tag", ["v0.1.0", "v0.0.1", "v0.2.0-beta", "latest"])
def test_an_older_equal_or_unreadable_release_is_no_update(monkeypatch: pytest.MonkeyPatch, tag: str) -> None:
    install(monkeypatch, lambda r: FakeResponse(release(tag=tag)))
    assert updates.check("0.1.0") is None


def test_the_default_is_this_apps_own_version(monkeypatch: pytest.MonkeyPatch) -> None:
    import fortniterecap

    install(monkeypatch, lambda r: FakeResponse(release(tag="v" + fortniterecap.__version__)))
    assert updates.check() is None


@pytest.mark.parametrize("body", [
    b"", b"not json", b"<html>rate limited</html>", b"[]", b"null", b'"v0.2.0"', b"{", b"\xff\xfe\x00",
    b"[" * 100_000 + b"]" * 100_000,
    json.dumps({"html_url": PAGE}).encode(),
    json.dumps({"tag_name": "v0.2.0"}).encode(),
    json.dumps({"tag_name": 2, "html_url": PAGE}).encode(),
    json.dumps({"tag_name": "v0.2.0", "html_url": None}).encode(),
    json.dumps([{"tag_name": "v0.2.0", "html_url": PAGE}]).encode(),
], ids=["empty", "text", "html", "list", "null", "string", "cut", "binary", "deep", "no-tag", "no-url", "tag-number",
        "url-null", "in-a-list"])
def test_bad_json_is_no_update(monkeypatch: pytest.MonkeyPatch, body: bytes) -> None:
    install(monkeypatch, lambda r: FakeResponse(body))
    assert updates.check("0.1.0") is None


@pytest.mark.parametrize("url", [
    "https://evil.test/Phonksly/FortniteRecap/releases/tag/v0.2.0",
    "https://github.com/someone/FortniteRecap/releases/tag/v0.2.0",
    "http://github.com/Phonksly/FortniteRecap/releases/tag/v0.2.0",
])
def test_a_page_on_another_host_or_repository_is_no_update(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    install(monkeypatch, lambda r: FakeResponse(release(url=url)))
    assert updates.check("0.1.0") is None


@pytest.mark.parametrize("answer", [
    lambda r: FakeResponse(release(), status=204),
    lambda r: FakeResponse(release(), status=203),
    raise_(urllib.error.HTTPError("u", 404, "Not Found", {}, None)),  # type: ignore[arg-type] - no release yet
    raise_(urllib.error.HTTPError("u", 403, "Forbidden", {}, None)),  # type: ignore[arg-type] - rate limit
    raise_(urllib.error.HTTPError("u", 500, "Server Error", {}, None)),  # type: ignore[arg-type]
    raise_(urllib.error.HTTPError("u", 302, "Found", {}, None)),  # type: ignore[arg-type] - a refused redirect
    raise_(TimeoutError("timed out")),
    raise_(socket.timeout("timed out")),
    raise_(urllib.error.URLError("no route")),
    raise_(ConnectionResetError()),
    raise_(ValueError("bad url")),
], ids=["204", "203", "404", "403", "500", "redirect", "timeout", "socket-timeout", "url-error", "reset", "value"])
def test_http_errors_and_timeouts_are_no_update(monkeypatch: pytest.MonkeyPatch,
                                                answer: Callable[[urllib.request.Request], FakeResponse]) -> None:
    net = install(monkeypatch, answer)
    assert updates.check("0.1.0") is None
    assert len(net.requests) == 1


def test_a_read_error_mid_body_is_no_update(monkeypatch: pytest.MonkeyPatch) -> None:
    class Broken(FakeResponse):
        def read(self, amount: int = -1) -> bytes:
            raise TimeoutError("cut")

    install(monkeypatch, lambda r: Broken(release()))
    assert updates.check("0.1.0") is None


def test_an_oversized_body_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    read_sizes: list[int] = []

    class Recording(FakeResponse):
        def read(self, amount: int = -1) -> bytes:
            read_sizes.append(amount)
            return super().read(amount)

    big = release(body="x" * updates.MAX_BYTES)
    install(monkeypatch, lambda r: Recording(big))
    assert updates.check("0.1.0") is None
    assert read_sizes == [updates.MAX_BYTES + 1], "the body is read only up to the limit"
    install(monkeypatch, lambda r: FakeResponse(release(body="x" * 1000)))
    assert updates.check("0.1.0") == Update("v0.2.0", PAGE), "a normal size passes"
