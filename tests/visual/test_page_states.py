"""What the page draws for each view: the four states of the left side, the sidebar, the rarer parts (could not read,
no matches yet, no eliminations, unknown player, no picture), 0, 1 and many rows,
and long names. Every fixture is also saved as a screenshot."""

from __future__ import annotations

import pytest

from pagekit import FIXTURES, HEIGHT, load_view

DASH = "\N{EN DASH}"
VISIBLE_LABELS = "[...document.querySelectorAll('#left .label')].filter(e => e.offsetParent).map(e => e.textContent)"


@pytest.mark.parametrize("name", FIXTURES)
def test_every_fixture_draws_its_view(open_page, name):
    """The left side shows the view's kind and the sidebar shows every item in order with its texts."""
    view = load_view(name)
    win = open_page(name)
    win.rest_mouse()
    win.shot("state")
    assert win.js("document.body.classList.contains('ready')")
    assert win.js("document.getElementById('app').getBoundingClientRect().width") == 732
    assert win.js("document.getElementById('left').dataset.kind") == view["left"]["kind"]

    drawn = win.js("""[...document.getElementById('side').children].map(e => e.classList.contains('day')
        ? {kind: 'day', label: e.textContent}
        : e.classList.contains('nomatch') ? {kind: 'empty', text: e.textContent}
        : e.dataset.kind === 'skeleton' ? {kind: 'skeleton', id: e.dataset.id}
        : e.dataset.kind === 'playing' ? {kind: 'playing', id: e.dataset.id, loop: !!e.querySelector('.tile.loop img'),
           text: [...e.querySelectorAll('.txt span')].map(x => x.textContent), kills: !!e.querySelector('.k')}
        : {kind: 'match', id: e.dataset.id, open: e.classList.contains('on'), tile: e.dataset.tile,
           tileText: e.querySelector('.tile').textContent, hasMark: !!e.querySelector('.tile svg'),
           name: e.querySelector('.txt .nm').textContent, title: e.querySelector('.txt .nm').title,
           time: e.querySelector('.txt .c').textContent, kills: e.querySelector('.k .pt').textContent,
           killsWord: e.querySelector('.k .hd').textContent})""")
    if not view["sidebar"]:
        assert drawn == [{"kind": "empty", "text": "No matches yet"}]
        return
    assert len(drawn) == len(view["sidebar"])
    for item, got in zip(view["sidebar"], drawn):
        assert got["kind"] == item["kind"]
        if item["kind"] == "day":
            assert got["label"] == item["label"]
        elif item["kind"] == "skeleton":
            assert got["id"] == item["id"]
        elif item["kind"] == "playing":
            assert got["id"] == item["id"]
            assert got["loop"]
            assert got["text"] == ["Match in progress", "Return to the lobby to see it"]
            assert not got["kills"]
        else:
            assert got["id"] == item["id"]
            assert got["open"] == item["open"]
            assert got["tile"] == item["tile"]
            assert got["name"] == item["name"]
            assert got["title"] == "", "no tooltip before a hover (and only a cut name gets one)"
            assert got["time"] == item["time"]
            expected_tile = {"win": "#1", "place": f"#{item['place']}", "none": DASH, "unreadable": "?",
                             "creative": ""}[item["tile"]]
            assert got["tileText"] == expected_tile
            assert got["hasMark"] == (item["tile"] == "creative")
            if item["kills"] is None:
                assert (got["kills"], got["killsWord"]) == ("", "")
            else:
                assert got["kills"] == str(item["kills"])
                assert got["killsWord"] == ("kill" if item["kills"] == 1 else "kills")


def test_nothing_shows_before_the_first_render(open_page):
    """Before Python's first render only the dark background is visible."""
    win = open_page()
    assert win.style("#app", "visibility") == "hidden"
    assert win.style("html", "background-color") == "rgb(10, 10, 10)"
    assert not win.js("document.body.classList.contains('ready')")


