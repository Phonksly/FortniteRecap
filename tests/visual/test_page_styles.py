"""The page's sizes and colours, read from its computed styles."""

from __future__ import annotations

import re

import pytest

from pagekit import ROOT

WHITE_8 = "rgba(255, 255, 255, 0.08)"     # #FFFFFF14, the hairline
FAFAFA = "rgb(250, 250, 250)"
A3A3A3 = "rgb(163, 163, 163)"


@pytest.fixture
def many(open_page):
    """The page with many rows and a full sidebar, the mouse at rest."""
    win = open_page("match_many")
    win.rest_mouse()
    return win


def test_window_layout(many):
    """Player list 460 px on #0A0A0A, sidebar 272 px on #0F0F0F, a #FFFFFF14 hairline between them."""
    assert many.box("#left")["width"] == 460
    assert many.box("#side")["width"] == 272
    assert many.box("#side")["x"] == 460
    assert many.style("#left", "background-color") == "rgb(10, 10, 10)"
    assert many.style("#side", "background-color", "border-left-width", "border-left-style", "border-left-color") == [
        "rgb(15, 15, 15)", "1px", "solid", WHITE_8]
    assert many.style("body", "font-family").startswith("Geist")


def test_player_row(many):
    """Row: 53 px, radius 12, 1 px #FFFFFF14 border, the #1A1A1A -> #151515 gradient, 5 px apart; the section label
    9 px above its first row."""
    s = many.style(".row[data-kind=eliminated]","height", "border-top-left-radius", "border-bottom-right-radius",
                   "border-top-width", "border-top-color", "background-image", "background-origin")
    assert s[:5] == ["53px", "12px", "12px", "1px", WHITE_8]
    assert s[5] == "linear-gradient(rgb(26, 26, 26) 0%, rgb(21, 21, 21) 100%)"
    assert s[6] == "border-box"
    gaps = many.js("[...document.querySelectorAll('.sec[data-section=eliminated] .row')].slice(1).map(r =>"
                   " r.getBoundingClientRect().top - r.previousElementSibling.getBoundingClientRect().bottom)")
    assert set(gaps) == {5}
    label = many.box(".sec[data-section=eliminated] .label")
    assert many.box(".sec[data-section=eliminated] .row")["y"] - label["bottom"] == 9


def test_skin_tile(many):
    """Skin tile: 39 x 39, radius 9, the #303030 -> #1F1F1F gradient at 145 degrees."""
    s = many.style(".row[data-kind=eliminated] .skin", "width", "height", "border-top-left-radius", "background-image")
    assert s[:3] == ["39px", "39px", "9px"]
    assert s[3] == "linear-gradient(145deg, rgb(48, 48, 48), rgb(31, 31, 31))"
    tile = many.box(".row[data-kind=eliminated] .skin")
    row = many.box(".row[data-kind=eliminated]")
    assert abs((tile["y"] - row["y"]) - (row["bottom"] - tile["bottom"])) <= 0.5, "the tile is centred in the row"
    pictures = many.js("[...document.querySelectorAll('.skin.has-pic img')].map(i => { const r ="
                       " i.getBoundingClientRect(); return [r.width, r.height, getComputedStyle(i).objectFit]; })")
    assert pictures and all(p == [39, 39, "cover"] for p in pictures), "pictures fill the tile, never stretched"


def test_player_name(many):
    """Name: 13 px, weight 500, #FAFAFA; 10 px after the picture."""
    assert many.style(".row.link .name", "font-size", "font-weight", "color") == ["13px", "500", FAFAFA]
    assert many.box(".row.link .name")["x"] - many.box(".row.link .skin")["right"] == 10


def test_player_name_matches_the_sidebar_match_name(many):
    """A player's name has the font size and weight of a match name in the sidebar."""
    player = many.style(".row.link .nm", "font-size", "font-weight")
    match = many.style(".it[data-kind=match] .txt .nm", "font-size", "font-weight")
    assert player == match


def test_eliminator_row(many):
    """Eliminated you: the red fade from the border box at 8% on the left, a 12% red tint on the skin tile."""
    bg = many.style(".row.eliminator", "background-image")
    assert bg.startswith("linear-gradient(90deg, rgba(239, 68, 68, 0.08) 0%")
    stops = re.findall(r"rgba\(239, 68, 68, ([\d.]+)\) ([\d.]+)%", bg)
    assert len(stops) >= 8 and stops[-1] == ("0", "100")
    for alpha, at in stops:
        x = float(at) / 100
        assert abs(float(alpha) - 0.08 * (1 - x) ** 2) <= 0.004, f"fade stop {alpha} at {at}%"
    assert bg.endswith("linear-gradient(rgb(26, 26, 26) 0%, rgb(21, 21, 21) 100%)")
    assert many.style(".row.eliminator", "background-origin").startswith("border-box")
    assert many.style(".row.eliminator", "background-repeat").startswith("no-repeat")
    skin = many.style(".row.eliminator .skin", "background-image")
    assert skin.startswith("linear-gradient(rgba(239, 68, 68, 0.12), rgba(239, 68, 68, 0.12))")
    assert many.style(".row.eliminator .name", "color") == FAFAFA, "a coloured row keeps its text colours"


def test_section_labels(many):
    """Section labels: 12 px, #A3A3A3."""
    assert many.style("#left .label", "font-size", "color") == ["12px", A3A3A3]


def test_anonymous_pill(many):
    """The Anonymous pill: 11 px, neutral (no colour)."""
    font, color = many.style(".row .badge:not([hidden])", "font-size", "color")
    assert font == "11px"
    red, green, blue = (int(v) for v in color[4:-1].split(","))
    assert red == green == blue


