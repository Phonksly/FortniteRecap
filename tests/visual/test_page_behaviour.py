"""How the page behaves: hover states, scrolling, re-rendering in place, calls to the Python bridge, no text
selection or context menu, and the bundled Geist font loaded from disk with no network request."""

from __future__ import annotations

import copy

import pytest

from pagekit import FIXTURES, differing_share, load_view, mean_luma

OBSERVE = """() => { window.__muts = []; window.__obs = new MutationObserver(m => window.__muts.push(...m.map(x =>
  x.type + ' ' + (x.target.className || x.target.nodeName))));
  window.__obs.observe(document.documentElement, {subtree: true, childList: true, attributes: true,
  characterData: true}); }"""


def opacity(win, selector):
    return float(win.style(selector, "opacity"))


# ---- Hover ----

def shown(win, selector):
    """Whether an element is drawn and not faded out."""
    return win.js("s => { const e = document.querySelector(s); const c = getComputedStyle(e);"
                  " return c.display !== 'none' && c.opacity === '1'; }", selector)


def test_player_row_hover_shows_copy_and_tracker_and_brightens(open_page):
    """Hover on a player: the copy button appears 6 px after the name, centred on its text, and the tracker button
    right after it; the pill stays at the row's right; nothing else moves; the row is 18% brighter, a hand cursor."""
    win = open_page("match_many")
    win.rest_mouse()
    row = ".row.eliminator.link"
    clip = win.box(row)
    clip = {"x": clip["x"], "y": clip["y"], "width": clip["width"], "height": clip["height"]}
    before = win.image(clip)
    name_before, badge_before = win.box(f"{row} .nm"), win.box(f"{row} .badge")
    assert not shown(win, f"{row} .act.copy") and not shown(win, f"{row} .act.go")
    assert win.style(row, "filter") == "none"
    win.page.hover(row)
    win.page.wait_for_timeout(250)
    win.shot("hover_player")
    assert shown(win, f"{row} .act.copy") and shown(win, f"{row} .act.go")
    assert win.style(row, "filter") == "brightness(1.18)"
    assert win.style(row, "cursor") == "pointer"
    after = win.image(clip)
    assert mean_luma(after) > mean_luma(before) * 1.08, "the row must look brighter on hover"
    copy, go, box = win.box(f"{row} .act.copy"), win.box(f"{row} .act.go"), win.box(row)
    name, badge = win.box(f"{row} .nm"), win.box(f"{row} .badge")
    assert name == name_before and badge == badge_before, "the buttons appear without moving the name or the pill"
    assert copy["x"] - name["right"] == 6, "the copy button sits 6 px after the name"
    assert abs((copy["y"] + copy["bottom"]) / 2 - (name["y"] + name["bottom"]) / 2) <= 0.5, "centred on the name"
    assert go["x"] == copy["right"], "the tracker sits right after the copy button"
    assert box["right"] - badge["right"] == 9, "the pill sits at the row's right (8 px padding, 1 px border)"
    assert copy["y"] == go["y"] and abs((copy["y"] - box["y"]) - (box["bottom"] - copy["bottom"])) <= 0.5
    assert go["right"] + 10 <= badge["x"], "name, copy, tracker, pill: none covers another"


def test_a_hovered_button_lights_up(open_page):
    """The button under the mouse gets a faint background and the text colour."""
    win = open_page("match_many")
    button = ".row.eliminator.link .act.copy"
    win.page.hover(".row.eliminator.link")
    win.page.wait_for_timeout(250)
    assert win.style(button, "background-color") == "rgba(0, 0, 0, 0)"
    win.page.hover(button)
    win.page.wait_for_timeout(250)
    win.shot("hover_copy")
    assert win.style(button, "background-color", "color", "cursor") == [
        "rgba(255, 255, 255, 0.08)", "rgb(250, 250, 250)", "pointer"]


