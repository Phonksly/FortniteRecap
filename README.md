![FortniteRecap: after each match, see who you eliminated and who eliminated you](docs/banner.png)

A small Windows app that shows, after each Fortnite match, who you eliminated and who eliminated you: their skin
picture, their real name and the `Anonymous[N]` label the game showed you. It reads the replay that Fortnite saves
when you return to the lobby. A click on a player opens their Fortnite Tracker page in your browser; a button next to
it copies their name. A sidebar lists your other matches with the place, the kills and the time.

The app never shows anything from the match you are in: it only reads finished replays. A replay is finished when you
leave the match, so in duos, trios and squads your teammates may still be playing then. The names are the ones
Fortnite's own replay viewer shows. While you are in a match, the left side shows "Match in progress", and the match
has its own item at the top of the sidebar (a click on it shows "Match in progress" again after you opened an older
match).

![The four screens: after a match, during a match, reading the replay, first start](docs/screens.png)

The pictures show invented players.

## How it behaves

- It finds the replay folder by itself: `%LOCALAPPDATA%\FortniteGame\Saved\Demos`. There are no settings to fill in.
  If the folder does not exist yet, it shows "Start a match" and keeps looking.
- It checks the folder every 2 seconds. When a match ends, it reads the new replay and opens that match. It never
  brings its window to the front by itself; only a start, the tray icon or a second start does.
- A match you left before you jumped from the battle bus (on the warm-up island or on the bus, with no place, no
  kill and nobody who eliminated you) is not listed and does not open. Creative matches are always listed.
- Closing the window hides it to the tray. The tray menu has Open, "Sound when a match is ready" (off by default; it
  plays the Windows notification sound) and Quit, and "Update available" when a newer version exists (see Updates).
- Only one copy runs at a time. A second start shows the window of the first one.
- Each replay is read once, in a separate process of its own at low priority, and the result is saved. A finished
  replay never changes, so later starts show it at once.

## What it reads, writes and connects to

**Reads** (read only, never changed, renamed or deleted):

- the `.replay` files in the Demos folder. Of a replay that is still being recorded it reads only the header, to see
  that a match is in progress.

**Writes**, everything under `%LOCALAPPDATA%\FortniteRecap`:

| Path | What |
| --- | --- |
| `cache\matches\<hash>.json` | one file per replay: what the app shows for that match (no raw replay data) |
| `cache\index.json` | replay file name, size and time -> hash, so files are not hashed again at each start |
| `cache\skins\<skin id>.png` | downloaded skin pictures |
| `settings.json` | the window's position and height, the sound tick |
| `webview\` | the data folder of the web view (WebView2) that draws the window |

The hash is SHA-256 over a replay's size and its first and last 1 MiB. Cache entries of replays that are no longer in
the Demos folder are deleted at start. To remove everything the app wrote, quit it and delete
`%LOCALAPPDATA%\FortniteRecap`. The one-file exe also unpacks itself into a temporary folder under `%TEMP%` while it
runs; that folder is removed when it ends.

**Connects to**:

- `fortnite-api.com`, only to download skin pictures:
  `https://fortnite-api.com/images/cosmetics/br/<skin id>/smallicon.png`. The request carries only the skin id (no
  cookies, no extra headers) and redirects are not followed. Pictures are fetched only for the players of the match
  that is open. A picture is downloaded once and then kept; one that could not be downloaded is asked for again at
  the next start.
- `api.github.com`, only to see whether a newer version exists:
  `https://api.github.com/repos/Phonksly/FortniteRecap/releases/latest`, once at the start and then once every 24
  hours while the app runs. The request is only that address with two fixed headers (`User-Agent: FortniteRecap` and
  `Accept`); nothing about you, your PC or your matches is sent, there are no cookies, and redirects are not followed.
  Of the answer it reads only the newest release's version tag and the address of its page. A failed check shows
  nothing and is tried again at the next interval. To turn the check off, set the environment variable
  `FORTNITERECAP_NO_UPDATE_CHECK=1` before the start.
- Nothing else. The window's page is loaded from local files; there is no local web server. A click on a player
  opens `https://fortnitetracker.com/profile/all/<epic id>` in your default browser, and the tray's "Update available"
  opens the release's page on `github.com`; the app itself asks those sites for nothing. Bots and players without an
  id open nothing. The copy button puts the player's name on the Windows clipboard.

There is no telemetry and no account. The update check downloads nothing and installs nothing.

## Can I get banned for this?

FortniteRecap is a simple app that reads the replay files Fortnite saves on your PC:

- It runs on its own, apart from the game. The game, its memory and its network traffic stay untouched.
- It shows a match only after you leave it, with the same names that Fortnite's own replay viewer shows.
- It only reads the replay files. They stay exactly as Fortnite saved them.
- Its source is open: anyone can read the code and build the exe.

FortniteRecap is compliant with Fortnite's Terms of Service.

## Updates