def test_bot_row(many):
    """Bot: its name in #737373, the skin grey and faded (grayscale, 55%), no hand cursor."""
    assert many.style(".row.bot .name", "color") == "rgb(115, 115, 115)"
    assert many.style(".row.bot .skin img", "filter", "opacity") == ["grayscale(1)", "0.55"]
    assert many.style(".row.bot", "cursor") == "default"
    assert many.style(".row.link", "cursor") == "pointer"


def test_hover_fades_take_100_ms(many):
    """Every hover change fades over 100 ms: the row, its buttons and the sidebar item."""
    for selector in (".row.link", ".row.link .act.go", ".row.link .act.copy", ".it[data-kind=match]"):
        assert set(many.style(selector, "transition-duration").split(", ")) == {"0.1s"}, selector


def test_row_buttons(many):
    """The copy and tracker buttons: 24 x 24, radius 7, #A3A3A3, 14 px Lucide icons; copy 6 px after the name, the
    tracker right after copy."""
    for button in (".row.link .act.copy", ".row.link .act.go"):
        assert many.style(button, "width", "height", "border-top-left-radius", "color") == [
            "24px", "24px", "7px", A3A3A3], button
    assert many.box(".row.link .act.copy")["x"] - many.box(".row.link .nm")["right"] == 6
    assert many.box(".row.link.copyable .act.go")["x"] == many.box(".row.link.copyable .act.copy")["right"]
    assert many.box(".row.link .act.copy svg")["width"] == 14


def test_sidebar_item(many):
    """Item: tile 38 x 38 with radius 9, the name over the time 5 px apart, the kills on the right."""
    assert many.style(".it .tile", "width", "height", "border-top-left-radius") == ["38px", "38px", "9px"]
    name = many.box(".it[data-kind=match] .txt .nm")
    time = many.box(".it[data-kind=match] .txt .c")
    assert round(time["y"] - name["bottom"], 1) == 5
    assert many.box(".it[data-kind=match] .k")["x"] > time["right"]


def test_sidebar_text_levels(many):
    """Brightness steps: place and name #FAFAFA; kills 15 px 500 #8F8F8F; time and "kills" #5E5E5E;
    day labels 12 px #737373. The name keeps its colour when the match is open."""
    assert many.style(".it:not(.on)[data-tile=place] .tile", "color") == FAFAFA
    assert many.style(".it:not(.on) .txt .nm", "color") == FAFAFA
    assert many.style(".it.on .txt .nm", "color") == FAFAFA
    assert many.style(".it .k .pt", "font-size", "font-weight", "color") == ["15px", "500", "rgb(143, 143, 143)"]
    assert many.style(".it .txt .c", "color") == "rgb(94, 94, 94)"
    assert many.style(".it .k .hd", "color") == "rgb(94, 94, 94)"
    assert many.style("#side .day", "font-size", "color") == ["12px", "rgb(115, 115, 115)"]


def test_win_is_gold(many):
    """A win: a dark gold tile with a gold #1 (#FCD34D); the rest of the item is unchanged."""
    color, bg = many.style(".it[data-tile=win] .tile", "color", "background-image")
    assert color == "rgb(252, 211, 77)"
    assert bg != many.style(".it:not(.on)[data-tile=place] .tile", "background-image")
    assert many.style(".it[data-tile=win] .txt .nm", "color") == FAFAFA
    assert many.style(".it[data-tile=win] .k .pt", "color") == "rgb(143, 143, 143)"


def test_open_item(many):
    """Open match: a faint #FFFFFF0B background and a lighter tile with a thin ring."""
    assert many.style(".it.on", "background-color") == "rgba(255, 255, 255, 0.043)"
    closed = many.style(".it:not(.on)[data-tile=place] .tile", "background-image")
    opened, ring = many.style(".it.on .tile", "background-image", "box-shadow")
    assert opened != closed
    assert "0px 0px 0px 1px" in ring


def test_centred_blocks(open_page):
    """The icon tile 54 x 54 with radius 14, the title 17 px 500 #FAFAFA, step circles 22 px with a #FFFFFF24 ring,
    step text and the playing line 13 px #A3A3A3."""
    win = open_page("start")
    assert win.style(".msg .ic", "width", "height", "border-top-left-radius") == ["54px", "54px", "14px"]
    assert win.style(".msg .ic", "background-image") == "linear-gradient(145deg, rgb(48, 48, 48), rgb(31, 31, 31))"
    assert win.style(".msg .t", "font-size", "font-weight", "color") == ["17px", "500", FAFAFA]
    assert win.style(".msg .n", "width", "height", "border-top-color") == ["22px", "22px", "rgba(255, 255, 255, 0.14)"]
    assert win.style(".msg .li", "font-size", "color") == ["13px", A3A3A3]
    win = open_page("playing")
    assert win.style(".msg .line", "font-size", "color") == ["13px", A3A3A3]


def test_colours_are_css_variables():
    """Every colour of the page is a variable in :root."""
    css = (ROOT / "fortniterecap" / "ui" / "app.css").read_text(encoding="utf-8")
    root = re.search(r":root\s*\{[^}]*\}", css)
    assert root, "app.css has no :root block"
    outside = css[:root.start()] + css[root.end():]
    outside += (ROOT / "fortniterecap" / "ui" / "app.js").read_text(encoding="utf-8")
    literals = re.findall(r"#[0-9A-Fa-f]{3,8}\b|\b(?:rgba?|hsla?)\(", outside)
    assert literals == [], f"colours outside the :root variables: {literals}"


def test_text_cannot_be_selected(many):
    """The page is a window, not a document: user-select is none."""
    assert many.style("body", "user-select") == "none"
