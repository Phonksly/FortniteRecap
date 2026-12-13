"""Tests of the match cache: the replay hash, the index, saving and loading entries, versions and pruning."""

import hashlib
import json
import os
from pathlib import Path

import pytest

from fortniterecap import cache
from fortniterecap.cache import CACHE_VERSION, HASH_SPAN, MatchCache, complete_match, hash_replay

MIB = 1024 * 1024
REPLAY = {"name": "UnsavedReplay-2026.01.02-20.15.00.replay", "size": 4096, "mtime": 1767384900.5}


def make_match() -> dict:
    """An invented match with every key of a match and one row in each list."""
    return {
        "startLocal": "2026-01-02T20:15:00.000",
        "lengthS": 1234.5,
        "mode": "Battle Royale",
        "playlist": "Playlist_NoBuildBR_Habanero_Solo",
        "islandTitle": None,
        "ranked": True,
        "zeroBuild": True,
        "teamSize": "Solo",
        "tournament": True,
        "firstPerson": False,
        "placement": 3,
        "jumped": True,
        "gameKills": 1,
        "eliminated": [{"t": 400.0, "name": "PixelHeron", "anonymousLabel": None, "skin": "CID_001_Test",
                        "bot": False, "epicId": "0123456789abcdef0123456789abcdef"}],
        "eliminatedBy": [{"t": 1200.25, "name": None, "anonymousLabel": "Anonymous[42]", "skin": None,
                          "bot": False, "epicId": "fedcba9876543210fedcba9876543210"}],
    }


def write_file(path: Path, data: bytes) -> Path:
    path.write_bytes(data)
    return path


