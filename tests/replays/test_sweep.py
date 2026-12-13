"""
The real-replay sweep (``sweep.py``) over the folder given with ``--replays``: every replay is read without a crash
of the tool, and every match read is complete in the cache's shape. Skipped without ``--replays``.

    .venv\\Scripts\\python.exe -m pytest tests/replays -q --replays <folder>
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import sweep
from fortniterecap.cache import complete_match


@pytest.fixture
def replay_folder(request) -> Path:
    """The --replays folder (subfolders count too); skips without one."""
    value = request.config.getoption("--replays")
    if not value:
        pytest.skip("no --replays folder given")
    folder = Path(value)
    if not sweep.find_replays(folder):
        pytest.skip(f"no .replay files under {folder}")
    return folder


def test_sweep_reads_every_replay(replay_folder: Path, tmp_path: Path, capsys) -> None:
    saved = tmp_path / "saved"
    assert sweep.main([str(replay_folder), "--save", str(saved)]) == 0
    print(capsys.readouterr().out)
    records = [json.loads(p.read_text(encoding="utf-8")) for p in saved.rglob("*.json")]
    assert records, "no replay was finished"
    for record in records:
        if record["status"] == "ok":
            assert complete_match(record["match"]) == record["match"], record["file"]
    # The saved results compare equal to themselves (the --compare path runs and finds nothing).
    changed, unsaved = sweep.compare([sweep.Outcome(r["file"], r["status"], None, r.get("match"), r.get("error"))
                                      for r in records], saved)
    assert changed == {} and unsaved == []


def test_a_name_with_a_lone_surrogate_is_saved_and_compares_equal(tmp_path: Path) -> None:
    """A replay can hold a name with half of a UTF-16 pair; saving it must not raise, and it reads back the same."""
    match = {"eliminated": [{"name": "Bad\udc80Name"}]}
    outcome = sweep.Outcome("a.replay", "ok", 1.0, match, None)
    sweep.save([outcome], tmp_path)
    assert json.loads((tmp_path / "a.json").read_text(encoding="utf-8"))["match"] == match
    assert sweep.compare([outcome], tmp_path) == ({}, [])


def test_differences_names_each_changed_key() -> None:
    old = {"placement": 2, "eliminated": [{"name": "Alpha"}], "gameKills": 1}
    new = {"placement": 3, "eliminated": [{"name": "Alpha"}, {"name": "Beta"}], "mode": "Reload"}
    assert sweep.differences(new, old) == [
        "eliminated: 2 items != 1 before",
        "gameKills: key is gone",
        "mode: new key",
        "placement: 3 != 2 before",
    ]
    assert sweep.differences({"lengthS": 1.0}, {"lengthS": 1}) == ["lengthS: 1.0 != 1 before"]
    assert sweep.differences(old, json.loads(json.dumps(old))) == []


def test_report_lists_the_matches_left_before_the_bus(capsys) -> None:
    """The report names each match the window does not list, so a sweep over real replays can be checked by hand."""
    played = {"mode": "Battle Royale", "jumped": True, "placement": 12, "gameKills": 1, "lengthS": 1500.0,
              "eliminated": [{"name": "Alpha"}], "eliminatedBy": []}
    left = {"mode": "Battle Royale", "jumped": False, "placement": None, "gameKills": None, "lengthS": 6.4,
            "eliminated": [], "eliminatedBy": []}
    sweep.report([sweep.Outcome("played.replay", "ok", 1.0, played, None),
                  sweep.Outcome("left.replay", "ok", 0.4, left, None)], 1.5)
    out = capsys.readouterr().out
    assert "left before the battle bus (not listed by the window): 1\n  left.replay: Battle Royale, 6.4 s\n" in out