@pytest.mark.parametrize("index", [0, 1])
def test_bot_row_has_no_hover_at_all(open_page, index):
    """A bot, with a name and without: no buttons, no brightness, no hand cursor, and the same picture with or
    without the mouse."""
    win = open_page("match_many")
    win.rest_mouse()
    row = f".row.bot >> nth={index}"
    clip = win.page.locator(row).bounding_box()
    before = win.image(clip)
    win.page.hover(row)
    win.page.wait_for_timeout(250)
    win.shot(f"hover_bot_{index}")
    css = ".row.bot:hover"
    assert win.js("s => document.querySelectorAll(s).length", css) == 1
    assert win.style(css, "filter") == "none"
    assert win.style(css, "cursor") == "default"
    assert win.js("s => [...document.querySelector(s).querySelectorAll('.act')]"
                  ".every(a => getComputedStyle(a).display === 'none')", css)
    assert differing_share(before, win.image(clip), threshold=0) == 0, "a bot row must not change on hover"


def test_bot_name_shows_bot_right_away(open_page):
    """A bot with a name shows "<name> (bot)" without a hover, in the muted bot grey; one without a name is "Bot"."""
    win = open_page("match_many")
    names = win.js("[...document.querySelectorAll('.row.bot .nm')].map(e => e.textContent)")
    assert names == ["Cpl. Frost (bot)", "Bot", "Cpl. Ember (bot)"]
    assert win.style(".row.bot .name", "color") == "rgb(115, 115, 115)"


def test_player_without_id_shows_only_copy_on_hover(open_page):
    """A named player without an Epic id: only the copy button, no brightness, no hand cursor on the row; nothing
    moves."""
    win = open_page("match_many")
    win.rest_mouse()
    row = ".row.copyable:not(.link)"
    before = [win.box(f"{row} {part}") for part in (".nm", ".act.copy", ".badge")]
    win.page.hover(row)
    win.page.wait_for_timeout(250)
    assert shown(win, f"{row} .act.copy")
    assert win.style(f"{row} .act.go", "display") == "none"
    assert [win.box(f"{row} {part}") for part in (".nm", ".act.copy", ".badge")] == before
    assert win.style(row, "filter") == "none"
    assert win.style(row, "cursor") == "default"


def test_unknown_player_with_an_id_shows_only_the_tracker(open_page):
    """A player with an id but no name ("Unknown player"): nothing to copy, the tracker button only."""
    win = open_page("match_many")
    row = ".row.unknown.link"
    win.page.hover(row)
    win.page.wait_for_timeout(250)
    assert win.style(f"{row} .act.copy", "display") == "none"
    assert shown(win, f"{row} .act.go")


def test_cut_player_names_get_a_tooltip(open_page):
    """After a hover, a cut player name has its full text as the tooltip (a bot's with "(bot)"); a whole one none."""
    win = open_page("long_names")
    names = win.js("""[...document.querySelectorAll('#left .row .nm')].map(e => {
        e.dispatchEvent(new MouseEvent('mouseenter'));
        return {cut: e.scrollWidth > e.clientWidth, text: e.textContent, title: e.getAttribute('title')}; })""")
    assert names and all(got["cut"] and got["title"] == got["text"] for got in names), names
    assert names[-1]["text"] == "Captain Of The Extremely Long Bot Names Of The Far North (bot)"
    win = open_page("match_one")
    win.page.hover("#left .row .nm")
    assert win.js("document.querySelector('#left .row .nm').getAttribute('title')") is None


def test_sidebar_item_hover(open_page):
    """Hover on a closed item: #FFFFFF0A background, hand cursor; the open item keeps its own background."""
    win = open_page("match_many")
    win.rest_mouse()
    item = ".it[data-kind=match]:not(.on)"
    assert win.style(item, "background-color") == "rgba(0, 0, 0, 0)"
    win.page.hover(item)
    win.page.wait_for_timeout(250)
    win.shot("hover_item")
    assert win.style(item, "background-color") == "rgba(255, 255, 255, 0.04)"
    assert win.style(item, "cursor") == "pointer"
    win.page.hover(".it.on")
    win.page.wait_for_timeout(250)
    assert win.style(".it.on", "background-color") == "rgba(255, 255, 255, 0.043)"


