"""
The texts the window shows for a match: its name, its kill count, the time it ended and the day labels of the
sidebar. Pure functions: the clock is always a parameter, so the labels can be tested at any moment. The cache
keeps matches as data; these texts are made each time the view is drawn, so a change of wording needs no new read.
"""
from __future__ import annotations

import unicodedata
from datetime import date, datetime, timedelta
from typing import Optional

# Symbols and emoji, and the invisible characters that join or style them. Symbols below U+2000 stay: they are
# ordinary text (^ ` ° © ®), and every emoji lies above.
_SYMBOL_CATEGORIES = ("So", "Sk")
_INVISIBLE_CATEGORIES = ("Cs", "Co", "Cn", "Cf")
_FIRST_EMOJI_BLOCK = 0x2000
_EMOJI_MARKS = {chr(c) for c in range(0xFE00, 0xFE10)} | {"⃣"}  # variation selectors, the keycap

# Month names written out here, so the PC's locale cannot change them.
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

_MODE_WORDS = {"Battle Royale": "BR"}


def plain_title(name: str) -> str:
    """A Creative island's title without its emoji: "Rapid Zero Build 2v2 🎯" -> "Rapid Zero Build 2v2". Letters of
    any language, digits, punctuation and the symbols of plain text ("360° Box Fights") stay."""
    return " ".join("".join(ch for ch in name if not _is_emoji_part(ch)).split())


def _is_emoji_part(ch: str) -> bool:
    """An emoji or symbol from U+2000 on, or an invisible character that joins or styles one."""
    category = unicodedata.category(ch)
    if category in _SYMBOL_CATEGORIES:
        return ord(ch) >= _FIRST_EMOJI_BLOCK
    return category in _INVISIBLE_CATEGORIES or ch in _EMOJI_MARKS


def match_name(match: dict) -> str:
    """The match's name in the sidebar. An island title (without emoji) wins: "Rapid Zero Build 2v2". Creative
    without a usable title: "Creative". Otherwise the parts that apply, in this order: "Tournament", "Ranked", the
    mode ("BR" for Battle Royale, else the mode's own name), "ZB" for Zero Build, the team size, "FP" for first
    person: "Ranked Reload ZB Duo", "Tournament BR Squad", "BR ZB Duo FP"."""
    island = plain_title(match.get("islandTitle") or "")
    if island:
        return island
    mode = match.get("mode") or ""
    if mode == "Creative":
        return "Creative"
    parts = []
    if match.get("tournament"):
        parts.append("Tournament")
    if match.get("ranked"):
        parts.append("Ranked")
    parts.append(_MODE_WORDS.get(mode, mode) or "Match")
    if match.get("zeroBuild"):
        parts.append("ZB")
    if match.get("teamSize"):
        parts.append(match["teamSize"])
    if match.get("firstPerson"):
        parts.append("FP")
    return " ".join(parts)


def match_kills(match: dict) -> int:
    """The kills shown for a match: the higher of the game's own count and the length of the "You eliminated" list.

    Each number can be too low. The game writes its count when the match ends, and in Reload the last eliminations
    can come after it. The list can miss eliminations that the replay does not hold (a team wiped out far away).
    A replay without the game's count shows the length of the list."""
    listed = len(match.get("eliminated") or ())
    game_kills = match.get("gameKills")
    return listed if game_kills is None else max(game_kills, listed)


def start_time(start_local: Optional[str]) -> Optional[datetime]:
    """The replay header's start ("2026-10-26T19:07:12.345", the PC's wall clock when the match started) as a
    local datetime without a timezone. None when the header has none or it is not a time. The parser gives no zone;
    a saved start with one is turned into local time, since the window compares it with the local clock."""
    if not isinstance(start_local, str):
        return None
    try:
        start = datetime.fromisoformat(start_local)
        return start if start.tzinfo is None else start.astimezone().replace(tzinfo=None)
    except (ValueError, OverflowError, OSError):
        return None


def match_end(match: dict) -> Optional[datetime]:
    """When the match ended (its start plus its length), in local time; None without a start time. The length is
    added in real seconds, so a match across a change of clock (daylight saving) ends at the right wall time. The
    hour that repeats when the clock goes back stays ambiguous: the header gives no zone."""
    start = start_time(match.get("startLocal"))
    if start is None:
        return None
    try:
        return datetime.fromtimestamp(start.timestamp() + (match.get("lengthS") or 0.0))
    except (OverflowError, OSError, ValueError):
        return None


def file_time(mtime: float) -> datetime:
    """A file's modified time (seconds since 1970) in local time; the start of 1970 when it is out of range."""
    try:
        return datetime.fromtimestamp(mtime)
    except (OverflowError, OSError, ValueError):
        return datetime(1970, 1, 1)


def clock_label(moment: datetime) -> str:
    """The clock time, "11:15 PM": no leading zero, AM and PM made here so the PC's locale cannot change them."""
    hour = moment.hour % 12 or 12
    return f"{hour}:{moment.minute:02d} {'AM' if moment.hour < 12 else 'PM'}"


def time_label(ended: datetime, now: datetime) -> str:
    """When a match ended, as the sidebar shows it. The same day as ``now``: "5 sec ago" (at least 1), "18 min ago",
    "1 hour ago", "2 hours ago". Another day: the clock time, "11:15 PM"."""
    if ended.date() != now.date():
        return clock_label(ended)
    seconds = int(now.timestamp() - ended.timestamp())  # timestamp() reads both as local time, so a DST change counts
    if seconds < 60:
        return f"{max(seconds, 1)} sec ago"
    if seconds < 3600:
        return f"{seconds // 60} min ago"
    hours = seconds // 3600
    return "1 hour ago" if hours == 1 else f"{hours} hours ago"


def day_label(day: date, now: datetime) -> str:
    """The label over a day's matches: "Today", "Yesterday", else "Dec 9"; "Dec 9, 2025" in another year."""
    today = now.date()
    if day == today:
        return "Today"
    if day == today - timedelta(days=1):
        return "Yesterday"
    label = f"{_MONTHS[day.month - 1]} {day.day}"
    return label if day.year == today.year else f"{label}, {day.year}"