def pattern(size: int, seed: int = 0) -> bytes:
    """Deterministic bytes of a given size, different for each seed."""
    block = hashlib.sha256(seed.to_bytes(4, "little")).digest()
    return (block * (size // len(block) + 1))[:size]


def entry_path(folder: Path, replay_hash: str) -> Path:
    return folder / "matches" / f"{replay_hash}.json"


H1, H2 = "a" * 64, "b" * 64


# --- the replay hash -------------------------------------------------------------------------------------------------

def test_hash_is_stable_and_differs_between_files(tmp_path):
    a = write_file(tmp_path / "a.replay", pattern(3 * MIB, 1))
    b = write_file(tmp_path / "b.replay", pattern(3 * MIB, 2))
    assert hash_replay(a) == hash_replay(a)
    assert hash_replay(a) != hash_replay(b)
    assert len(hash_replay(a)) == 64 and hash_replay(a) == hash_replay(a).lower()


def test_hash_of_a_small_file_covers_size_and_all_bytes(tmp_path):
    data = pattern(1500 * 1024, 3)
    path = write_file(tmp_path / "small.replay", data)
    assert hash_replay(path) == hashlib.sha256(len(data).to_bytes(8, "little") + data).hexdigest()
    assert hash_replay(write_file(tmp_path / "empty.replay", b"")) == hashlib.sha256(bytes(8)).hexdigest()


def test_hash_of_a_large_file_covers_size_and_both_ends(tmp_path):
    data = pattern(5 * MIB + 7, 4)
    path = write_file(tmp_path / "large.replay", data)
    expected = hashlib.sha256(len(data).to_bytes(8, "little") + data[:HASH_SPAN] + data[-HASH_SPAN:]).hexdigest()
    assert hash_replay(path) == expected


@pytest.mark.parametrize("offset", [0, MIB - 1, 4 * MIB, 5 * MIB - 1])
def test_hash_changes_when_a_byte_at_either_end_changes(tmp_path, offset):
    data = bytearray(pattern(5 * MIB, 5))
    before = hash_replay(write_file(tmp_path / "before.replay", bytes(data)))
    data[offset] ^= 0xFF
    assert hash_replay(write_file(tmp_path / "after.replay", bytes(data))) != before


def test_hash_ignores_the_middle_of_a_large_file(tmp_path):
    # As hash_replay says: the middle is not hashed. Two matches still differ, as their size and both ends differ.
    data = bytearray(pattern(5 * MIB, 6))
    before = hash_replay(write_file(tmp_path / "before.replay", bytes(data)))
    data[2 * MIB] ^= 0xFF
    assert hash_replay(write_file(tmp_path / "after.replay", bytes(data))) == before


def test_hash_changes_with_the_size(tmp_path):
    data = pattern(3 * MIB, 7)
    assert hash_replay(write_file(tmp_path / "a.replay", data)) != hash_replay(
        write_file(tmp_path / "b.replay", data + b"\0"))


# --- the index -------------------------------------------------------------------------------------------------------

@pytest.fixture
def hash_counter(monkeypatch):
    """Counts how often a replay file is really read for its hash."""
    calls = []

    def counting(path):
        calls.append(Path(path).name)
        return real(path)

    real = cache.hash_replay
    monkeypatch.setattr(cache, "hash_replay", counting)
    return calls


def test_index_avoids_a_second_hash(tmp_path, hash_counter):
    replay = write_file(tmp_path / "m.replay", pattern(3 * MIB, 8))
    folder = tmp_path / "cache"
    first = MatchCache(folder, 1, "0.1.0").replay_hash(replay)
    assert MatchCache(folder, 1, "0.1.0").replay_hash(replay) == first  # a new start reads the index from disk
    assert hash_counter == ["m.replay"]
    assert first == hash_replay(replay)


def test_index_hashes_again_when_the_file_changed(tmp_path, hash_counter):
    replay = write_file(tmp_path / "m.replay", pattern(MIB, 9))
    store = MatchCache(tmp_path / "cache", 1, "0.1.0")
    store.replay_hash(replay)
    os.utime(replay, ns=(replay.stat().st_atime_ns, replay.stat().st_mtime_ns + 5_000_000_000))
    store.replay_hash(replay)
    replay.write_bytes(pattern(MIB + 1, 9))
    store.replay_hash(replay)
    assert hash_counter == ["m.replay"] * 3


def test_a_damaged_index_counts_as_empty(tmp_path, hash_counter):
    replay = write_file(tmp_path / "m.replay", pattern(MIB, 10))
    folder = tmp_path / "cache"
    MatchCache(folder, 1, "0.1.0").replay_hash(replay)
    for damage in ("{not json", '["a list"]', '{"m.replay": {"size": "x", "mtimeNs": 1, "hash": "zz"}}'):
        (folder / "index.json").write_text(damage, encoding="utf-8")
        assert MatchCache(folder, 1, "0.1.0").replay_hash(replay) == hash_replay(replay)
    assert len(hash_counter) == 4


# --- entries ---------------------------------------------------------------------------------------------------------

def test_write_and_read(tmp_path):
    folder = tmp_path / "cache"
    MatchCache(folder, 1, "0.1.0").save(H1, REPLAY, make_match())
    loaded = MatchCache(folder, 1, "0.1.0").load(H1)
    assert loaded is not None
    assert loaded.match == make_match()
    assert loaded.current is True
    saved = json.loads(entry_path(folder, H1).read_text(encoding="utf-8"))
    assert saved["cacheVersion"] == CACHE_VERSION and saved["parserVersion"] == 1 and saved["appVersion"] == "0.1.0"
    assert MatchCache(folder, 1, "0.1.0").load(H2) is None


def test_text_with_emoji_and_odd_characters_survives(tmp_path):
    match = make_match() | {"mode": "Creative", "islandTitle": "\U0001F525 1v1 Build Fights ✨"}
    store = MatchCache(tmp_path, 1, "0.1.0")
    store.save(H1, REPLAY, match)
    assert store.load(H1).match["islandTitle"] == match["islandTitle"]


def test_save_replaces_an_older_entry(tmp_path):
    store = MatchCache(tmp_path, 1, "0.1.0")
    store.save(H1, REPLAY, make_match())
    store.save(H1, REPLAY, make_match() | {"placement": 1})
    assert store.load(H1).match["placement"] == 1
    assert [p.name for p in (tmp_path / "matches").iterdir()] == [f"{H1}.json"]


@pytest.mark.parametrize("versions", [(2, "0.1.0"), (1, "0.2.0")])
def test_another_parser_or_app_version_is_shown_and_flagged(tmp_path, versions):
    MatchCache(tmp_path, 1, "0.1.0").save(H1, REPLAY, make_match())
    store = MatchCache(tmp_path, *versions)
    loaded = store.load(H1)
    assert loaded.match == make_match() and loaded.current is False
    store.save(H1, REPLAY, make_match())  # the replay was read again in the background
    assert store.load(H1).current is True


def test_another_cache_version_gets_defaults_and_drops_unknown_keys(tmp_path):
    match = make_match()
    del match["gameKills"], match["eliminated"][0]["name"]
    match["unknownField"] = "dropped"
    match["eliminatedBy"][0]["unknownRowField"] = 1
    entry = {"cacheVersion": CACHE_VERSION + 1, "parserVersion": 1, "appVersion": "0.1.0", "replay": REPLAY,
             "match": match}
    (tmp_path / "matches").mkdir()
    entry_path(tmp_path, H1).write_text(json.dumps(entry), encoding="utf-8")
    loaded = MatchCache(tmp_path, 1, "0.1.0").load(H1)
    assert loaded.current is False
    row = make_match()["eliminated"][0] | {"name": None}
    assert loaded.match == make_match() | {"gameKills": None, "eliminated": [row]}


def test_complete_match_fills_every_key_with_defaults():
    match = complete_match({})
    assert match == {"startLocal": None, "lengthS": 0.0, "mode": "", "playlist": None, "islandTitle": None,
                     "ranked": False, "zeroBuild": False, "teamSize": None, "tournament": False,
                     "firstPerson": False, "placement": None, "jumped": None, "gameKills": None, "eliminated": [],
                     "eliminatedBy": []}
    assert complete_match({})["eliminated"] is not match["eliminated"]  # defaults are never shared
    assert complete_match(make_match() | {"lengthS": 1800})["lengthS"] == 1800.0
    assert isinstance(complete_match(make_match() | {"lengthS": 1800})["lengthS"], float)


def old_entry(match: dict) -> dict:
    """An entry as the first cache version saved it: no "firstPerson" and no "jumped" key."""
    match = {key: value for key, value in match.items() if key not in ("firstPerson", "jumped")}
    return {"cacheVersion": 1, "parserVersion": 1, "appVersion": "0.1.0", "replay": REPLAY, "match": match}


def test_an_older_entry_gets_a_new_name_part_from_its_saved_playlist(tmp_path):
    """A name part the entry was saved without is found in its playlist, so the name is right before the replay is
    read again; "jumped" is not known yet (None)."""
    (tmp_path / "matches").mkdir()
    first_person = make_match() | {"playlist": "Playlist_BrotherBouquet_NoBuild_Duo", "ranked": False,
                                   "tournament": False, "teamSize": "Duo"}
    entry_path(tmp_path, H1).write_text(json.dumps(old_entry(first_person)), encoding="utf-8")
    entry_path(tmp_path, H2).write_text(json.dumps(old_entry(make_match())), encoding="utf-8")
    store = MatchCache(tmp_path, 2, "0.1.0")
    loaded = store.load(H1)
    assert loaded.current is False
    assert loaded.match == first_person | {"firstPerson": True, "jumped": None}
    assert store.load(H2).match == make_match() | {"firstPerson": False, "jumped": None}


def test_a_saved_name_part_is_kept_as_it_is():
    """Only a missing name part comes from the playlist; a saved one is the value read from the replay."""
    match = make_match() | {"playlist": "Playlist_BrotherBouquet_Solo", "firstPerson": False}
    assert complete_match(match)["firstPerson"] is False
    assert complete_match(make_match() | {"firstPerson": True})["firstPerson"] is True


@pytest.mark.parametrize("change", [
    {"placement": True},
    {"firstPerson": None},
    {"jumped": 1},
    {"jumped": "no"},
    {"placement": 2.0},
    {"lengthS": "long"},
    {"ranked": 1},
    {"tournament": None},
    {"teamSize": "Quad"},
    {"mode": None},
    {"eliminated": "nobody"},
    {"eliminated": [None]},
    {"eliminatedBy": [{"t": 1.0, "bot": "no"}]},
    {"eliminatedBy": [{"epicId": 5}]},
    {"lengthS": 10 ** 400},  # a float cannot hold it
    {"lengthS": float("nan")},
    {"lengthS": float("inf")},
    {"eliminated": [{"t": -(10 ** 400)}]},
])
def test_a_wrong_type_means_no_entry(tmp_path, change):
    assert complete_match(make_match() | change) is None
    entry = {"cacheVersion": CACHE_VERSION, "parserVersion": 1, "appVersion": "0.1.0", "replay": REPLAY,
             "match": make_match() | change}
    (tmp_path / "matches").mkdir()
    entry_path(tmp_path, H1).write_text(json.dumps(entry), encoding="utf-8")
    assert MatchCache(tmp_path, 1, "0.1.0").load(H1) is None


@pytest.mark.parametrize("damage", [
    "",
    "{\"cacheVersion\": 1, \"match\": {",
    "[1, 2]",
    "\"text\"",
    json.dumps({"parserVersion": 1, "appVersion": "0.1.0", "replay": REPLAY, "match": {}}),
    json.dumps({"cacheVersion": "1", "parserVersion": 1, "appVersion": "0.1.0", "replay": REPLAY, "match": {}}),
    json.dumps({"cacheVersion": 1, "parserVersion": 1, "appVersion": "0.1.0", "match": {}}),
    json.dumps({"cacheVersion": 1, "parserVersion": 1, "appVersion": "0.1.0", "replay": REPLAY | {"size": "big"},
                "match": {}}),
    json.dumps({"cacheVersion": 1, "parserVersion": 1, "appVersion": "0.1.0", "replay": REPLAY, "match": []}),
    json.dumps({"cacheVersion": 1, "parserVersion": 1, "appVersion": "0.1.0", "replay": REPLAY | {"mtime": 10 ** 400},
                "match": {}}),
    "[" * 100_000 + "]" * 100_000,  # nesting too deep for the JSON reader
])
def test_a_damaged_entry_counts_as_missing(tmp_path, damage):
    (tmp_path / "matches").mkdir()
    entry_path(tmp_path, H1).write_text(damage, encoding="utf-8")
    assert MatchCache(tmp_path, 1, "0.1.0").load(H1) is None


def test_a_deeply_nested_index_counts_as_empty(tmp_path):
    (tmp_path / "index.json").write_text("{\"a\": " + "[" * 100_000 + "]" * 100_000 + "}", encoding="utf-8")
    store = MatchCache(tmp_path, 1, "0.1.0")
    replay = write_file(tmp_path / "m.replay", pattern(MIB, 15))
    assert store.replay_hash(replay) == hash_replay(replay)


def test_a_bad_hash_is_refused(tmp_path):
    store = MatchCache(tmp_path, 1, "0.1.0")
    for bad in ("../index", "A" * 64, "a" * 63, ""):
        assert store.load(bad) is None
        with pytest.raises(ValueError):
            store.save(bad, REPLAY, make_match())
    assert not (tmp_path / "matches").exists()


def test_save_refuses_a_wrong_match_or_replay(tmp_path):
    store = MatchCache(tmp_path, 1, "0.1.0")
    with pytest.raises(ValueError):
        store.save(H1, REPLAY, make_match() | {"placement": "first"})
    with pytest.raises(ValueError):
        store.save(H1, {"name": "x.replay"}, make_match())
    assert store.load(H1) is None


# --- interrupted writes ----------------------------------------------------------------------------------------------

class Interrupted(Exception):
    pass


def test_an_interrupted_write_leaves_no_broken_file(tmp_path, monkeypatch):
    store = MatchCache(tmp_path, 1, "0.1.0")
    store.save(H1, REPLAY, make_match())

    def fail(fd):
        raise Interrupted

    monkeypatch.setattr(cache.os, "fsync", fail)
    with pytest.raises(Interrupted):
        store.save(H1, REPLAY, make_match() | {"placement": 1})
    with pytest.raises(Interrupted):
        store.save(H2, REPLAY, make_match())
    monkeypatch.undo()
    assert store.load(H1).match == make_match()  # the old entry is whole
    assert store.load(H2) is None
    assert [p.name for p in (tmp_path / "matches").iterdir()] == [f"{H1}.json"]


def test_left_over_temp_files_are_ignored_and_removed(tmp_path):
    store = MatchCache(tmp_path, 1, "0.1.0")
    store.save(H1, REPLAY, make_match())
    (tmp_path / "matches" / f"{H2}.json.x1y2.tmp").write_text('{"cacheVer', encoding="utf-8")
    (tmp_path / "index.json.x1y2.tmp").write_text("{", encoding="utf-8")
    assert store.load(H2) is None
    store.prune({REPLAY["name"]: H1})
    assert sorted(p.name for p in tmp_path.rglob("*")) == sorted(["matches", f"{H1}.json"])


# --- pruning ---------------------------------------------------------------------------------------------------------

def test_entries_of_deleted_replays_are_removed(tmp_path):
    folder = tmp_path / "cache"
    demos = tmp_path / "demos"
    demos.mkdir()
    a = write_file(demos / "a.replay", pattern(MIB, 11))
    b = write_file(demos / "b.replay", pattern(MIB, 12))
    store = MatchCache(folder, 1, "0.1.0")
    hashes = {p.name: store.replay_hash(p) for p in (a, b)}
    for name, replay_hash in hashes.items():
        store.save(replay_hash, REPLAY | {"name": name}, make_match())

    b.unlink()
    store.prune({"a.replay": hashes["a.replay"]})
    assert store.load(hashes["a.replay"]) is not None
    assert store.load(hashes["b.replay"]) is None
    assert not entry_path(folder, hashes["b.replay"]).exists()
    assert set(json.loads((folder / "index.json").read_text(encoding="utf-8"))) == {"a.replay"}
    assert MatchCache(folder, 1, "0.1.0").load(hashes["a.replay"]) is not None

    store.prune({})  # every replay is gone
    assert list((folder / "matches").iterdir()) == []
    assert json.loads((folder / "index.json").read_text(encoding="utf-8")) == {}


def test_prune_never_raises_when_the_disk_refuses(tmp_path, monkeypatch):
    """The engine prunes from its folder thread: a refused write must not end that thread."""
    store = MatchCache(tmp_path / "cache", 1, "0.1.0")
    a = write_file(tmp_path / "a.replay", pattern(MIB, 14))
    replay_hash = store.replay_hash(a)
    store.save(replay_hash, REPLAY | {"name": "a.replay"}, make_match())

    def refused(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(cache, "_write_json", refused)
    monkeypatch.setattr(Path, "unlink", refused)
    monkeypatch.setattr(Path, "iterdir", refused)
    store.prune({})
    monkeypatch.undo()
    store.prune({})  # the disk works again: everything left is deleted now
    assert list((tmp_path / "cache" / "matches").iterdir()) == []


def test_prune_without_a_cache_folder_does_nothing(tmp_path):
    MatchCache(tmp_path / "cache", 1, "0.1.0").prune({})
    assert not (tmp_path / "cache").exists()


def test_a_renamed_replay_keeps_its_entry(tmp_path):
    store = MatchCache(tmp_path / "cache", 1, "0.1.0")
    old = write_file(tmp_path / "old.replay", pattern(MIB, 13))
    replay_hash = store.replay_hash(old)
    store.save(replay_hash, REPLAY | {"name": "old.replay"}, make_match())
    new = old.rename(tmp_path / "new.replay")
    assert store.replay_hash(new) == replay_hash
    store.prune({"new.replay": replay_hash})
    assert store.load(replay_hash) is not None
    assert set(json.loads((tmp_path / "cache" / "index.json").read_text(encoding="utf-8"))) == {"new.replay"}
