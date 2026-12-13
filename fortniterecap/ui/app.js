// FortniteRecap page. Python calls window.render(view) with the whole view (see engine.py); the page only draws
// it. Rendering updates the page in place, keyed by sidebar item id and by row position, so a call with the same
// view changes nothing and a changed time label keeps scroll positions, hover states, animations and pictures.
//
// Icons: play, arrow-up-right, triangle-alert, copy and check from Lucide, ISC licence and source in
// LUCIDE-LICENSE.txt.
// The font is Geist (fonts/, SIL Open Font License in fonts/GEIST-OFL.txt).
'use strict';

(() => {
  const ICONS = {
    play: '<polygon points="6 3 20 12 6 21 6 3"/>',
    arrow: '<path d="M7 7h10v10"/><path d="M7 17 17 7"/>',
    alert: '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/>' +
      '<path d="M12 9v4"/><path d="M12 17h.01"/>',
    copy: '<rect width="14" height="14" x="8" y="8" rx="2" ry="2"/>' +
      '<path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/>',
    check: '<path d="M20 6 9 17l-5-5"/>',
  };
  const COPIED_MS = 1000;  // how long the copy button shows the check after a copy
  // The second line of the sidebar item of the match being played: the "Match in progress" block's line, made to fit.
  const PLAYING_HINT = 'Return to the lobby to see it';
  // Fortnite's Creative mark, inline so it can take the text colour.
  const CREATIVE = '<svg width="18" height="18" viewBox="0 0 640 640" aria-hidden="true"><path fill="currentColor" ' +
    'd="M40 5 605 28 455 130 150 122 120 440 5 530ZM612 112 580 630 40 592 185 490 462 520 495 190ZM268 205 385 235 ' +
    '370 355ZM250 255 232 365 362 400Z"/></svg>';
  // Drawn for this app: a head and shoulders, shown when a row has no skin picture.
  const SILHOUETTE = '<svg class="ph" viewBox="0 0 54 54" aria-hidden="true"><circle cx="27" cy="21" r="8.5" ' +
    'fill="currentColor"/><path d="M11 54c0-10.5 7.2-17.5 16-17.5S43 43.5 43 54Z" fill="currentColor"/></svg>';
  // The loop file's view box is 24 units; this view adds 6 units on each side, so in the 54 px tile the loop is 36 px
  // and its glow and ripple have room to fade out: the tile clips them, not the picture's edge. (Inline markup would
  // do the same but costs about ten times the CPU per frame.) The sidebar's item of the match being played shows the
  // same picture, smaller: one address, so both pictures run on one animation.
  const LOOP_SRC = '../assets/match_in_progress.svg#svgView(viewBox(-6,-6,36,36))';
  const LOOP_IMG = `<img src="${LOOP_SRC}" alt="" draggable="false">`;

  const left = document.getElementById('left');
  const side = document.getElementById('side');
  // The author's line: always the last thing on the left side, below whatever it shows.
  const credit = left.querySelector('.credit');

  let leftKind = null;      // kind of the left side now drawn
  let matchParts = null;    // [list, "No eliminations"] while a match is drawn
  let openId = null;        // id of the open sidebar item, to scroll the list back up when another match opens
  const rowState = { eliminatedBy: [], eliminated: [] };  // per section: [{el, json}] by row position
  const sideNodes = new Map();                             // sidebar key -> {el, json}

  function svgIcon(name, size, width) {
    return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" ` +
      `stroke-width="${width}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name]}</svg>`;
  }

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  // Writes only real changes, so a repeated render touches nothing.
  function setText(node, text) {
    if (node.textContent !== text) node.textContent = text;
  }

  function setHidden(node, hidden) {
    if (node.hidden !== hidden) node.hidden = hidden;
  }

  function setClass(node, cls, on) {
    if (node.classList.contains(cls) !== on) node.classList.toggle(cls, on);
  }

  function api() {
    return window.pywebview && window.pywebview.api ? window.pywebview.api : null;
  }

  // Only a name cut with "..." gets its full text as a tooltip; a whole name needs none.
  function tooltipWhenCut(node) {
    node.addEventListener('mouseenter', () => {
      if (node.scrollWidth > node.clientWidth) {
        if (node.title !== node.textContent) node.title = node.textContent;
      } else if (node.hasAttribute('title')) {
        node.removeAttribute('title');
      }
    });
  }

  // A new text drops the old tooltip: the next hover decides again whether the new text is cut.
  function setTooltipText(node, text) {
    if (node.textContent === text) return;
    node.textContent = text;
    node.removeAttribute('title');
  }

  // ---- Left side ----

  function message(iconHtml, iconClass, title) {
    const box = el('div', 'msg');
    const ic = el('span', 'ic' + (iconClass ? ' ' + iconClass : ''));
    ic.innerHTML = iconHtml;
    box.append(ic, el('span', 't', title));
    return box;
  }

  function buildStart() {
    const box = message(svgIcon('play', 22, 2), '', 'Start a match');
    const steps = el('div', 'steps');
    ['Make sure replays are enabled', 'Return to the lobby after the match', 'See your match stats here']
      .forEach((text, i) => {
        const li = el('span', 'li');
        li.append(el('span', 'n', String(i + 1)), document.createTextNode(text));
        steps.append(li);
      });
    box.append(steps);
    return box;
  }

  function buildPlaying() {
    const box = message(LOOP_IMG, 'loop', 'Match in progress');
    box.append(el('span', 'line', 'Return to the lobby to see your match stats'));
    return box;
  }

  function buildUnreadable() {
    const box = message(svgIcon('alert', 22, 2), '', "Couldn't read this match");
    box.append(el('span', 'line', 'The replay may be damaged or from a newer Fortnite version'));
    return box;
  }

  function section(key, label) {
    const sec = el('div', 'sec empty');
    sec.dataset.section = key;
    sec.append(el('div', 'label', label));
    return sec;
  }

  function skeletonRow(width, opacity) {
    const row = el('div', 'row skeleton');
    row.dataset.kind = 'skeleton';
    row.style.opacity = String(opacity);
    const pic = el('div', 'sk');
    pic.style.cssText = 'width:39px;height:39px;border-radius:9px';
    const line = el('div', 'sk');
    line.style.cssText = `width:${width}px;height:10px`;
    row.append(pic, line);
    return row;
  }

  function buildReading() {
    const list = el('div', 'list');
    const by = section('eliminatedBy', 'Eliminated you');
    const you = section('eliminated', 'You eliminated');
    by.classList.remove('empty');
    you.classList.remove('empty');
    by.append(skeletonRow(92, 1));
    you.append(skeletonRow(108, 1), skeletonRow(75, 0.75), skeletonRow(99, 0.5));
    list.append(by, you);
    return list;
  }

  function buildMatch() {
    const list = el('div', 'list');
    list.append(section('eliminatedBy', 'Eliminated you'), section('eliminated', 'You eliminated'));
    const none = el('div', 'noelims', 'No eliminations in this match');
    none.hidden = true;
    return [list, none];
  }

  function buildRow(sectionKey) {
    const row = el('div', 'row');
    row.dataset.kind = sectionKey === 'eliminatedBy' ? 'eliminator' : 'eliminated';
    if (sectionKey === 'eliminatedBy') row.classList.add('eliminator');
    const skin = el('div', 'skin');
    const img = el('img');
    img.alt = '';
    img.draggable = false;
    img.addEventListener('load', () => skin.classList.add('has-pic'));
    img.addEventListener('error', () => skin.classList.remove('has-pic'));
    skin.append(img);
    skin.insertAdjacentHTML('beforeend', SILHOUETTE);
    const name = el('div', 'name');
    const nm = el('span', 'nm');
    tooltipWhenCut(nm);
    // The buttons a hover shows, after the name: copy the name, then open the player's Fortnite Tracker page (as a
    // click on the row).
    const copy = el('span', 'act copy');
    copy.title = 'Copy name';
    copy.innerHTML = svgIcon('copy', 14, 2) + svgIcon('check', 14, 2.25);
    const go = el('span', 'act go');
    go.title = 'Open on Fortnite Tracker';
    go.innerHTML = svgIcon('arrow', 14, 2.25);
    name.append(nm, copy, go);
    const badge = el('span', 'badge');
    badge.hidden = true;
    row.append(skin, name, badge);
    return row;
  }

  function botLabel(name) {
    return /\(bot\)\s*$/i.test(name) ? name : `${name} (bot)`;
  }

  function updateRow(row, r) {
    const bot = !!r.bot;
    const link = !bot && !!r.epicId;
    const copyable = !bot && !!r.name;
    setClass(row, 'bot', bot);
    setClass(row, 'link', link);
    setClass(row, 'copyable', copyable);
    setClass(row, 'unknown', !bot && !r.name);
    if (link) row.dataset.epicId = r.epicId; else delete row.dataset.epicId;
    if (copyable) row.dataset.name = r.name; else delete row.dataset.name;
    clearTimeout(row.copiedTimer);  // a row that now shows other data shows no check of an earlier copy
    setClass(row, 'copied', false);
    const [skin, name, badge] = row.children;
    setTooltipText(name.firstChild, bot ? (r.name ? botLabel(r.name) : 'Bot') : (r.name || 'Unknown player'));
    const anon = !bot && r.anonymousLabel ? r.anonymousLabel : '';
    setText(badge, anon);
    setHidden(badge, !anon);
    const img = skin.firstChild;
    const url = r.skinUrl || '';
    if (img.getAttribute('src') !== (url || null)) {
      skin.classList.remove('has-pic');
      if (url) img.src = url; else img.removeAttribute('src');
    }
  }

  function updateSection(list, key, rows) {
    const sec = list.querySelector(`[data-section="${key}"]`);
    const state = rowState[key];
    rows = Array.isArray(rows) ? rows.filter((r) => r && typeof r === 'object') : [];
    while (state.length > rows.length) state.pop().el.remove();
    rows.forEach((r, i) => {
      if (!state[i]) {
        state[i] = { el: buildRow(key), json: null };
        sec.append(state[i].el);
      }
      const json = JSON.stringify(r);
      if (state[i].json !== json) {
        updateRow(state[i].el, r);
        state[i].json = json;
      }
    });
    setClass(sec, 'empty', rows.length === 0);
  }

  function renderLeft(view, newOpenId) {
    const known = ['start', 'playing', 'reading', 'unreadable', 'match'];
    const kind = view && known.includes(view.kind) ? view.kind : 'start';
    if (kind !== leftKind) {
      rowState.eliminatedBy = [];
      rowState.eliminated = [];
      matchParts = kind === 'match' ? buildMatch() : null;
      if (kind === 'start') left.replaceChildren(buildStart(), credit);
      else if (kind === 'playing') left.replaceChildren(buildPlaying(), credit);
      else if (kind === 'unreadable') left.replaceChildren(buildUnreadable(), credit);
      else if (kind === 'reading') left.replaceChildren(buildReading(), credit);
      else left.replaceChildren(...matchParts, credit);
      left.dataset.kind = kind;
      left.scrollTop = 0;
      leftKind = kind;
    } else if (kind === 'match' && newOpenId !== openId) {
      left.scrollTop = 0;
    }
    if (kind === 'match') {
      const [list, none] = matchParts;
      updateSection(list, 'eliminatedBy', view.eliminatedBy);
      updateSection(list, 'eliminated', view.eliminated);
      const empty = !rowState.eliminatedBy.length && !rowState.eliminated.length;
      setHidden(list, empty);
      setHidden(none, !empty);
    }
  }

  // ---- Sidebar ----

  function buildItem(item) {
    if (item.kind === 'day') return el('div', 'day');
    if (item.kind === 'empty') return el('div', 'nomatch', 'No matches yet');
    const it = el('div', 'it');
    it.dataset.kind = item.kind === 'skeleton' || item.kind === 'playing' ? item.kind : 'match';
    it.dataset.id = item.id ?? '';
    if (item.kind === 'skeleton') {
      // A replay being read: a shimmering tile and two bars.
      const tile = el('div', 'sk');
      tile.style.cssText = 'width:38px;height:38px;border-radius:9px';
      const txt = el('div', 'skt');
      const a = el('div', 'sk');
      a.style.cssText = 'width:112px;height:11px';
      const b = el('div', 'sk');
      b.style.cssText = 'width:58px;height:9px';
      txt.append(a, b);
      it.append(tile, txt);
      return it;
    }
    if (item.kind === 'playing') {
      // The match being played: the small loop in its tile, and fixed words in place of a name and a time.
      const tile = el('div', 'tile loop');
      tile.innerHTML = LOOP_IMG;
      const txt = el('div', 'txt');
      txt.append(el('span', 'nm', 'Match in progress'), el('span', 'c', PLAYING_HINT));
      it.append(tile, txt);
      return it;
    }
    const txt = el('div', 'txt');
    const nm = el('span', 'nm');
    tooltipWhenCut(nm);
    txt.append(nm, el('span', 'c'));
    const k = el('div', 'k');
    k.append(el('span', 'pt'), el('span', 'hd'));
    it.append(el('span', 'tile'), txt, k);
    return it;
  }

  function updateTile(tile, item) {
    const kinds = ['win', 'place', 'none', 'creative', 'unreadable'];
    const kind = kinds.includes(item.tile) ? item.tile : 'none';
    const key = kind + ':' + (kind === 'win' || kind === 'place' ? item.place : '');
    if (tile.dataset.key === key) return;
    tile.dataset.key = key;
    tile.className = 'tile t-' + kind;
    tile.parentNode.dataset.tile = kind;
    if (kind === 'creative') tile.innerHTML = CREATIVE;
    else if (kind === 'unreadable') tile.textContent = '?';
    else if (kind === 'none' || item.place === null || item.place === undefined) tile.textContent = '–';
    else tile.textContent = '#' + item.place;
  }

  function updateItem(node, item) {
    if (item.kind === 'day') {
      setText(node, item.label || '');
      return;
    }
    if (item.kind === 'skeleton' || item.kind === 'playing') {
      setClass(node, 'on', !!item.current);
      return;
    }
    if (item.kind !== 'match') return;
    setClass(node, 'on', !!item.open);
    const [tile, txt, k] = node.children;
    updateTile(tile, item);
    setTooltipText(txt.children[0], item.name || '');
    setText(txt.children[1], item.time || '');
    const kills = typeof item.kills === 'number' ? item.kills : null;
    setText(k.children[0], kills === null ? '' : String(kills));
    setText(k.children[1], kills === null ? '' : (kills === 1 ? 'kill' : 'kills'));
  }

  // The item of what the left side shows looks open: the newest skeleton while a replay is read, and the item of
  // the match being played while "Match in progress" shows.
  function renderSide(items, leftKind) {
    items = Array.isArray(items) ? items.filter((it) => it && typeof it === 'object') : [];
    if (!items.length) items.push({ kind: 'empty' });
    let firstSkeleton = leftKind === 'reading';
    const seen = new Set();
    const entries = items.map((raw) => {
      let item = raw;
      if (item.kind === 'skeleton') {
        item = Object.assign({}, raw, { current: firstSkeleton });
        firstSkeleton = false;
      } else if (item.kind === 'playing') {
        item = Object.assign({}, raw, { current: leftKind === 'playing' });
      }
      let key = item.kind === 'day' ? 'day:' + item.label : item.kind + ':' + (item.id ?? '');
      while (seen.has(key)) key += '+';
      seen.add(key);
      return [key, item];
    });
    // Gone items leave first: a node still in the list would push every later node out of place, and moving a node
    // restarts its shimmer and drops its hover.
    for (const [key, node] of sideNodes) {
      if (!seen.has(key)) {
        node.el.remove();
        sideNodes.delete(key);
      }
    }
    let cursor = null;
    entries.forEach(([key, item]) => {
      let node = sideNodes.get(key);
      if (!node) {
        node = { el: buildItem(item), json: null };
        sideNodes.set(key, node);
      }
      const json = JSON.stringify(item);
      if (node.json !== json) {
        updateItem(node.el, item);
        node.json = json;
      }
      const want = cursor ? cursor.nextSibling : side.firstChild;
      if (want !== node.el) side.insertBefore(node.el, want);
      cursor = node.el;
    });
  }

  // ---- Entry point ----

  window.render = (view) => {
    view = view || {};
    const items = Array.isArray(view.sidebar) ? view.sidebar : [];
    const open = items.find((it) => it && it.kind === 'match' && it.open);
    const newOpenId = open ? open.id : null;
    const leftView = view.left || { kind: 'start' };
    const startsReading = leftView.kind === 'reading' && leftKind !== 'reading';
    const opensAnother = newOpenId !== null && newOpenId !== openId;
    renderLeft(leftView, newOpenId);
    openId = newOpenId;
    renderSide(items, leftView.kind);
    // With no header, the sidebar item is what names the match on the left: bring the new match's skeleton and the
    // match that opens into view when the sidebar is scrolled away from them (an item just clicked is in view already).
    if (startsReading || opensAnother) side.querySelector('.it.on')?.scrollIntoView({ block: 'nearest' });
    setClass(document.body, 'ready', true);
  };

  // A click on a match opens or closes it; one on the match being played shows "Match in progress" (Python decides).
  side.addEventListener('click', (event) => {
    const item = event.target.closest('.it[data-kind="match"], .it[data-kind="playing"]');
    const bridge = api();
    if (item && item.dataset.id && bridge) bridge.toggle_match(item.dataset.id);
  });

  // A click on a player's row (its tracker button too) opens their page; the copy button only copies.
  left.addEventListener('click', (event) => {
    const row = event.target.closest('.row');
    const bridge = api();
    if (!row || !bridge) return;
    if (event.target.closest('.act.copy')) {
      if (row.dataset.name !== undefined && typeof bridge.copy_text === 'function') copyName(row, bridge);
    } else if (row.dataset.epicId) {
      bridge.open_player(row.dataset.epicId);
    }
  });

  // Python puts the name on the clipboard (the web view's own clipboard needs a permission the page does not ask
  // for); the button shows a check for a moment when it worked.
  function copyName(row, bridge) {
    Promise.resolve(bridge.copy_text(row.dataset.name)).then((copied) => {
      if (!copied) return;
      clearTimeout(row.copiedTimer);
      setClass(row, 'copied', true);
      row.copiedTimer = setTimeout(() => setClass(row, 'copied', false), COPIED_MS);
    }, () => {});
  }

  // The bridge: tell Python once that the page can take a render.
  let ready = false;
  function onBridge() {
    const bridge = api();
    if (ready || !bridge || typeof bridge.ready !== 'function') return;
    ready = true;
    bridge.ready();
  }
  window.addEventListener('pywebviewready', onBridge);
  onBridge();

  // A window, not a web page: no text selection, context menu, picture dragging or zoom.
  document.addEventListener('contextmenu', (event) => event.preventDefault());
  document.addEventListener('selectstart', (event) => event.preventDefault());
  document.addEventListener('dragstart', (event) => event.preventDefault());
  document.addEventListener('wheel', (event) => { if (event.ctrlKey) event.preventDefault(); }, { passive: false });
  document.addEventListener('keydown', (event) => {
    if ((event.ctrlKey || event.metaKey) && ['+', '-', '=', '0', '_'].includes(event.key)) event.preventDefault();
  });
})();
