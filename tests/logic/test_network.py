"""Proof that the app's code can reach only two hosts: fortnite-api.com for skin pictures and api.github.com for the
update check.

The checks scan every file under fortniterecap/ that exists when the test runs, so they keep their meaning as the app
grows:

1. Modules that can open a network connection are imported only by skins.py and updates.py; webbrowser (which hands
   a URL to the user's own browser) only by app.py.
2. Every http or https URL in the code is on the allow-list below, and the URLs the app itself asks are on exactly
   the two hosts. The others are only opened in the user's browser (a player's Fortnite Tracker page, a release page
   on github.com) or shown as text (Microsoft's WebView2 page).
3. The page loads nothing remote: no remote URL in a src, href, url() or @import, and no request API in its scripts.
4. With the network replaced by a recorder, a skin download asks exactly one URL on fortnite-api.com, with no extra
   headers, and the update check exactly one URL on api.github.com with only a User-Agent and an Accept header; a
   redirect to another host is refused.
"""

import ast
import email.message
import io
import re
import urllib.request
import urllib.response
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from fortniterecap import skins, updates

PACKAGE = Path(__file__).resolve().parents[2] / "fortniterecap"
CODE_SUFFIXES = {".py", ".js", ".mjs", ".html", ".htm", ".css", ".svg", ".json"}
UI_SUFFIXES = {".js", ".mjs", ".html", ".htm", ".css", ".svg"}

# Modules that can talk to the network (a name or any of its submodules).
NETWORK_MODULES = {
    "socket", "ssl", "socketserver", "selectors", "asyncio", "urllib.request", "http.client", "http.server",
    "http.cookiejar", "ftplib", "smtplib", "poplib", "imaplib", "nntplib", "telnetlib", "xmlrpc", "wsgiref",
    "requests", "urllib3", "httpx", "aiohttp", "websocket", "websockets", "pycurl", "grpc", "paramiko",
}
NETWORK_ALLOWED_IN = {"skins.py", "updates.py"}
# The only hosts the app itself connects to.
CONNECTS_TO = {"fortnite-api.com", "api.github.com"}
WEBBROWSER_ALLOWED_IN = {"app.py"}
# Windows' own network libraries, reachable through ctypes.
NETWORK_DLLS = re.compile(r"\b(ws2_32|wsock32|winhttp|wininet|urlmon|iphlpapi|dnsapi)\b", re.IGNORECASE)

# (which files, the URL or URL start that is allowed there)
SVG_NAMESPACES = ("http://www.w3.org/2000/svg", "http://www.w3.org/1999/xlink", "http://www.w3.org/1999/xhtml")
ALLOWED_URLS = [
    (lambda rel: rel == "skins.py", "https://fortnite-api.com/images/cosmetics/br/"),
    (lambda rel: rel == "updates.py", "https://api.github.com/repos/Phonksly/FortniteRecap/releases/latest"),
    # Opened in the user's browser, never asked by the app: a player's page and a release page.
    (lambda rel: rel == "links.py", "https://fortnitetracker.com/profile/all/"),
    (lambda rel: rel == "updates.py", "https://github.com/Phonksly/FortniteRecap/"),
    # The message box shown when the WebView2 runtime is missing points at Microsoft's download page.
    (lambda rel: rel.endswith(".py"), "https://developer.microsoft.com/microsoft-edge/webview2/"),
] + [(lambda rel: Path(rel).suffix in UI_SUFFIXES, ns) for ns in SVG_NAMESPACES]

URL = re.compile(r"""https?://[^\s"'`<>()\[\]{}\\,;]+""", re.IGNORECASE)
REMOTE = r"""\s*["']?\s*(?:https?:|ftp:|wss?:)?//"""
REMOTE_LOADS = [
    re.compile(r"""\b(?:src|href|srcset|action|poster|data|formaction|background)\s*=""" + REMOTE, re.IGNORECASE),
    re.compile(r"""\burl\(""" + REMOTE, re.IGNORECASE),
    re.compile(r"""@import\s+(?:url\()?""" + REMOTE, re.IGNORECASE),
    re.compile(r"""\bimport\s*(?:\(|[^;]*?\bfrom)""" + REMOTE, re.IGNORECASE),
]
REQUEST_APIS = re.compile(r"\b(fetch\s*\(|XMLHttpRequest|WebSocket|EventSource|sendBeacon|RTCPeerConnection)")


def files(suffixes: set[str]) -> list[Path]:
    """Every file under the package with one of the suffixes, caches left out."""
    return sorted(p for p in PACKAGE.rglob("*")
                  if p.is_file() and p.suffix.lower() in suffixes and "__pycache__" not in p.parts)


def rel(path: Path) -> str:
    return path.relative_to(PACKAGE).as_posix()


