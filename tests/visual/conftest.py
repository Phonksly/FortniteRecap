"""Registers the visual tests' fixtures (headless Edge, the page, the screenshots folder) from pagekit.py."""

from pagekit import browser, open_page, shots_dir  # noqa: F401  (pytest finds fixtures by name)
