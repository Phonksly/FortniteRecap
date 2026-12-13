"""Skin pictures: downloaded once from fortnite-api.com and kept in a folder.

One of the app's two network uses (the other is the update check, updates.py). A request carries only the skin id
(in the URL); no cookies, no extra headers, and redirects are not followed, so the app never talks to another host.
An answer is kept only if it is status 200 and a PNG; a failure keeps nothing on disk, so the next start of the app
asks again.
"""

import http.client
import os
import re
import tempfile
import urllib.request
from pathlib import Path

URL = "https://fortnite-api.com/images/cosmetics/br/{id}/smallicon.png"
TIMEOUT_S = 10
MAX_BYTES = 2 * 1024 * 1024  # a small icon is about 25 KB; anything far bigger is not a skin picture
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_SKIN_ID = re.compile(r"[A-Za-z0-9_]{1,128}")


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


def valid_id(skin_id: object) -> bool:
    """Tell whether a skin id is safe to put in a URL and a file name."""
    return isinstance(skin_id, str) and _SKIN_ID.fullmatch(skin_id) is not None


class SkinStore:
    """The skin pictures in one folder, as <lower-case id>.png."""

    def __init__(self, folder: Path) -> None:
        """Use `folder` for the pictures; it is made on the first download."""
        self.folder = Path(folder)

    def cached(self, skin_id: str | None) -> Path | None:
        """Return the picture file of a skin if it is already on disk, else None. Never uses the network, never
        raises (a folder the user may not read counts as empty)."""
        if not valid_id(skin_id):
            return None
        path = self.folder / f"{skin_id.lower()}.png"
        return path if os.path.isfile(path) else None

    def download(self, skin_id: str | None) -> Path | None:
        """Return the picture file of a skin, downloading it first if needed; None when there is no picture.

        Blocks for up to the timeout.
        """
        path = self.cached(skin_id)
        if path is not None or not valid_id(skin_id):
            return path
        key = skin_id.lower()
        body = _fetch(key)
        return None if body is None else _write_atomic(self.folder / f"{key}.png", body)


def _fetch(key: str) -> bytes | None:
    """Download the picture of a lower-case skin id; None for any error or an answer that is not a PNG."""
    request = urllib.request.Request(URL.format(id=key), method="GET")
    try:
        with urlopen(request, timeout=TIMEOUT_S) as response:
            if response.status != 200:
                return None
            body = response.read(MAX_BYTES + 1)
    except (OSError, ValueError, http.client.HTTPException):  # URLError, HTTPError and timeouts are OSError
        return None
    if len(body) > MAX_BYTES or not body.startswith(PNG_SIGNATURE):
        return None
    return body


def _write_atomic(path: Path, body: bytes) -> Path | None:
    """Write the file through a temp file in the same folder and a replace; None if the disk refuses."""
    tmp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=path.stem + ".", suffix=".tmp", dir=path.parent)
        with os.fdopen(fd, "wb") as f:
            f.write(body)
        os.replace(tmp, path)
        return path
    except OSError:
        if tmp is not None:
            Path(tmp).unlink(missing_ok=True)
        return None