def test_skeleton_item_does_not_react(open_page):
    """A skeleton item is not clickable: no hover background, no hand cursor."""
    win = open_page("sidebar_many")
    item = ".it[data-kind=skeleton]"
    win.page.hover(item)
    win.page.wait_for_timeout(250)
    assert win.style(item, "background-color") == "rgba(0, 0, 0, 0)"
    assert win.style(item, "cursor") == "default"


# ---- Scrolling and rendering in place ----

def test_both_sides_scroll_by_themselves(open_page):
    """The player list and the sidebar each scroll on their own with the mouse wheel; the page itself does not."""
    view = load_view("match_many")
    view["sidebar"] = load_view("sidebar_many")["sidebar"]
    view["sidebar"][1]["open"] = True
    win = open_page(view, height=480)
    win.shot("scroll_min_height")
    sizes = win.js("['left', 'side'].map(i => { const e = document.getElementById(i);"
                   " return [e.scrollHeight, e.clientHeight]; })")
    assert all(full > shown for full, shown in sizes), "both lists must be longer than the window here"
    win.page.mouse.move(230, 300)
    win.page.mouse.wheel(0, 200)
    win.page.wait_for_timeout(300)
    assert win.js("document.getElementById('left').scrollTop") > 0
    assert win.js("document.getElementById('side').scrollTop") == 0
    win.page.mouse.move(600, 300)
    win.page.mouse.wheel(0, 300)
    win.page.wait_for_timeout(300)
    assert win.js("document.getElementById('side').scrollTop") > 0
    assert win.js("[document.scrollingElement.scrollTop, document.scrollingElement.scrollLeft]") == [0, 0]
    assert win.js("document.documentElement.scrollHeight") == 480


def test_thin_dark_scrollbar(open_page):
    """The lists scroll with a thin scrollbar (8 px) on a transparent track."""
    win = open_page("sidebar_many")
    widths = win.js("(() => { const e = document.getElementById('side'); return [e.offsetWidth - e.clientWidth"
                    " - parseFloat(getComputedStyle(e).borderLeftWidth)]; })()")
    assert widths == [8]


CONTENT_EDGES = """() => {
  const edges = s => [...document.querySelectorAll(s)].map(e => { const r = e.getBoundingClientRect();
    return [r.left, r.right]; });
  const bar = id => { const e = document.getElementById(id);
    return [e.scrollHeight > e.clientHeight, e.offsetWidth - e.clientWidth - e.clientLeft]; };
  return {left: bar('left'), side: bar('side'), rows: edges('#left .row'), labels: edges('#left .label'),
    names: edges('#left .row .name'), pills: edges('#left .badge:not([hidden])'), items: edges('#side .it'),
    tiles: edges('#side .it .tile'), texts: edges('#side .it .txt'), kills: edges('#side .it .k'),
    days: edges('#side .day').map(([l]) => l)};  // a day label is left-aligned text: only its start matters
}"""


def test_a_scrollbar_does_not_move_or_narrow_the_content(open_page):
    """With and without a scrollbar, on both sides, every row, pill, item and kills column keeps its place and width:
    the 8 px scrollbar sits in the right padding (rows 20-440 in the 460 px side, items 8 px from each edge of the
    272 px sidebar)."""
    view = load_view("match_many")
    view["sidebar"] = load_view("sidebar_many")["sidebar"]
    view["sidebar"][1]["open"] = True
    still = open_page(view, height=7000).js(CONTENT_EDGES)
    scrolling = open_page(view, height=480).js(CONTENT_EDGES)
    assert still["left"] == [False, 0] and still["side"] == [False, 0], "nothing may scroll at 7000 px"
    assert scrolling["left"] == [True, 8] and scrolling["side"] == [True, 8], "both sides scroll at 480 px"
    for key in ("rows", "labels", "names", "pills", "items", "tiles", "texts", "kills", "days"):
        assert still[key], key
        assert still[key] == scrolling[key], f"{key} moved or narrowed when the list scrolls"
    assert {tuple(edge) for edge in still["rows"]} == {(20, 440)}
    assert {tuple(edge) for edge in still["items"]} == {(469, 724)}
    assert len({tuple(edge) for edge in still["kills"]}) == 1