def test_start_a_match(open_page):
    """Start a match: the play triangle in the tile, the title and three numbered steps."""
    win = open_page("start")
    assert win.js("document.querySelector('.msg .t').textContent") == "Start a match"
    assert win.js("document.querySelectorAll('.msg .ic svg polygon').length") == 1
    steps = win.js("[...document.querySelectorAll('.msg .li')].map(e => [e.querySelector('.n').textContent,"
                   " e.textContent.slice(e.querySelector('.n').textContent.length)])")
    assert steps == [["1", "Make sure replays are enabled"], ["2", "Return to the lobby after the match"],
                     ["3", "See your match stats here"]]


def test_match_in_progress(open_page):
    """Match in progress: the animated loop file, its picture filling the tile, and one line under the title."""
    win = open_page("playing")
    assert win.js("document.querySelector('.msg .t').textContent") == "Match in progress"
    assert win.js("document.querySelector('.msg .line').textContent") == "Return to the lobby to see your match stats"
    img = win.js("(() => { const i = document.querySelector('.msg .ic.loop img'), r = i.getBoundingClientRect();"
                 " return [i.src, i.naturalWidth, r.width, r.height]; })()")
    assert img[0].endswith("/fortniterecap/assets/match_in_progress.svg#svgView(viewBox(-6,-6,36,36))")
    assert img[1] > 0, "the loop picture did not load"
    assert img[2:] == [54, 54]


def test_the_match_being_played_has_its_own_item_on_top(open_page):
    """The sidebar's first item, under today's label: the same loop picture in its 38 px tile, "Match in progress" in
    the muted grey over a one-line hint, no kills; the open look and no hand cursor while "Match in progress" shows.
    Another match open: no open look, the hover look and a hand cursor."""
    win = open_page("playing")
    first = win.js("(() => { const e = document.querySelector('#side .it'), p = e.previousElementSibling;"
                   " return [e.dataset.kind, p.textContent, e.classList.contains('on')]; })()")
    assert first == ["playing", "Today", True]
    img = win.js("(() => { const i = document.querySelector('.it[data-kind=playing] .tile img'),"
                 " r = i.getBoundingClientRect(); return [i.src, i.naturalWidth, r.width, r.height]; })()")
    assert img[0] == win.js("document.querySelector('.msg .ic.loop img').src"), "one picture, one animation"
    assert img[1] > 0 and img[2:] == [38, 38]
    assert win.style(".it[data-kind=playing] .tile", "border-top-left-radius") == "9px"
    assert win.js("document.querySelectorAll('.it[data-kind=playing] .sk').length") == 0
    playing, match = ".it[data-kind=playing]", ".it[data-kind=match]"
    assert win.style(f"{playing} .txt .nm", "font-size", "font-weight", "color") == [
        *win.style(f"{match} .txt .nm", "font-size", "font-weight"), "rgb(163, 163, 163)"]
    assert win.style(f"{playing} .txt .c", "font-size", "color") == win.style(f"{match} .txt .c", "font-size", "color")
    assert win.box(f"{playing} .txt .nm")["x"] == win.box(f"{match} .txt .nm")["x"], "the texts line up with a match's"
    assert win.box(playing)["height"] == win.box(match)["height"]
    lines = win.js("s => [...document.querySelectorAll(s)].map(e => [e.getClientRects().length,"
                   " e.scrollWidth <= e.clientWidth])", f"{playing} .txt span")
    assert lines == [[1, True], [1, True]], "one line each, never cut"
    win.page.hover(playing)
    assert win.style(playing, "cursor") == "default"
    view = load_view("playing")
    view["left"] = load_view("match_one")["left"]
    view["sidebar"][2]["open"] = True
    win.render(view)
    win.rest_mouse()
    assert win.js("document.querySelector('.it[data-kind=playing]').classList.contains('on')") is False
    win.page.hover(playing)
    win.page.wait_for_timeout(250)
    assert win.style(playing, "cursor") == "pointer"
    assert win.style(playing, "background-color") == "rgba(255, 255, 255, 0.04)"


