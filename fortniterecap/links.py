"""The Fortnite Tracker link of a player. The app only builds the URL; the default browser opens it."""

import re

_EPIC_ID = re.compile(r"[0-9A-Fa-f]{32}")


def tracker_url(epic_id: str | None) -> str | None:
    """Return the player's Fortnite Tracker page, or None unless the id is exactly 32 hex characters."""
    if not isinstance(epic_id, str) or not _EPIC_ID.fullmatch(epic_id):
        return None
    return f"https://fortnitetracker.com/profile/all/{epic_id}"