def test_same_view_twice_changes_nothing(open_page):
    """A second render with the same view does not touch the DOM, for every fixture."""
    for name in FIXTURES:
        win = open_page(name)
        win.js(OBSERVE)
        win.js("v => window.render(v)", load_view(name))
        win.page.wait_for_timeout(50)
        assert win.js("window.__muts") == [], name


def test_rerender_keeps_scroll_and_elements(open_page):
    """A new view with only one time label changed keeps both scroll positions, the row elements and their pictures,
    and changes one text node."""
    view = load_view("match_many")
    view["sidebar"] = load_view("sidebar_many")["sidebar"]
    view["sidebar"][1]["open"] = True
    win = open_page(view)
    win.js("document.getElementById('left').scrollTop = 40; document.getElementById('side').scrollTop = 500")
    scroll = win.js("[document.getElementById('left').scrollTop, document.getElementById('side').scrollTop]")
    assert scroll == [40, 500]
    win.js("window.__keep = [...document.querySelectorAll('.row, .it')]")
    win.js(OBSERVE)
    changed = copy.deepcopy(view)
    item = next(i for i in changed["sidebar"] if i["kind"] == "match" and not i["open"])
    item["time"] = item["time"] + " changed"
    win.js("v => window.render(v)", changed)
    win.settle()
    muts = win.js("window.__muts")
    assert len(muts) == 1 and muts[0].startswith("childList c"), muts
    assert win.js("[document.getElementById('left').scrollTop, document.getElementById('side').scrollTop]") == scroll
    assert win.js("window.__keep.every(e => e.isConnected)")


SIDE_MOVES = """() => { window.__moves = {added: 0, removed: 0};
  new MutationObserver(m => m.forEach(x => { window.__moves.added += x.addedNodes.length;
    window.__moves.removed += x.removedNodes.length; })).observe(document.getElementById('side'), {childList: true});
}"""


def test_a_replaced_or_removed_item_moves_no_other_item(open_page):
    """A skeleton that becomes its match, and an item that goes away, touch only that item: every other item stays in
    place, so the other skeletons keep their shimmer running and a hovered item keeps its hover."""
    view = load_view("sidebar_many")
    win = open_page(view)
    skeleton = view["sidebar"][1]
    assert skeleton["kind"] == "skeleton"
    hovered = next(i for i in view["sidebar"][10:] if i["kind"] == "match")
    win.page.hover(f".it[data-id='{hovered['id']}']")
    win.page.wait_for_timeout(250)
    win.js("window.__keep = [...document.querySelectorAll('#side > *')].filter((e, i) => i !== 1);"
           " window.__shimmer = document.querySelectorAll('#side .it[data-kind=skeleton]')[1]"
           ".getAnimations({subtree: true})")
    win.js(SIDE_MOVES)
    read = copy.deepcopy(view)
    read["sidebar"][1] = {"kind": "match", "id": skeleton["id"], "open": False, "tile": "place", "place": 7,
                          "name": "BR Solo", "time": "1 hour ago", "kills": 2}
    win.render(read)
    assert win.js("window.__moves") == {"added": 1, "removed": 1}
    assert win.js("window.__keep.every(e => e.isConnected)")
    assert win.js("window.__shimmer.every(a => document.getAnimations().includes(a))"), "the shimmer restarted"
    hover = f".it[data-id='{hovered['id']}']"
    assert win.style(hover, "background-color") == "rgba(255, 255, 255, 0.04)", "the hover was dropped"
    gone = copy.deepcopy(read)
    del gone["sidebar"][5]
    win.js("window.__moves = {added: 0, removed: 0}")
    win.render(gone)
    assert win.js("window.__moves") == {"added": 0, "removed": 1}
    assert win.style(hover, "background-color") == "rgba(255, 255, 255, 0.04)", "the hover was dropped"


def side_shows(win, selector):
    """Whether the sidebar item is wholly inside the sidebar's visible part."""
    return win.js("s => { const e = document.querySelector(s).getBoundingClientRect(),"
                  " v = document.getElementById('side').getBoundingClientRect();"
                  " return e.top >= v.top && e.bottom <= v.bottom; }", selector)