def test_loop_is_36_px_and_its_glow_fades_inside_the_tile(open_page):
    """The loop's line stays in the middle 36 px of the 54 px tile and fills most of it. Its glow and ripple are
    clipped by the tile, not by that 36 px box: across the tile's middle the blue has no step where the box ends
    (a 36 px picture cut it by 8 to 10 of 255 at 4x)."""
    win = open_page("playing", scale=4)
    tile = win.box(".msg .ic")
    image = win.image({"x": tile["x"], "y": tile["y"], "width": tile["width"], "height": tile["height"]})
    edges = (9 * 4, 45 * 4)  # the 36 px box sits 9 px inside the tile, at 4x
    line = [x for x in range(image.width) for y in range(0, image.height, 2) if max(image.getpixel((x, y))) > 120]
    assert edges[0] <= min(line) and max(line) < edges[1] and max(line) - min(line) > 120, (min(line), max(line))
    steps = [abs(image.getpixel((x, y))[2] - image.getpixel((x - 1, y))[2])
             for y in range(image.height // 2 - 40, image.height // 2 + 40) for x in edges]
    assert max(steps) <= 5, f"the glow is cut at the loop's box: a step of {max(steps)} in blue"


def test_reading(open_page):
    """Reading a replay: skeleton rows under both labels, and the skeleton item on top of the sidebar looks open."""
    win = open_page("reading")
    assert win.js("[...document.querySelectorAll('#left .label')].map(e => e.textContent)") == [
        "Eliminated you", "You eliminated"]
    assert win.js("document.querySelectorAll('.sec[data-section=eliminatedBy] .row[data-kind=skeleton]').length") == 1
    assert win.js("document.querySelectorAll('.sec[data-section=eliminated] .row[data-kind=skeleton]').length") == 3
    assert win.js("document.querySelectorAll('#left .row:not([data-kind=skeleton])').length") == 0
    first = win.js("(() => { const e = document.querySelector('#side .it'); return [e.dataset.kind,"
                   " e.classList.contains('on')]; })()")
    assert first == ["skeleton", True]


def test_reading_with_two_skeletons_opens_only_the_first(open_page):
    """Only the newest skeleton item (where the new match lands) gets the open look."""
    view = load_view("sidebar_many")
    view["left"] = {"kind": "reading"}
    win = open_page(view)
    flags = win.js("[...document.querySelectorAll('.it[data-kind=skeleton]')].map(e => e.classList.contains('on'))")
    assert flags[0] is True and not any(flags[1:])


def test_skeleton_items_are_plain_when_nothing_is_read(open_page):
    """Skeleton items of matches read in the background have no open look."""
    win = open_page("sidebar_many")
    assert win.js("document.querySelectorAll('.it[data-kind=skeleton]').length") == 2
    assert win.js("document.querySelectorAll('.it.on').length") == 0


def test_could_not_read_a_match(open_page):
    """The unreadable block: the alert sign, its title and line; its item has a muted "?" and no kills."""
    win = open_page("unreadable")
    assert win.js("document.querySelector('.msg .t').textContent") == "Couldn't read this match"
    assert win.js("document.querySelector('.msg .line').textContent") == (
        "The replay may be damaged or from a newer Fortnite version")
    assert win.js("document.querySelectorAll('.msg .ic svg path').length") == 3
    item = ".it[data-tile=unreadable]"
    assert win.js(f"document.querySelector('{item} .txt .nm').textContent") == "Unreadable match"
    assert win.js(f"document.querySelector('{item}').classList.contains('on')")
    assert win.style(f"{item} .tile", "color") == "rgb(115, 115, 115)"


@pytest.mark.parametrize("name", ["playing", "unreadable"])
def test_line_under_the_title_is_one_line(open_page, name):
    """The playing and the unreadable blocks have one line of text under the title, not wrapped."""
    win = open_page(name)
    lines = win.js("(() => { const r = document.createRange();"
                   " r.selectNodeContents(document.querySelector('.msg .line'));"
                   " return new Set([...r.getClientRects()].map(b => Math.round(b.top))).size; })()")
    assert lines == 1, f"the line under the title wraps over {lines} lines"


def test_steps_are_joined_by_a_thin_line(open_page):
    """The three step circles are joined by a 1 px vertical #FFFFFF1F line."""
    win = open_page("start")
    joins = win.js("[...document.querySelectorAll('.msg .li')].map(e => { const s = getComputedStyle(e, '::after');"
                   " return [s.content, s.width, s.backgroundColor]; })")
    assert joins[0][0] in ("none", "normal")
    assert joins[1:] == [['""', "1px", "rgba(255, 255, 255, 0.12)"]] * 2


def test_unreadable_block_sits_where_the_start_block_sits(open_page):
    """The three centred blocks put the tile and the title in the same place, so nothing jumps."""
    places = {}
    for name in ("start", "playing", "unreadable"):
        win = open_page(name)
        places[name] = (win.box(".msg .ic"), win.box(".msg .t"))
    assert places["start"] == places["playing"] == places["unreadable"]


def test_centred_block_starts_about_a_third_down(open_page):
    """The block is 270 px wide, centred in the 460 px list, its tile between a fifth and a third of the height."""
    win = open_page("start")
    block = win.box(".msg")
    assert block["width"] == 270
    assert abs(block["x"] + block["width"] / 2 - 230) <= 0.5
    tile = win.box(".msg .ic")
    assert abs(tile["x"] + tile["width"] / 2 - 230) <= 0.5
    assert HEIGHT * 0.2 <= tile["y"] <= HEIGHT / 3


def test_no_matches_yet(open_page):
    """An empty folder: one muted line at the top of the sidebar, 12 px #5E5E5E."""
    win = open_page("sidebar_empty")
    assert win.js("[...document.getElementById('side').children].map(e => e.textContent)") == ["No matches yet"]
    assert win.style(".nomatch", "font-size", "color") == ["12px", "rgb(94, 94, 94)"]
    assert win.box(".nomatch")["y"] < 20


def test_open_match_with_no_rows(open_page):
    """0 rows: one muted centred line, no section labels."""
    win = open_page("match_none")
    assert win.js("document.querySelector('.noelims').textContent") == "No eliminations in this match"
    assert win.style(".noelims", "display") != "none"
    assert win.style(".noelims", "font-size", "color", "text-align") == ["13px", "rgb(163, 163, 163)", "center"]
    assert win.js("[...document.querySelectorAll('#left .label')].filter(e => e.offsetParent).length") == 0
    assert win.js("document.querySelectorAll('#left .row').length") == 0


def test_open_match_with_one_row(open_page):
    """1 row: only its own section and label show; a section without rows shows no label."""
    view = load_view("match_one")
    win = open_page("match_one")
    labels = win.js(VISIBLE_LABELS)
    assert labels == ["You eliminated"]
    assert win.js("document.querySelectorAll('#left .row').length") == 1
    assert win.style(".noelims", "display") == "none"
    assert win.js("document.querySelector('.row .nm').textContent") == view["left"]["eliminated"][0]["name"]


def test_open_match_with_many_rows(open_page):
    """Many rows: "Eliminated you" on top, then "You eliminated", each in the view's order (newest first)."""
    view = load_view("match_many")
    win = open_page("match_many")
    labels = win.js(VISIBLE_LABELS)
    assert labels == ["Eliminated you", "You eliminated"]
    eliminators = win.js("[...document.querySelectorAll('.sec[data-section=eliminatedBy] .row')].map(r => r.dataset.kind)")
    eliminated_rows = win.js("[...document.querySelectorAll('.sec[data-section=eliminated] .row')].map(r => r.dataset.kind)")
    assert eliminators == ["eliminator"] * len(view["left"]["eliminatedBy"])
    assert eliminated_rows == ["eliminated"] * len(view["left"]["eliminated"])
    top_eliminators = win.box(".sec[data-section=eliminatedBy]")
    top_eliminated = win.box(".sec[data-section=eliminated]")
    assert top_eliminators["bottom"] < top_eliminated["y"]
    names = win.js("[...document.querySelectorAll('.sec[data-section=eliminated] .row .nm')].map(e => e.textContent)")
    expected = [(f"{r['name']} (bot)" if r["name"] else "Bot") if r["bot"] else (r["name"] or "Unknown player")
                for r in view["left"]["eliminated"]]
    assert names == expected


def test_rows_all_have_the_same_height(open_page):
    """All rows in a list are 53 px, whatever they hold (pill, bot, no picture, unknown player)."""
    win = open_page("match_many")
    heights = win.js("[...document.querySelectorAll('#left .row')].map(r => r.getBoundingClientRect().height)")
    assert set(heights) == {53}


def test_player_row_parts(open_page):
    """Pill only for anonymous players, "<name> (bot)" or "Bot" for bots, "Unknown player" in grey, a silhouette
    without a picture; the tracker for a player with an id, the copy button for a player with a name, neither for a
    bot."""
    view = load_view("match_many")
    win = open_page("match_many")
    rows = view["left"]["eliminatedBy"] + view["left"]["eliminated"]
    drawn = win.js("""[...document.querySelectorAll('#left .row')].map(r => ({
        name: r.querySelector('.nm').textContent, badge: r.querySelector('.badge').hidden ? null
          : r.querySelector('.badge').textContent,
        color: getComputedStyle(r.querySelector('.name')).color,
        pic: getComputedStyle(r.querySelector('.skin img')).display !== 'none',
        silhouette: getComputedStyle(r.querySelector('.skin .ph')).display !== 'none',
        link: r.classList.contains('link'), epic: r.dataset.epicId || null,
        copy: getComputedStyle(r.querySelector('.act.copy')).display !== 'none',
        go: getComputedStyle(r.querySelector('.act.go')).display !== 'none', copyName: r.dataset.name ?? null}))""")
    for row, got in zip(rows, drawn, strict=True):
        if row["bot"]:
            assert got["name"] == (f"{row['name']} (bot)" if row["name"] else "Bot")
            assert got["color"] == "rgb(115, 115, 115)"
            assert got["badge"] is None
        elif not row["name"]:
            assert got["name"] == "Unknown player"
            assert got["color"] == "rgb(138, 138, 138)"
        else:
            assert got["name"] == row["name"]
            assert got["color"] == "rgb(250, 250, 250)"
        if not row["bot"]:
            assert got["badge"] == row["anonymousLabel"]
        assert got["pic"] == bool(row["skinUrl"])
        assert got["silhouette"] == (not row["skinUrl"]), "a row without a picture must show the silhouette"
        clickable = not row["bot"] and bool(row["epicId"])
        assert got["link"] == clickable
        assert got["epic"] == (row["epicId"] if clickable else None)
        assert got["go"] == clickable
        copyable = not row["bot"] and bool(row["name"])
        assert got["copy"] == copyable
        assert got["copyName"] == (row["name"] if copyable else None)


def test_broken_picture_shows_the_silhouette(open_page):
    """A skin URL that does not load shows the placeholder, never a blank tile."""
    view = load_view("match_one")
    view["left"]["eliminated"][0]["skinUrl"] = "../../tests/fixtures/skins/missing.png"
    win = open_page(view)
    assert win.style(".row .skin .ph", "display") != "none"
    assert win.style(".row .skin img", "display") == "none"


def test_long_player_names_are_cut_and_the_pill_keeps_its_place(open_page):
    """A long name ends in an ellipsis inside its row and the copy and tracker buttons stay whole right after the cut
    name; the Anonymous pill stays whole at the row's right, clear of the buttons."""
    win = open_page("long_names")
    rows = win.js("""[...document.querySelectorAll('#left .row')].map(r => {
        const nm = r.querySelector('.nm'), b = r.querySelector('.badge');
        const c = r.querySelector('.act.copy'), cb = c.getBoundingClientRect();
        const g = r.querySelector('.act.go'), gb = g.getBoundingClientRect();
        const rb = r.getBoundingClientRect(), nb = nm.getBoundingClientRect(), bb = b.getBoundingClientRect();
        return {cut: nm.scrollWidth > nm.clientWidth, overflow: getComputedStyle(nm).textOverflow,
          nameRight: nb.right, rowRight: rb.right, pill: !b.hidden, pillLeft: bb.left, pillRight: bb.right,
          pillWhole: b.scrollWidth <= b.clientWidth + 1,
          copy: getComputedStyle(c).display !== 'none', copyLeft: cb.left, copyRight: cb.right, copyWidth: cb.width,
          go: getComputedStyle(g).display !== 'none', goLeft: gb.left, goRight: gb.right, goWidth: gb.width}; })""")
    assert all(r["cut"] for r in rows), "every long name (a bot's too) must be cut"
    assert any(r["copy"] and r["go"] and r["pill"] for r in rows)
    for r in rows:
        assert r["overflow"] == "ellipsis"
        end = r["nameRight"]
        if r["copy"]:
            assert r["copyWidth"] == 24 and r["copyLeft"] - end == 6, "the copy button stays whole after the name"
            end = r["copyRight"]
        if r["go"]:
            assert r["goWidth"] == 24 and r["goLeft"] - end == (0 if r["copy"] else 6), "the tracker stays whole"
            end = r["goRight"]
        assert end <= r["rowRight"] - 9
        if r["pill"]:
            assert r["pillWhole"]
            assert end <= r["pillLeft"] - 10
            assert r["rowRight"] - r["pillRight"] == 9, "the pill sits at the row's right"


def test_pill_sits_in_the_same_place_in_every_row(open_page):
    """The Anonymous pill's right edge is the same in every row, so names never shift."""
    win = open_page("match_many")
    rights = win.js("[...document.querySelectorAll('.row .badge')].filter(b => !b.hidden)"
                    ".map(b => b.getBoundingClientRect().right)")
    assert len(rights) >= 3
    assert len(set(rights)) == 1


def test_long_match_names_are_cut_with_a_tooltip(open_page):
    """A long match name ends in an ellipsis and its full text is the tooltip on hover; kills keep their column."""
    win = open_page("long_names")
    long_name = "The Ultimate Mega Box Fight Practice Map For Everyone"
    index = win.js("n => [...document.querySelectorAll('.it .txt .nm')].findIndex(x => x.textContent === n)", long_name)
    assert index >= 0
    win.page.hover(f".it .txt .nm >> nth={index}")
    got = win.js("""i => { const e = document.querySelectorAll('.it .txt .nm')[i];
        return [e.title, e.scrollWidth > e.clientWidth, getComputedStyle(e).textOverflow]; }""", index)
    assert got == [long_name, True, "ellipsis"]
    columns = win.js("[...document.querySelectorAll('.it[data-kind=match] .k')].map(k => {"
                     " const r = k.getBoundingClientRect(); return [r.left, r.right]; })")
    assert len(set(map(tuple, columns))) == 1, "the kills must sit in the same place in every item"
    tile = win.js("[...document.querySelectorAll('.it .tile')].find(t => t.textContent === '#100').scrollWidth")
    assert tile <= 38, "a three-digit place must fit in the tile"
    kills = win.js("(() => { const p = [...document.querySelectorAll('.it .k .pt')].find(e => e.textContent === '112');"
                   " return [p.getBoundingClientRect().width, p.parentNode.getBoundingClientRect().width]; })()")
    assert kills[0] <= kills[1], "a three-digit kill count must fit in the kills column"


@pytest.mark.parametrize("name", ["long_names", "sidebar_many", "match_many"])
def test_only_cut_match_names_get_a_tooltip(open_page, name):
    """After a hover, a cut name has its full text as the tooltip and a whole name has no tooltip at all."""
    win = open_page(name)
    names = win.js("""[...document.querySelectorAll('.it .txt .nm')].map(e => {
        e.dispatchEvent(new MouseEvent('mouseenter'));
        return {cut: e.scrollWidth > e.clientWidth, text: e.textContent, title: e.getAttribute('title')}; })""")
    assert names
    for got in names:
        assert got["title"] == (got["text"] if got["cut"] else None), got
    if name == "long_names":
        assert any(got["cut"] for got in names) and not all(got["cut"] for got in names)


def test_a_renamed_item_drops_its_old_tooltip(open_page):
    """When an item's name changes, the tooltip of the old name does not stay."""
    view = load_view("long_names")
    win = open_page(view)
    long_name = "The Ultimate Mega Box Fight Practice Map For Everyone"
    item = next(i for i in view["sidebar"] if i.get("name") == long_name)
    selector = f".it[data-id='{item['id']}'] .txt .nm"
    win.page.hover(selector)
    assert win.js(f"document.querySelector(\"{selector}\").title") == long_name
    item["name"] = "Box Fights"
    win.render(view)
    assert win.js(f"document.querySelector(\"{selector}\").getAttribute('title')") is None


def test_creative_mark_in_the_tile(open_page):
    """A Creative item shows the 18 px Creative mark in #A3A3A3 instead of a place."""
    win = open_page("match_many")
    assert win.box(".it[data-tile=creative] .tile svg")["width"] == 18
    assert win.style(".it[data-tile=creative] .tile", "color") == "rgb(163, 163, 163)"
    assert win.js("document.querySelector('.it[data-tile=creative] .tile').textContent") == ""


def test_match_without_a_place_shows_a_muted_dash(open_page):
    """tile "none": a muted dash, not a number."""
    win = open_page("sidebar_many")
    assert win.js("document.querySelector('.it[data-tile=none] .tile').textContent") == DASH
    assert win.style(".it[data-tile=none] .tile", "color") == "rgb(115, 115, 115)"


# ---- The author's line ----

CREDIT = """() => {
  const left = document.getElementById('left'), credit = left.querySelector('.credit');
  const l = left.getBoundingClientRect(), c = credit.getBoundingClientRect();
  const text = document.createRange();
  text.selectNodeContents(credit);
  const parts = [...left.children].filter(e => e !== credit && !e.hidden);
  const above = Math.max(...parts.map(e => e.getBoundingClientRect().bottom));
  return {count: left.querySelectorAll('.credit').length, last: left.lastElementChild === credit,
    text: credit.textContent, x: text.getBoundingClientRect().left - l.left,
    padBelow: getComputedStyle(credit).paddingBottom, gapBelow: l.top + left.clientHeight - c.bottom,
    gapAbove: c.top - above, scrolls: left.scrollHeight > left.clientHeight};
}"""
SHORT = ["start", "playing", "reading", "unreadable", "match_none", "match_one"]


@pytest.mark.parametrize("name", SHORT)
def test_the_credit_sits_at_the_bottom_of_a_short_left_side(open_page, name):
    """Every state of the left side ends with "Made by DimChig", 12 px from the left and 10 px above
    the bottom; it makes nothing scroll."""
    win = open_page(name)
    got = win.js(CREDIT)
    assert got["count"] == 1 and got["last"] and got["text"] == "Made by DimChig"
    assert got["x"] == 12
    assert got["gapBelow"] == 0 and got["padBelow"] == "10px"
    assert got["gapAbove"] > 0
    assert not got["scrolls"]


def test_the_credit_follows_the_last_row_of_a_long_list(open_page):
    """With more rows than the side holds, the line comes after the last row and shows when the list is scrolled to
    its end."""
    win = open_page("match_many", height=480)
    got = win.js(CREDIT)
    assert got["scrolls"] and got["last"]
    assert got["gapAbove"] >= 0, "below the list's end"
    assert got["gapBelow"] < 0, "out of sight before scrolling"
    win.js("document.getElementById('left').scrollTop = 1e6")
    got = win.js(CREDIT)
    assert got["gapBelow"] == 0


def test_the_credit_is_low_key_and_moves_nothing(open_page):
    """11 px in the faint grey, no clicks, no selection; the centred blocks are where they would be without it."""
    win = open_page("start")
    assert win.style("#left .credit", "font-size", "color", "opacity", "pointer-events", "user-select") == [
        "11px", "rgb(94, 94, 94)", "0.5", "none", "none"]
    for name in ("start", "playing", "unreadable", "match_none"):
        win.render(name)
        selector = ".noelims" if name == "match_none" else ".msg"
        with_credit = win.box(selector)
        win.js("document.querySelector('#left .credit').style.display = 'none'")
        assert win.box(selector) == with_credit, name
        win.js("document.querySelector('#left .credit').style.display = ''")
    win.render("match_many")
    rows = win.js("[...document.querySelectorAll('#left .row')].map(r => r.getBoundingClientRect().top)")
    win.js("document.querySelector('#left .credit').style.display = 'none'")
    assert win.js("[...document.querySelectorAll('#left .row')].map(r => r.getBoundingClientRect().top)") == rows
