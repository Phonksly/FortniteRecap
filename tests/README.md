# Tests

All tests use pytest and run from the repository's root folder with the virtual environment of the main README
(install `requirements-dev.txt`). The commands below are for PowerShell or `cmd`.

## Rules every test keeps

- **No real data.** A test never touches the real `%LOCALAPPDATA%\FortniteRecap`, the real Demos folder or the
  network. Tests work in pytest's temp folders; the skin download and the update check are tested against local
  fakes, and the engine asks for updates only when a test gives it a fake checker. The window tests give each app its
  own `LOCALAPPDATA` in a temp folder, turn the update check off (`FORTNITERECAP_NO_UPDATE_CHECK=1`) and send its web
  requests to a proxy address where nothing listens.
- **Invented players.** The fixtures in `fixtures/` hold invented names and ids only. The small replay files the
  tests make (`replay_files.py`) have a valid header and invented content.
- **Real replays only when you give them.** Tests that need real replays take a folder with `--replays FOLDER` and
  are skipped without it. Give them a folder with copies of a few small finished replays, not Fortnite's own folder.

## What each folder covers

| Folder | Covers |
| --- | --- |
| `logic/` | the replay parser on small hand-made replays (a live one is refused after its header; a cut or damaged one ends quickly in an error); who gets the credit for an elimination (knocks, revives, self knocks, teammates, Reload); the match fields from a read replay; match names, `plain_title`, time and day labels with a fixed clock; every transition of the state machine; the rule for a match left before the battle bus; the clipboard of the copy button (in a window station of its own, so the user's clipboard is never touched); paths and settings; the skin download and the update check (against fakes: versions, bad answers, errors, timeouts, a body too big); a scan of the app's code that proves it can reach only fortnite-api.com and api.github.com |
| `cache/` | the replay hash (stable, differs between replays); writing and reading entries; an entry of another version is still shown and is marked to be read again; damaged entries; entries of deleted replays are removed; an interrupted write leaves no broken file |
| `watcher/` | a fake Demos folder: a finished replay appears; a live one appears, then finishes; a rename; a delete; a damaged file (listed once it has not changed for 10 minutes); the folder is missing, then appears; a live file that stops growing. `test_engine.py` runs the background engine with a fake reader and a fake clock (the update check at the start and every 24 hours, too) |
| `replays/` | `sweep.py` reads every replay under a folder with the app's own reader; `test_sweep.py` runs it over `--replays` |
| `visual/` | the page in headless Edge at 732 x 800: every screen and part (the author's line too), hover, the copy and tracker buttons, long names, 0, 1 and many rows, scrolling, the font, the animations, sizes and colours, scaling at 100 %, 125 % and 150 % |
| `app/` | the real window: start, close hides, second start, quit, remembered position, the tray's actions (the update item too), one instance, the WebView2 check, the copy button of the real page (its clipboard call replaced by a recorder), the whole flow with a fake Demos folder, and a check of the code that nothing but a user action shows or focuses the window |
| `perf/` | CPU and memory while the app waits on each screen, the cost of the page's animations, the start time, and the first start with about 100 replays (see below) |
| `fixtures/` | `views/*.json`: views for the page; `skins/*.png`: plain shapes as skin pictures |

`conftest.py` adds the options `--replays FOLDER` and `--exe PATH`.

## The normal suites

```
.venv\Scripts\python.exe -m pytest tests/logic tests/cache tests/watcher tests/replays -q
```

These need nothing else and take a few seconds. Add `--replays FOLDER` to also run the tests on real replays:

```
.venv\Scripts\python.exe -m pytest tests/logic tests/cache tests/watcher tests/replays -q --replays FOLDER
```

## The visual tests

```
.venv\Scripts\python.exe -m pytest tests/visual -q
```

They drive the installed Microsoft Edge through Playwright (`channel="msedge"`, headless, so no window shows; no
browser is downloaded), load `fortniterecap/ui/index.html` from disk and feed it the views in `fixtures/views/`. A
test fails if the page asks for anything that is not a local file. Without Playwright or Edge they are skipped. They
take about a minute.

Screenshots go to a pytest temp folder. To keep them, name a folder in `FORTNITERECAP_SHOTS`:

```
$env:FORTNITERECAP_SHOTS = "C:\some\folder"                   # PowerShell
set FORTNITERECAP_SHOTS=C:\some\folder                         # cmd
```

## The real-window tests

These start the real app, which opens real windows. So they run only on a hidden desktop of their own, through
`tools/hidden_desktop.py`: it runs the command on a new Windows desktop that is never switched to, so the window is
never seen and never takes the focus, and a job object ends every process the command started when it ends. On the
normal desktop, pytest stops before the first of these tests.

```
.venv\Scripts\python.exe tools\hidden_desktop.py -- .venv\Scripts\python.exe -m pytest tests/app -q
```

- Add `--replays FOLDER` (at least two small finished replays) for the flow tests: they copy the replays into the
  test's own Demos folder and watch the app read them.
- Add `--exe dist\FortniteRecap.exe` to run the same tests against the built exe instead of the source.
- `tools\hidden_desktop.py --timeout SECONDS` ends everything after that time (exit code 124).
- `app/test_hidden_desktop.py` tests the tool itself and may run on the normal desktop too:
  `.venv\Scripts\python.exe -m pytest tests/app/test_hidden_desktop.py -q`.

To watch the app from a test, the app writes each view it gives the page, as JSON, to the file named by the
environment variable `FORTNITERECAP_VIEW_FILE` (the file is replaced atomically). Without that variable it writes no
such file.

Because the real-window tests stop on the normal desktop, run the other folders by name (as above), or everything but
them with `.venv\Scripts\python.exe -m pytest -q --ignore=tests/app`.

## The sweep over real replays

```
.venv\Scripts\python.exe tests\replays\sweep.py FOLDER [--jobs N] [--save OUT] [--compare OUT]
```

It reads every finished replay under `FOLDER` (with its subfolders) with the app's own reader, several at a time at
below-normal priority. A replay that is still being recorded is skipped after its header. It reports how many were
read and how many could not be read, the reading time per replay, every replay where the "You eliminated" list
is not as long as the game's own kill count, and every match the window does not list because it was left before
the battle bus (with its length, to check by hand). `--save` keeps each result as JSON; `--compare` checks the
results against ones saved earlier and lists every difference. The sweep only reads the replays; it never changes them.

## The performance tests

```
.venv\Scripts\python.exe tools\hidden_desktop.py -- .venv\Scripts\python.exe -m pytest tests/perf -q -s
```

`-s` shows the numbers: each measurement prints one `[perf] ...` line. Most of these tests start the real app, so
they run through `tools/hidden_desktop.py`; on the normal desktop they are skipped (pytest does not stop).
`test_page_cost.py` needs no window: it uses headless Edge and runs anywhere, also as
`.venv\Scripts\python.exe -m pytest tests/perf -q -s`.

- Add `--exe dist\FortniteRecap.exe` to measure the built exe instead of the source.
- Add `--replays FOLDER` for `test_first_start.py`: about 100 copies of finished replays. Without it, that test is
  skipped.

| Test | Measures | Fails when |
| --- | --- | --- |
| `test_idle.py` | CPU and memory of the app with all its processes (the web view included), after a short settle time, on "Start a match", on "Match in progress" (window shown and hidden to the tray) and with a match open; and the page's frames while the window is in the tray | a still screen costs more than a few percent of one core; "Match in progress" costs more than a few percent of one core at 60 frames a second; the memory of all processes together is too high; the page draws while the window is in the tray, or does not draw the current view at once when it is shown again |
| `test_page_cost.py` | the page alone in headless Edge: the still start view, the "Match in progress" loop and the skeletons' shimmer | the still view costs more than a few percent of one core; the loop or the shimmer costs more than a few percent of one core above the still view, at 60 frames a second |
| `test_start_time.py` | the time from the start to the first view: cold (a new data folder) and warm (the same folder, right after a quit) | either start takes longer than its limit in seconds |
| `test_first_start.py` | a first start with the `--replays` folder as the Demos folder: the time until every replay is read, a click on a match during the reads, the readers' priority, and a second start | the reads take too long for the number of replays; the click does not open the match at once; no reader does real work (the replays are too small to check the priority) or a reader does not run at the lowest priority; the second start does not show the whole list at once |

The exact limits are constants at the top of each test file. A hidden desktop and headless Edge have no monitor and
draw as many frames as they can (often about 300 a second), so the tests count the frames and scale the cost of a
moving screen to 60 frames a second; the cost is per frame.