def test_a_new_match_comes_into_view_in_a_scrolled_sidebar(open_page):
    """The sidebar is scrolled down to an old match when a new one is read: its skeleton, and then the match that
    opens by itself, come into view (they name the match on the left). A click on an item in view scrolls nothing."""
    old = [i for i in load_view("sidebar_many")["sidebar"] if i["kind"] != "skeleton"]
    win = open_page({"left": {"kind": "start"}, "sidebar": old})
    win.js("document.getElementById('side').scrollTop = 1200")
    new_id = "UnsavedReplay-2026.12.12-23.30.00.replay"
    win.render({"left": {"kind": "reading"}, "sidebar": [old[0], {"kind": "skeleton", "id": new_id}] + old[1:]})
    assert side_shows(win, f".it[data-id='{new_id}']"), "the new match's skeleton is out of view"
    match = load_view("match_many")["left"]
    item = {"kind": "match", "id": new_id, "open": True, "tile": "place", "place": 3, "name": "BR Duo",
            "time": "5 sec ago", "kills": 4}
    win.render({"left": match, "sidebar": [old[0], item] + old[1:]})
    assert side_shows(win, ".it.on"), "the match that opened is out of view"
    win.js("document.getElementById('side').scrollTop = 900")
    clicked = win.js("(() => { const v = document.getElementById('side').getBoundingClientRect();"
                     " return [...document.querySelectorAll('#side .it')].find(e => {"
                     " const r = e.getBoundingClientRect(); return r.top > v.top + 100; }).dataset.id; })()")
    item["open"] = False
    sidebar = [dict(i, open=i.get("id") == clicked) if i["kind"] == "match" else i for i in [old[0], item] + old[1:]]
    win.render({"left": match, "sidebar": sidebar})
    assert win.js("document.getElementById('side').scrollTop") == 900


def test_opening_another_match_scrolls_the_list_to_the_top(open_page):
    """A new match in the player list starts at its top row."""
    view = load_view("match_many")
    win = open_page(view)
    win.js("document.getElementById('left').scrollTop = 300")
    other = copy.deepcopy(view)
    for item in other["sidebar"]:
        if item["kind"] == "match":
            item["open"] = item["tile"] == "win" and item["time"] == "11:15 PM"
    win.render(other)
    assert win.js("document.getElementById('left').scrollTop") == 0


def test_state_changes_redraw_the_left_side(open_page):
    """Going through the states in one page ends in the right drawing each time."""
    win = open_page("start")
    for name in ("playing", "reading", "match_many", "unreadable", "match_none", "match_one", "start"):
        win.render(name)
        assert win.js("document.getElementById('left').dataset.kind") == load_view(name)["left"]["kind"]
        assert win.js("document.querySelectorAll('#left > *').length") >= 1
    assert win.js("document.querySelectorAll('#left .row').length") == 0


# ---- The bridge ----

def test_page_says_ready_once(open_page):
    """With the bridge in place before the page loads, the page calls ready() exactly once."""
    win = open_page(bridge=True)
    win.js("window.dispatchEvent(new Event('pywebviewready'))")
    win.page.wait_for_timeout(50)
    assert win.calls() == [["ready"]]


def test_ready_waits_for_the_bridge(open_page):
    """Without the bridge the page waits; when pywebview announces it, ready() is called once."""
    win = open_page("start")
    win.js("window.__calls = []; window.pywebview = {api: {ready: () => window.__calls.push(['ready'])}};"
           " window.dispatchEvent(new Event('pywebviewready')); window.dispatchEvent(new Event('pywebviewready'))")
    assert win.calls() == [["ready"]]


def test_clicks_call_the_bridge(open_page):
    """A sidebar item calls toggle_match(id); a player row open_player(epicId), also from the name or the tracker
    button; a bot, a player without an id, a skeleton item and the day label call nothing."""
    view = load_view("match_many")
    win = open_page(view, bridge=True)
    item = next(i for i in view["sidebar"] if i["kind"] == "match" and i["tile"] == "creative")
    win.page.click(f".it[data-id='{item['id']}']")
    win.page.click(f".it[data-id='{item['id']}'] .txt .c")
    eliminator = view["left"]["eliminatedBy"][0]
    win.page.click(".row.eliminator >> nth=0")
    win.page.click(".row.eliminator >> nth=0 >> .nm")
    win.page.hover(".row.eliminator >> nth=0")
    win.page.click(".row.eliminator >> nth=0 >> .act.go")
    win.page.click(".row.bot >> nth=0")
    win.page.click(".row.bot >> nth=1")
    win.page.click(".row[data-kind=eliminated]:not(.link):not(.bot) .nm")
    win.page.click("#side .day >> nth=0")
    opened = ["open_player", eliminator["epicId"]]
    assert win.calls() == [["ready"], ["toggle_match", item["id"]], ["toggle_match", item["id"]], opened, opened,
                           opened]


