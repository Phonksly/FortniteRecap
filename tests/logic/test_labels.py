"""Match names, kills, end times and the time and day labels, with a fixed clock."""
from datetime import date, datetime, timedelta, timezone

import pytest

from fortniterecap import labels


def match(**fields) -> dict:
    """A match with the fields of a Battle Royale replay that has no playlist words."""
    base = {"mode": "Battle Royale", "playlist": None, "islandTitle": None, "ranked": False, "zeroBuild": False,
            "teamSize": None, "tournament": False, "firstPerson": False, "placement": None, "jumped": True,
            "gameKills": None, "eliminated": [], "eliminatedBy": [],
            "startLocal": "2026-12-11T21:00:00.000", "lengthS": 1200.0}
    base.update(fields)
    return base


# --- plain_title ---

@pytest.mark.parametrize("title, plain", [
    ("Rapid Zero Build 2v2 🎯", "Rapid Zero Build 2v2"),
    ("🔥 BOX FIGHTS 🔥", "BOX FIGHTS"),
    ("1️⃣ v 1️⃣ Arena", "1 v 1 Arena"),  # keycaps: the digit stays, its marks go
    ("👨‍👩‍👧 Family  Tycoon", "Family Tycoon"),  # joined emoji and double spaces
    ("Zone Wars: Desert!", "Zone Wars: Desert!"),
    ("360° Box Fights", "360° Box Fights"),  # symbols of plain text stay
    ("^_^ Zone Wars", "^_^ Zone Wars"),
    ("Arena © 2026 👍🏽", "Arena © 2026"),  # the skin tone modifier goes with its emoji
    ("Νησί Ζόμπι", "Νησί Ζόμπι"),
    ("ゾーンウォーズ", "ゾーンウォーズ"),
    ("🎯🎯", ""),
    ("", ""),
])
def test_plain_title(title, plain):
    assert labels.plain_title(title) == plain


# --- match names ---

@pytest.mark.parametrize("fields, name", [
    ({"mode": "Reload", "ranked": True, "zeroBuild": True, "teamSize": "Duo"}, "Ranked Reload ZB Duo"),
    ({"teamSize": "Squad"}, "BR Squad"),
    ({"zeroBuild": True, "teamSize": "Solo"}, "BR ZB Solo"),
    ({"ranked": True, "teamSize": "Solo"}, "Ranked BR Solo"),
    ({"ranked": True, "zeroBuild": True, "teamSize": "Trio"}, "Ranked BR ZB Trio"),
    ({"mode": "Reload", "teamSize": "Squad"}, "Reload Squad"),
    ({"mode": "OG", "teamSize": "Solo"}, "OG Solo"),
    ({"mode": "OG", "ranked": True, "zeroBuild": True}, "Ranked OG ZB"),
    ({"tournament": True, "zeroBuild": True, "teamSize": "Squad"}, "Tournament BR ZB Squad"),
    ({"tournament": True, "ranked": True, "mode": "Reload", "teamSize": "Duo"}, "Tournament Ranked Reload Duo"),
    ({"mode": "Creative", "tournament": True}, "Creative"),
    ({"zeroBuild": True, "teamSize": "Duo", "firstPerson": True}, "BR ZB Duo FP"),  # first person comes last
    ({"teamSize": "Solo", "firstPerson": True}, "BR Solo FP"),
    ({"ranked": True, "zeroBuild": True, "teamSize": "Squad", "firstPerson": True}, "Ranked BR ZB Squad FP"),
    ({"firstPerson": True}, "BR FP"),
    ({"mode": "Creative", "firstPerson": True}, "Creative"),
    ({}, "BR"),
    ({"mode": "Blitz", "teamSize": "Duo"}, "Blitz Duo"),  # a mode this app does not know keeps its own name
    ({"mode": ""}, "Match"),
    ({"mode": "Creative"}, "Creative"),
    ({"mode": "Creative", "islandTitle": "Pro 1v1 Map ⚔️"}, "Pro 1v1 Map"),
    ({"mode": "Creative", "islandTitle": "🎮🕹️"}, "Creative"),  # only emoji: no usable title
    ({"mode": "Creative", "islandTitle": "   "}, "Creative"),
    ({"mode": "Creative", "islandTitle": "Red vs Blue 🟥🟦", "ranked": True}, "Red vs Blue"),
    ({"mode": "Battle Royale", "islandTitle": "Tilted Arena 🏟️", "teamSize": "Duo"}, "Tilted Arena"),
])
def test_match_name(fields, name):
    assert labels.match_name(match(**fields)) == name


# --- kills ---

def test_kills_are_the_games_count_when_it_is_higher():
    # the list misses eliminations the replay does not hold
    assert labels.match_kills(match(gameKills=7, eliminated=[{}] * 3)) == 7
    assert labels.match_kills(match(gameKills=0, eliminated=[])) == 0


def test_kills_are_the_list_when_it_is_longer():
    # in Reload the game's count can be written before the last eliminations
    assert labels.match_kills(match(gameKills=4, eliminated=[{}] * 5)) == 5
    assert labels.match_kills(match(gameKills=0, eliminated=[{}] * 2)) == 2


def test_kills_when_both_agree():
    assert labels.match_kills(match(gameKills=3, eliminated=[{}] * 3)) == 3


def test_kills_fall_back_to_the_list():
    assert labels.match_kills(match(gameKills=None, eliminated=[{}] * 3)) == 3
    assert labels.match_kills(match(gameKills=None, eliminated=[])) == 0


