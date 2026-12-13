"""The user's settings: the window's position and height (its width is fixed), and the sound tick.

The file is small JSON. Loading never fails: a missing or damaged file gives the defaults, unknown keys are ignored,
and a value of the wrong type falls back to its default. Saving is atomic, so a crash never leaves half a file.
"""

import json
import os
import tempfile
from dataclasses import asdict, dataclass, fields
from pathlib import Path

MAX_PIXELS = 100_000  # no screen layout reaches this far; larger window values come from a broken file


@dataclass
class Settings:
    """The saved settings. The window fields are None until the window has been placed once."""

    x: int | None = None
    y: int | None = None
    height: int | None = None
    sound: bool = False


def _valid(name: str, value: object) -> bool:
    """Tell whether a value read from the file has the right type for its field. A window value far beyond any
    screen is refused too: Windows' 32-bit coordinates could not hold it and the window would fail to open."""
    if name == "sound":
        return isinstance(value, bool)
    return value is None or (isinstance(value, int) and not isinstance(value, bool) and abs(value) <= MAX_PIXELS)


def load(path: Path) -> Settings:
    """Read the settings file; give the defaults for anything missing, unknown or of the wrong type."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):  # RecursionError: nesting too deep for the JSON reader
        return Settings()
    if not isinstance(data, dict):
        return Settings()
    values = {f.name: data[f.name] for f in fields(Settings) if f.name in data and _valid(f.name, data[f.name])}
    return Settings(**values)


def save(path: Path, settings: Settings) -> None:
    """Write the settings atomically: a temp file in the same folder, then a replace."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(asdict(settings), f, indent=2)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