def test_copy_copies_the_name_and_opens_nothing(open_page):
    """The copy button asks Python to copy the player's real name, and only that: the tracker does not open. A player
    without an id can be copied too."""
    view = load_view("match_many")
    win = open_page(view, bridge=True)
    win.page.hover(".row.eliminator >> nth=0")
    win.page.click(".row.eliminator >> nth=0 >> .act.copy")
    win.page.hover(".row.copyable:not(.link)")
    win.page.click(".row.copyable:not(.link) .act.copy")
    no_id = next(r for r in view["left"]["eliminated"] if not r["bot"] and not r["epicId"])
    assert win.calls() == [["ready"], ["copy_text", view["left"]["eliminatedBy"][0]["name"]],
                           ["copy_text", no_id["name"]]]


def test_a_copy_shows_a_check_for_a_moment(open_page):
    """After a copy the button shows a check for about a second, also when the mouse has left; then the copy icon."""
    win = open_page("match_many", bridge=True)
    row = ".row.eliminator.link"
    icons = ("s => [...document.querySelector(s).querySelectorAll('.act.copy svg')]"
             ".map(e => getComputedStyle(e).display !== 'none')")
    assert win.js(icons, row) == [True, False]
    win.page.hover(row)
    win.page.click(f"{row} .act.copy")
    win.page.wait_for_timeout(100)
    assert win.js(icons, row) == [False, True]
    win.shot("copied")
    win.rest_mouse()
    assert shown(win, f"{row} .act.copy"), "the check stays in view while it shows"
    win.page.wait_for_timeout(1000)
    assert win.js(icons, row) == [True, False]
    assert not shown(win, f"{row} .act.copy")


def test_a_failed_copy_shows_no_check(open_page):
    """When Python could not copy (another program holds the clipboard), the button stays as it is."""
    win = open_page("match_many", bridge=True)
    win.js("window.pywebview.api.copy_text = () => Promise.resolve(false)")
    win.page.hover(".row.eliminator.link")
    win.page.click(".row.eliminator.link .act.copy")
    win.page.wait_for_timeout(100)
    assert not win.js("document.querySelector('.row.eliminator.link').classList.contains('copied')")


def test_open_item_click_calls_toggle_too(open_page):
    """A click on the open item also calls toggle_match: Python closes it."""
    view = load_view("match_many")
    win = open_page(view, bridge=True)
    open_id = next(i["id"] for i in view["sidebar"] if i.get("open"))
    win.page.click(".it.on")
    assert win.calls()[-1] == ["toggle_match", open_id]


def test_the_item_of_the_match_being_played_calls_toggle(open_page):
    """A click on the item of the match being played calls toggle_match with its id, with another match open or not:
    Python closes the open match, or changes nothing."""
    view = load_view("playing")
    view["left"] = load_view("match_one")["left"]
    view["sidebar"][2]["open"] = True
    win = open_page(view, bridge=True)
    win.page.click(".it[data-kind=playing]")
    win.render("playing")
    win.page.click(".it[data-kind=playing] .txt .c")
    assert win.calls() == [["ready"], ["toggle_match", "playing"], ["toggle_match", "playing"]]


def test_skeletons_call_nothing(open_page):
    """Skeleton rows and skeleton items during a read call nothing."""
    view = load_view("reading")
    win = open_page(view, bridge=True)
    win.page.click(".row[data-kind=skeleton] >> nth=0")
    win.page.click(".it[data-kind=skeleton]")
    assert win.calls() == [["ready"]]


