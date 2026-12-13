"""Fortnite replay parser.

parser.parse_replay reads one finished replay into the facts the app shows (mode, playlist, place, eliminations and
the players in them); parser.peek_header reads only the plain file header. replay_file reads the container (file
header, chunk list, decryption, decompression, events); netstream walks the demo frames for the player states,
their names and the game state; aes_cng decrypts through Windows CNG and ooz (the pyooz package) decompresses. Only
finished replays are decoded (peek_header(path)["isLive"] is the cheap check).
"""

from fortniterecap.replay_parser.parser import PARSER_VERSION, parse_replay, peek_header
from fortniterecap.replay_parser.replay_file import ReplayParseError

__all__ = ["PARSER_VERSION", "ReplayParseError", "parse_replay", "peek_header"]