When a newer version exists, the tray menu shows "Update available: v1.2.3" as its first item; nothing else changes,
and nothing pops up. A click on it opens the release's page. Download the new `FortniteRecap.exe` from the
[Releases](https://github.com/Phonksly/FortniteRecap/releases) page, quit the running app from the tray and replace
the old exe with the new one. Your settings and the match cache in `%LOCALAPPDATA%\FortniteRecap` are kept.

## Requirements

- Windows 11, 64-bit. Windows 10 with the WebView2 runtime should work too, but it has not been tested.
- The Microsoft Edge WebView2 Runtime. It is built into Windows 11 and comes to Windows 10 with its updates. If it is
  missing, the app shows one message box with Microsoft's download page and exits.
- The exe is not signed, so Windows SmartScreen may warn about it ("Windows protected your PC"). Choose "More info",
  then "Run anyway", or build the exe yourself from this source.

## Run from source

Python 3.13, from the repository's root folder:

```
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m fortniterecap
```

Started with `pythonw.exe` instead of `python.exe`, it runs without a console window.

Options:

- `--demos-dir FOLDER` watches another replay folder instead of Fortnite's own.
- `--quit` asks the running FortniteRecap to quit, waits until it has ended, and exits.

## Build the exe

```
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe tools\build_exe.py
```

The result is one file, `dist\FortniteRecap.exe`, with no console window. It needs no Python on the PC where it runs.
PyInstaller's work files go to `build\`.

`pyooz` (the Oodle decompressor the replay reader uses) normally installs as a prebuilt wheel. To build it from its
source instead, install the Microsoft C++ Build Tools (MSVC) first, then:

```
.venv\Scripts\python.exe -m pip install --no-binary pyooz pyooz
```

## Build it with your own AI agent

Paste this to an AI coding agent that can run commands on your PC. It builds the exe without reading around the
code:

```
Build FortniteRecap on this PC. Run these steps in a new folder.

1. Download https://github.com/Phonksly/FortniteRecap (git clone, or the ZIP from GitHub) and go into its folder.
2. Run: py -3.13 -m venv .venv
   If Python 3.13 is missing, ask me before you install it.
3. Run: .venv\Scripts\python.exe -m pip install -r requirements.txt pyinstaller==6.22.3
4. Run: .venv\Scripts\python.exe tools\build_exe.py
5. Tell me the full path of dist\FortniteRecap.exe.
6. Create a shortcut to dist\FortniteRecap.exe on my desktop.
7. Tell me that FortniteRecap is on the desktop.

If a step fails, stop and show me the error.
```

To have it check the code first, add this line: `Before step 4, read the files in fortniterecap/ and tell me in a
few lines what the app reads, writes and connects to.`

## Repository layout

```
fortniterecap/          the app
  __main__.py           start, command line, one instance, the WebView2 check
  app.py, tray.py       the window, the bridge to the page, the tray icon
  engine.py             background work: watches the folder, reads replays, uses the cache, gets skin pictures
  watcher.py            one look at the Demos folder: finished replays and whether a match is in progress
  worker.py             reads one replay in a separate process
  replay_parser/        reads a .replay file (decryption through Windows' own CNG, Oodle through pyooz)
  recap.py              from a read replay to the match: who you eliminated, who eliminated you, place, kills
  state.py, labels.py   what the window shows, and its texts (match names, times, day labels)
  updates.py            asks GitHub whether a newer version exists (for the tray's "Update available")
  cache.py, skins.py, settings.py, links.py, paths.py, single_instance.py, clipboard.py
  ui/                   the page: HTML, CSS, JavaScript, the Geist font
  assets/               the app icon, the "Match in progress" animation
tests/                  the tests; see tests/README.md
tools/                  build_exe.py (builds the exe), hidden_desktop.py (runs the window tests out of sight)
docs/                   the pictures in this file
```

## Credits and licence

- Icons from [Lucide](https://lucide.dev) (play, arrow-up-right, triangle-alert, copy, check, and infinity for the loop
  of the app icon and of the "Match in progress" animation), ISC licence (`fortniterecap/ui/LUCIDE-LICENSE.txt`).
- The [Geist](https://github.com/vercel/geist-font) font, SIL Open Font License 1.1
  (`fortniterecap/ui/fonts/GEIST-OFL.txt`).
- [pyooz](https://pypi.org/project/pyooz/), GPL-3.0, for the Oodle decompression of replays.
- [FortniteReplayDecompressor](https://github.com/Shiqan/FortniteReplayDecompressor) by Shiqan (Unreal.Core), MIT
  licence: the replay reader in `fortniterecap/replay_parser/` follows its knowledge of the replay format.
- The app icon and the "Match in progress" animation are drawn for this app, on Lucide's infinity path.
- The other packages the app uses are listed in `requirements.txt`.
- Made by DimChig.

FortniteRecap is licensed under the GNU General Public License v3.0; see `LICENSE`.

Fortnite, the Creative mark and the skin pictures belong to Epic Games. This app is not connected to, made by or
endorsed by Epic Games.