# --- start and end ---

def test_start_time_forms():
    assert labels.start_time("2026-10-26T19:07:12.345") == datetime(2026, 10, 26, 19, 7, 12, 345000)
    assert labels.start_time("2026-10-26T19:07:12") == datetime(2026, 10, 26, 19, 7, 12)
    assert labels.start_time(None) is None
    assert labels.start_time("") is None
    assert labels.start_time("not a time") is None
    assert labels.start_time("+010000-01-01T00:00:00.000") is None  # a year past 9999


def test_start_time_with_a_zone_becomes_local():
    aware = datetime(2026, 10, 26, 19, 0, tzinfo=timezone.utc)
    assert labels.start_time("2026-10-26T19:00:00+00:00") == aware.astimezone().replace(tzinfo=None)


def test_match_end_is_start_plus_length():
    assert labels.match_end(match(startLocal="2026-12-11T23:50:00.000", lengthS=1500.5)) == \
        datetime(2026, 12, 12, 0, 15, 0, 500000)
    assert labels.match_end(match(startLocal=None)) is None
    assert labels.match_end(match(lengthS=0.0)) == datetime(2026, 12, 11, 21, 0)


def test_match_end_across_a_change_of_clock():
    # 2026-03-08: clocks in North American zones jump from 2:00 to 3:00. A 20-minute match from 1:50 ends at 3:10.
    start, end = datetime(2026, 3, 8, 1, 50), datetime(2026, 3, 8, 3, 10)
    if end.timestamp() - start.timestamp() != 1200:
        pytest.skip("the PC's timezone does not change its clock that night")
    assert labels.match_end(match(startLocal="2026-03-08T01:50:00.000", lengthS=1200.0)) == end


def test_file_time():
    assert labels.file_time(datetime(2026, 12, 11, 22, 41, 7).timestamp()) == datetime(2026, 12, 11, 22, 41, 7)
    assert labels.file_time(1e20) == datetime(1970, 1, 1)


# --- time labels ---

NOW = datetime(2026, 12, 12, 15, 30, 0)


@pytest.mark.parametrize("ago, label", [
    (timedelta(0), "1 sec ago"),
    (timedelta(seconds=-30), "1 sec ago"),  # a clock a little behind: never "0" or negative
    (timedelta(seconds=1), "1 sec ago"),
    (timedelta(seconds=5), "5 sec ago"),
    (timedelta(seconds=59), "59 sec ago"),
    (timedelta(seconds=59, milliseconds=999), "59 sec ago"),
    (timedelta(seconds=60), "1 min ago"),
    (timedelta(minutes=18), "18 min ago"),
    (timedelta(minutes=59, seconds=59), "59 min ago"),
    (timedelta(minutes=60), "1 hour ago"),
    (timedelta(hours=1, minutes=59), "1 hour ago"),
    (timedelta(hours=2), "2 hours ago"),
    (timedelta(hours=15, minutes=30), "15 hours ago"),  # just after midnight today
])
def test_time_label_today(ago, label):
    assert labels.time_label(NOW - ago, NOW) == label


def test_time_label_23_hours_the_same_day():
    now = datetime(2026, 12, 12, 23, 59, 30)
    assert labels.time_label(datetime(2026, 12, 12, 0, 0, 5), now) == "23 hours ago"


def test_time_label_just_after_midnight():
    now = datetime(2026, 12, 12, 0, 0, 30)
    assert labels.time_label(datetime(2026, 12, 12, 0, 0, 10), now) == "20 sec ago"
    assert labels.time_label(datetime(2026, 12, 11, 23, 59, 50), now) == "11:59 PM"  # yesterday: the clock time


@pytest.mark.parametrize("ended, label", [
    (datetime(2026, 12, 11, 23, 15), "11:15 PM"),
    (datetime(2026, 12, 11, 0, 0), "12:00 AM"),
    (datetime(2026, 12, 11, 0, 5), "12:05 AM"),
    (datetime(2026, 12, 11, 9, 7), "9:07 AM"),
    (datetime(2026, 12, 11, 11, 59), "11:59 AM"),
    (datetime(2026, 12, 11, 12, 0), "12:00 PM"),
    (datetime(2026, 12, 11, 12, 5), "12:05 PM"),
    (datetime(2026, 12, 11, 13, 0), "1:00 PM"),
    (datetime(2025, 12, 12, 15, 30), "3:30 PM"),  # last year
    (datetime(2026, 12, 13, 10, 0), "10:00 AM"),  # a later day (a clock set back)
])
def test_time_label_other_days(ended, label):
    assert labels.time_label(ended, NOW) == label


# --- day labels ---

@pytest.mark.parametrize("day, label", [
    (date(2026, 12, 12), "Today"),
    (date(2026, 12, 11), "Yesterday"),
    (date(2026, 12, 10), "Dec 10"),
    (date(2026, 12, 9), "Dec 9"),
    (date(2026, 1, 1), "Jan 1"),
    (date(2025, 12, 31), "Dec 31, 2025"),
    (date(2025, 12, 12), "Dec 12, 2025"),
])
def test_day_label(day, label):
    assert labels.day_label(day, NOW) == label


def test_day_label_on_new_year():
    now = datetime(2027, 1, 1, 0, 10)
    assert labels.day_label(date(2027, 1, 1), now) == "Today"
    assert labels.day_label(date(2026, 12, 31), now) == "Yesterday"
    assert labels.day_label(date(2026, 12, 30), now) == "Dec 30, 2026"
