"""Tests of the skin picture store, with a local fake in place of the network."""

import socket
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

import pytest

from fortniterecap import skins
from fortniterecap.skins import SkinStore

PNG = skins.PNG_SIGNATURE + b"\x00\x00\x00\rIHDR" + b"\x00" * 64
SKIN = "CID_A_123_Athena_Commando_M_Example"


class FakeResponse:
    """The part of an http.client response that the store uses."""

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
    """Replaces skins.urlopen: records each request and answers with the given function."""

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
    monkeypatch.setattr(skins, "urlopen", net)
    return net


def raise_(error: BaseException) -> Callable[[urllib.request.Request], FakeResponse]:
    def answer(request: urllib.request.Request) -> FakeResponse:
        raise error
    return answer


def test_good_png_is_saved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    net = install(monkeypatch, lambda r: FakeResponse(PNG))
    store = SkinStore(tmp_path / "skins")
    path = store.download(SKIN)
    assert path == tmp_path / "skins" / f"{SKIN.lower()}.png"
    assert path.read_bytes() == PNG
    assert [r.full_url for r in net.requests] == [
        f"https://fortnite-api.com/images/cosmetics/br/{SKIN.lower()}/smallicon.png"]
    assert net.timeouts == [10]
    assert store.cached(SKIN) == path
    assert store.cached(SKIN.lower()) == path


def test_cached_never_uses_the_network(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    net = install(monkeypatch, lambda r: FakeResponse(PNG))
    store = SkinStore(tmp_path)
    assert store.cached(SKIN) is None
    assert net.requests == []


def test_second_call_does_not_download_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    net = install(monkeypatch, lambda r: FakeResponse(PNG))
    first = SkinStore(tmp_path).download(SKIN)
    again = SkinStore(tmp_path).download(SKIN.upper())  # a new store, as after a restart; the id in another case
    assert first == again
    assert len(net.requests) == 1


@pytest.mark.parametrize("answer", [
    lambda r: FakeResponse(PNG, status=204),
    lambda r: FakeResponse(PNG, status=203),
    raise_(urllib.error.HTTPError("u", 404, "Not Found", {}, None)),  # type: ignore[arg-type]
    raise_(urllib.error.HTTPError("u", 302, "Found", {}, None)),  # type: ignore[arg-type] - a refused redirect
    lambda r: FakeResponse(b"<html>not a picture</html>"),
    lambda r: FakeResponse(b""),
    lambda r: FakeResponse(PNG[:7]),
    lambda r: FakeResponse(PNG + b"\x00" * skins.MAX_BYTES),
    raise_(TimeoutError("timed out")),
    raise_(socket.timeout("timed out")),
    raise_(urllib.error.URLError("no route")),
    raise_(ConnectionResetError()),
], ids=["204", "203", "404", "redirect", "html", "empty", "short", "too-big", "timeout", "socket-timeout",
        "url-error", "reset"])
def test_failure_caches_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                answer: Callable[[urllib.request.Request], FakeResponse]) -> None:
    net = install(monkeypatch, answer)
    folder = tmp_path / "skins"
    store = SkinStore(folder)
    assert store.download(SKIN) is None
    assert store.cached(SKIN) is None
    assert not folder.exists() or list(folder.iterdir()) == []
    assert len(net.requests) == 1


def test_failure_is_asked_again_later(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    net = install(monkeypatch, raise_(TimeoutError()))
    assert SkinStore(tmp_path).download(SKIN) is None
    # The next start of the app asks again, and this time it works.
    net.answer = lambda r: FakeResponse(PNG)
    assert SkinStore(tmp_path).download(SKIN) == tmp_path / f"{SKIN.lower()}.png"
    assert len(net.requests) == 2


def test_read_error_mid_body_leaves_no_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Broken(FakeResponse):
        def read(self, amount: int = -1) -> bytes:
            raise ConnectionResetError("cut")

    install(monkeypatch, lambda r: Broken(PNG))
    assert SkinStore(tmp_path).download(SKIN) is None
    assert list(tmp_path.iterdir()) == []


def test_failed_write_leaves_no_half_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install(monkeypatch, lambda r: FakeResponse(PNG))

    def broken_replace(src: str, dst: str) -> None:
        raise PermissionError("locked")

    monkeypatch.setattr(skins.os, "replace", broken_replace)
    store = SkinStore(tmp_path)
    assert store.download(SKIN) is None
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("bad", [
    None, "", "a" * 129, "../evil", "cid 028", "cid-028", "cid/028", "cid\\028", "cid.png", "cid%2F028",
    "cid_028\n", "ｃｉｄ", "cid?x=1", "cid#x", 28,
])
def test_bad_id_never_reaches_the_network(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad: object) -> None:
    net = install(monkeypatch, lambda r: FakeResponse(PNG))
    store = SkinStore(tmp_path)
    assert store.download(bad) is None  # type: ignore[arg-type]
    assert store.cached(bad) is None  # type: ignore[arg-type]
    assert net.requests == []
    assert list(tmp_path.iterdir()) == []


def test_longest_valid_id_is_accepted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    net = install(monkeypatch, lambda r: FakeResponse(PNG))
    assert SkinStore(tmp_path).download("a" * 128) is not None
    assert len(net.requests) == 1
