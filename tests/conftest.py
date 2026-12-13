"""Shared pytest options and fixtures."""

from pathlib import Path

import pytest

from fortniterecap.replay_parser import peek_header


def pytest_addoption(parser):
    parser.addoption(
        "--replays",
        action="store",
        default=None,
        metavar="DIR",
        help="folder with real finished .replay files",
    )
    parser.addoption(
        "--exe",
        action="store",
        default=None,
        metavar="PATH",
        help="run the real-window tests against this built exe",
    )


@pytest.fixture
def replays_dir(request):
    """Folder of real replays from --replays; skips the test without one."""
    value = request.config.getoption("--replays")
    if not value:
        pytest.skip("no --replays folder given")
    folder = Path(value)
    if not folder.is_dir() or not any(folder.glob("*.replay")):
        pytest.skip(f"no .replay files in {folder}")
    if any(_being_recorded(path) for path in folder.glob("*.replay")):
        # The tests copy and read whole files; a replay the game still writes is never read past its header.
        pytest.skip(f"a replay in {folder} is still being recorded")
    return folder


def _being_recorded(path: Path) -> bool:
    """True when the replay's header says the game still records it (only the header is read)."""
    try:
        return peek_header(path)["isLive"]
    except ValueError:  # not a replay header at all: the tests that read the file report it
        return False


@pytest.fixture
def exe_path(request):
    """Path of the built exe from --exe, or None to run the source."""
    value = request.config.getoption("--exe")
    if not value:
        return None
    path = Path(value)
    if not path.is_file():
        pytest.fail(f"--exe file not found: {path}")
    return path
