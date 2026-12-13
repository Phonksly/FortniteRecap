"""The update check: asks GitHub for the newest release of FortniteRecap and tells whether it is newer than this one.

The request carries nothing about the user: a plain GET of the public "latest release" address with a fixed
User-Agent and Accept header, no cookies, and redirects are not followed, so the app never talks to another host.
Only two fields of the answer are read, the release's tag and its page; both are checked before they are used. Any
failure means "no update known", and the engine asks again at its next check. Nothing is downloaded: the tray only
offers the release page, which the user's own browser opens.
"""

import http.client
import json
import re
import urllib.request
from typing import NamedTuple

import fortniterecap

URL = "https://api.github.com/repos/Phonksly/FortniteRecap/releases/latest"
RELEASES_PAGE = "https://github.com/Phonksly/FortniteRecap/"  # every release page the tray may open starts so
HEADERS = {"User-Agent": "FortniteRecap", "Accept": "application/vnd.github+json"}
TIMEOUT_S = 10
MAX_BYTES = 1024 * 1024  # the answer about one release is a few KB; anything far bigger is refused
# A release tag: "v1.2.3". Pre-release tags ("v1.2.3-beta") do not match.
_TAG = re.compile(r"v([0-9]{1,6})\.([0-9]{1,6})\.([0-9]{1,6})")
_PAGE_REST = re.compile(r"(?!.*\.\.)[A-Za-z0-9._/-]{0,200}")  # what may follow RELEASES_PAGE; no ".." step up


class Update(NamedTuple):
    """A newer release: its tag ("v0.2.0") and its page on GitHub."""

    tag: str
    url: str


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect: a redirect turns into an error instead of a request to another host."""

    def redirect_request(self, req: urllib.request.Request, fp: object, code: int, msg: str, headers: object,
                         newurl: str) -> None:
        """Return no new request, which makes urllib raise the redirect as an HTTPError."""
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def urlopen(request: urllib.request.Request, timeout: float) -> http.client.HTTPResponse:
    """Open one request without following redirects. Tests replace this function with a fake."""
    return _opener.open(request, timeout=timeout)


def release_version(tag: object) -> tuple[int, int, int] | None:
    """The version of a release tag like "v1.2.3" as numbers; None for anything else (a pre-release tag included)."""
    if not isinstance(tag, str):
        return None
    match = _TAG.fullmatch(tag)
    return None if match is None else (int(match[1]), int(match[2]), int(match[3]))


def _own_version(version: str) -> tuple[int, int, int] | None:
    """This app's version ("0.1.0") as numbers."""
    return release_version(version if version.startswith("v") else "v" + version)


def is_newer(tag: object, current: str) -> bool:
    """True when the release tag names a version above `current`; False for an older, equal or unreadable one."""
    theirs, ours = release_version(tag), _own_version(current)
    return theirs is not None and ours is not None and theirs > ours


def valid_page(url: object) -> bool:
    """Tell whether an address is a page of this app's repository on GitHub (the only kind the tray opens)."""
    return (isinstance(url, str) and url.startswith(RELEASES_PAGE)
            and _PAGE_REST.fullmatch(url[len(RELEASES_PAGE):]) is not None)


def check(current: str = fortniterecap.__version__) -> Update | None:
    """Ask GitHub for the newest release. Returns it when it is newer than `current`, else None.

    Never raises: no network, an error status, a timeout, a body that is too big or not the expected JSON all give
    None. Blocks for up to the timeout.
    """
    request = urllib.request.Request(URL, headers=HEADERS, method="GET")
    try:
        with urlopen(request, timeout=TIMEOUT_S) as response:
            if response.status != 200:
                return None
            body = response.read(MAX_BYTES + 1)
    except (OSError, ValueError, http.client.HTTPException):  # URLError, HTTPError and timeouts are OSError
        return None
    if len(body) > MAX_BYTES:
        return None
    try:
        release = json.loads(body)
    except (ValueError, RecursionError):  # not JSON, not UTF-8, or nested too deep
        return None
    if not isinstance(release, dict):
        return None
    tag, url = release.get("tag_name"), release.get("html_url")
    if not is_newer(tag, current) or not valid_page(url):
        return None
    return Update(tag, url)