def imported_modules(tree: ast.AST) -> set[str]:
    """Full names of every module a Python file imports, including `from x import y` (as x and x.y)."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module)
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if name in ("__import__", "import_module") and node.args and isinstance(node.args[0], ast.Constant):
                names.add(str(node.args[0].value))
    return names


def is_network(module: str) -> bool:
    return any(module == n or module.startswith(n + ".") for n in NETWORK_MODULES)


def test_the_package_is_there() -> None:
    assert (PACKAGE / "__init__.py").is_file()
    assert (PACKAGE / "skins.py").is_file()


def test_network_modules_only_in_skins() -> None:
    found = []
    for path in files({".py"}):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for module in sorted(imported_modules(tree)):
            if is_network(module) and rel(path) not in NETWORK_ALLOWED_IN:
                found.append(f"{rel(path)} imports {module}")
            if module.split(".")[0] == "webbrowser" and rel(path) not in WEBBROWSER_ALLOWED_IN:
                found.append(f"{rel(path)} imports {module}")
    assert found == []


def test_dynamic_imports_name_no_network_module() -> None:
    found = []
    for path in files({".py"}):
        for match in re.finditer(r"""(?:__import__|import_module)\s*\(\s*["']([\w.]+)""", path.read_text("utf-8")):
            if is_network(match.group(1)) and rel(path) not in NETWORK_ALLOWED_IN:
                found.append(f"{rel(path)} loads {match.group(1)}")
    assert found == []


def test_no_windows_network_libraries() -> None:
    found = [f"{rel(p)}: {m.group(0)}" for p in files({".py"}) for m in NETWORK_DLLS.finditer(p.read_text("utf-8"))]
    assert found == []


@pytest.mark.parametrize("module", sorted(NETWORK_ALLOWED_IN))
def test_the_network_modules_use_it_only_through_urllib(module: str) -> None:
    tree = ast.parse((PACKAGE / module).read_text(encoding="utf-8"))
    network = {m for m in imported_modules(tree) if is_network(m)}
    assert network == {"urllib.request", "http.client"}


def test_every_url_is_allowed() -> None:
    found = []
    for path in files(CODE_SUFFIXES):
        for url in URL.findall(path.read_text(encoding="utf-8", errors="replace")):
            url = url.rstrip(".:")
            if not any(where(rel(path)) and url.startswith(allowed) for where, allowed in ALLOWED_URLS):
                found.append(f"{rel(path)}: {url}")
    assert found == []


def test_allow_list_matches_the_code() -> None:
    """The URLs the app really uses are where the allow-list expects them (else the list has gone stale)."""
    assert skins.URL.startswith("https://fortnite-api.com/images/cosmetics/br/")
    assert updates.URL == "https://api.github.com/repos/Phonksly/FortniteRecap/releases/latest"
    assert updates.RELEASES_PAGE == "https://github.com/Phonksly/FortniteRecap/"
    assert "https://fortnitetracker.com/profile/all/" in (PACKAGE / "links.py").read_text(encoding="utf-8")


def test_the_app_connects_to_exactly_two_hosts() -> None:
    """Every URL in the modules that may use the network is on one of the two hosts, or is the release page that only
    the browser opens; and both hosts are really used."""
    asked = set()
    for module in sorted(NETWORK_ALLOWED_IN):
        for url in URL.findall((PACKAGE / module).read_text(encoding="utf-8")):
            if not url.startswith(updates.RELEASES_PAGE):
                asked.add(urlsplit(url).hostname)
    assert asked == CONNECTS_TO
    assert {urlsplit(skins.URL).hostname, urlsplit(updates.URL).hostname} == CONNECTS_TO
    assert urlsplit(updates.RELEASES_PAGE).hostname == "github.com"
    hosts = {urlsplit(allowed).hostname for _, allowed in ALLOWED_URLS}
    assert hosts == CONNECTS_TO | {"fortnitetracker.com", "github.com", "developer.microsoft.com", "www.w3.org"}


def test_the_page_loads_nothing_remote() -> None:
    found = []
    for path in files(UI_SUFFIXES):
        text = path.read_text(encoding="utf-8", errors="replace")
        for pattern in REMOTE_LOADS:
            found += [f"{rel(path)}: {m.group(0)}" for m in pattern.finditer(text)]
        if path.suffix.lower() in {".js", ".mjs", ".html", ".htm"}:
            found += [f"{rel(path)}: {m.group(0)}" for m in REQUEST_APIS.finditer(text)]
    assert found == []


def test_the_remote_load_check_works() -> None:
    """The patterns above find what they must find (so an empty result above means something)."""
    samples = ['<img src="https://x.test/a.png">', "<link href='//x.test/a.css'>", "url(https://x.test/f.woff2)",
               '@import "https://x.test/a.css";', 'import x from "https://x.test/m.js"', "url( 'http://x.test/i' )"]
    for sample in samples:
        assert any(p.search(sample) for p in REMOTE_LOADS), sample
    for sample in ['<img src="skins/a.png">', 'url("fonts/Geist.woff2")', "<svg xmlns='http://www.w3.org/2000/svg'>"]:
        assert not any(p.search(sample) for p in REMOTE_LOADS), sample


# --- 4: a real download path with the network replaced --------------------------------------------------------------

PNG = skins.PNG_SIGNATURE + b"\x00" * 32
EXPECTED = "https://fortnite-api.com/images/cosmetics/br/cid_test_skin/smallicon.png"


def fake_response(url: str, status: int, body: bytes, headers: dict[str, str]) -> urllib.response.addinfourl:
    message = email.message.Message()
    for key, value in headers.items():
        message[key] = value
    response = urllib.response.addinfourl(io.BytesIO(body), message, url, status)
    response.msg = "OK" if status == 200 else "Found"
    return response


def test_download_asks_exactly_one_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[urllib.request.Request] = []

    def recorder(request: urllib.request.Request, timeout: float) -> urllib.response.addinfourl:
        asked.append(request)
        return fake_response(request.full_url, 200, PNG, {})

    monkeypatch.setattr(skins, "urlopen", recorder)
    assert skins.SkinStore(tmp_path).download("CID_Test_Skin") is not None
    assert [r.full_url for r in asked] == [EXPECTED]
    request = asked[0]
    assert request.get_method() == "GET"
    assert request.data is None
    assert request.header_items() == []  # no cookies, no names, nothing but what urllib itself adds


def test_the_real_opener_reaches_only_fortnite_api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Below urllib's opener (the one skins.py really uses): one https request to the expected URL, nothing else."""
    asked: list[str] = []

    def https_open(handler: urllib.request.HTTPSHandler, request: urllib.request.Request) -> object:
        asked.append(request.full_url)
        return fake_response(request.full_url, 200, PNG, {"Content-Type": "image/png"})

    def http_open(handler: urllib.request.HTTPHandler, request: urllib.request.Request) -> object:
        asked.append(request.full_url)
        raise AssertionError("plain http must never be used")

    monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", https_open)
    monkeypatch.setattr(urllib.request.HTTPHandler, "http_open", http_open)
    assert skins.SkinStore(tmp_path).download("cid_test_skin") is not None
    assert asked == [EXPECTED]


def test_a_redirect_to_another_host_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []

    def https_open(handler: urllib.request.HTTPSHandler, request: urllib.request.Request) -> object:
        asked.append(request.full_url)
        return fake_response(request.full_url, 302, b"", {"Location": "https://elsewhere.test/a.png"})

    monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", https_open)
    monkeypatch.setattr(urllib.request.HTTPHandler, "http_open", https_open)
    assert skins.SkinStore(tmp_path).download("cid_test_skin") is None
    assert asked == [EXPECTED]
    assert list(tmp_path.iterdir()) == []


# --- 4b: the update check with the network replaced ----------------------------------------------------------------

RELEASE = (b'{"tag_name": "v99.0.0", "html_url": "https://github.com/Phonksly/FortniteRecap/releases/tag/v99.0.0",'
           b' "body": "notes"}')


def test_the_update_check_asks_exactly_one_url_with_two_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    """Below urllib's opener (the one updates.py really uses): one https request to api.github.com, with nothing but
    the User-Agent, the Accept header and the Host that urllib adds; no cookie, no body."""
    asked: list[urllib.request.Request] = []

    def https_open(handler: urllib.request.HTTPSHandler, request: urllib.request.Request) -> object:
        asked.append(request)
        return fake_response(request.full_url, 200, RELEASE, {"Content-Type": "application/json"})

    def http_open(handler: urllib.request.HTTPHandler, request: urllib.request.Request) -> object:
        raise AssertionError("plain http must never be used")

    monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", https_open)
    monkeypatch.setattr(urllib.request.HTTPHandler, "http_open", http_open)
    assert updates.check("0.1.0") == updates.Update("v99.0.0",
                                                    "https://github.com/Phonksly/FortniteRecap/releases/tag/v99.0.0")
    assert [r.full_url for r in asked] == [updates.URL]
    request = asked[0]
    assert request.get_method() == "GET" and request.data is None
    assert dict(request.header_items()) == {"User-agent": "FortniteRecap", "Accept": "application/vnd.github+json",
                                            "Host": "api.github.com"}


def test_the_update_check_refuses_a_redirect_to_another_host(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []

    def https_open(handler: urllib.request.HTTPSHandler, request: urllib.request.Request) -> object:
        asked.append(request.full_url)
        return fake_response(request.full_url, 302, b"", {"Location": "https://elsewhere.test/latest"})

    monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", https_open)
    monkeypatch.setattr(urllib.request.HTTPHandler, "http_open", https_open)
    assert updates.check("0.1.0") is None
    assert asked == [updates.URL]