def test_unreadable_item_can_be_toggled(open_page):
    """An unreadable item opens and closes like a match."""
    view = load_view("unreadable")
    win = open_page(view, bridge=True)
    win.page.click(".it[data-tile=unreadable]")
    item = next(i for i in view["sidebar"] if i.get("tile") == "unreadable")
    assert win.calls()[-1] == ["toggle_match", item["id"]]


# ---- A window, not a web page ----

def test_text_cannot_be_selected(open_page):
    """Dragging over text, a triple click and select-all select nothing."""
    win = open_page("match_many")
    win.page.mouse.move(100, 60)
    win.page.mouse.down()
    win.page.mouse.move(700, 400, steps=5)
    win.page.mouse.up()
    win.page.click("#side .it .txt .nm", click_count=3)
    assert win.js("window.getSelection().toString()") == ""
    win.page.keyboard.press("Control+A")
    assert win.js("window.getSelection().toString()") == ""


def test_context_menu_is_prevented(open_page):
    """A right click anywhere is cancelled by the page."""
    win = open_page("match_many")
    for selector in ("#left .row", "#side .it", "#side .day", "body"):
        prevented = win.js("s => { const e = new MouseEvent('contextmenu', {bubbles: true, cancelable: true});"
                           " document.querySelector(s).dispatchEvent(e); return e.defaultPrevented; }", selector)
        assert prevented, selector


def test_zoom_keys_are_prevented(open_page):
    """Ctrl with + - 0 and Ctrl with the wheel do not zoom the page."""
    win = open_page("match_many")
    for key in ("+", "-", "=", "0"):
        prevented = win.js("k => { const e = new KeyboardEvent('keydown', {key: k, ctrlKey: true, bubbles: true,"
                           " cancelable: true}); document.dispatchEvent(e); return e.defaultPrevented; }", key)
        assert prevented, key
    prevented = win.js("(() => { const e = new WheelEvent('wheel', {deltaY: 100, ctrlKey: true, bubbles: true,"
                       " cancelable: true}); document.body.dispatchEvent(e); return e.defaultPrevented; })()")
    assert prevented


def test_pictures_cannot_be_dragged(open_page):
    """Skin pictures and icons cannot be dragged out of the window."""
    win = open_page("match_many")
    assert win.js("[...document.querySelectorAll('.skin img')].every(i => i.draggable === false)")
    prevented = win.js("(() => { const e = new DragEvent('dragstart', {bubbles: true, cancelable: true});"
                       " document.querySelector('.skin img').dispatchEvent(e); return e.defaultPrevented; })()")
    assert prevented


# ---- The font and the network ----

def test_geist_is_the_font_in_use(open_page):
    """Geist is loaded from the bundled file and is the font that really draws the names."""
    win = open_page("match_many")
    loaded = win.js("[...document.fonts].filter(f => f.family.replace(/\"/g, '') === 'Geist').map(f => f.status)")
    assert loaded and all(status == "loaded" for status in loaded)
    assert win.js("document.fonts.check('500 17px Geist')")
    assert any(url.startswith("file://") and url.endswith("/fortniterecap/ui/fonts/Geist-Variable.woff2")
               for url in win.requests), win.requests
    cdp = win.page.context.new_cdp_session(win.page)
    cdp.send("DOM.enable")
    cdp.send("CSS.enable")
    root = cdp.send("DOM.getDocument")["root"]["nodeId"]
    for selector in (".row.link .name .nm", "#side .it .txt .nm", "#side .it .k .pt", "#left .label", "#side .day"):
        node = cdp.send("DOM.querySelector", {"nodeId": root, "selector": selector})["nodeId"]
        fonts = cdp.send("CSS.getPlatformFontsForNode", {"nodeId": node})["fonts"]
        assert fonts and all(f["familyName"] == "Geist" and f["isCustomFont"] for f in fonts), (selector, fonts)


def test_no_request_leaves_the_page(open_page):
    """Every request of every fixture goes to a file on disk (the fixture also fails the test otherwise)."""
    for name in FIXTURES:
        win = open_page(name)
        win.page.wait_for_timeout(100)
        assert win.requests and all(url.startswith("file://") for url in win.requests), (name, win.requests)
