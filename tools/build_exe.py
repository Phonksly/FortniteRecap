"""
Builds dist/FortniteRecap.exe: one file, windowed (no console), with the page and the assets inside.

    python tools/build_exe.py

Needs the packages of requirements-dev.txt. The build files go to build/; the exe goes to dist/.
"""
from __future__ import annotations

import sys
from pathlib import Path

import PyInstaller.__main__

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "fortniterecap"


def package_modules() -> list[str]:
    """Every module of the package, by name. The worker process imports the parser by itself, so the build takes
    them all by name (PyInstaller's --collect-submodules cannot import the package from here and finds none)."""
    names = []
    for path in sorted(PACKAGE.rglob("*.py")):
        parts = path.relative_to(ROOT).with_suffix("").parts
        if parts[-1] == "__init__":
            parts = parts[:-1]
        if parts[-1] != "__main__":
            names.append(".".join(parts))
    return names


def build_args() -> list[str]:
    """The PyInstaller command line for the app."""
    hidden = [arg for name in package_modules() for arg in ("--hidden-import", name)]
    return [
        str(PACKAGE / "__main__.py"),
        "--name", "FortniteRecap",
        "--onefile",
        "--windowed",
        "--noconfirm",
        "--clean",
        "--noupx",
        "--icon", str(PACKAGE / "assets" / "icon.ico"),
        "--paths", str(ROOT),
        *hidden,
        # The page and its files, found next to the package's modules at run time.
        "--add-data", f"{PACKAGE / 'ui'};fortniterecap/ui",
        "--add-data", f"{PACKAGE / 'assets'};fortniterecap/assets",
        # Pulled in by the build tools only; the app never imports them.
        "--exclude-module", "setuptools",
        "--exclude-module", "pkg_resources",
        "--exclude-module", "tkinter",
        "--distpath", str(ROOT / "dist"),
        "--workpath", str(ROOT / "build"),
        "--specpath", str(ROOT / "build"),
    ]


def main() -> int:
    """Checks that the inputs exist, then runs PyInstaller."""
    needed = [PACKAGE / "__main__.py", PACKAGE / "ui" / "index.html", PACKAGE / "assets" / "icon.ico"]
    missing = [str(path.relative_to(ROOT)) for path in needed if not path.exists()]
    if missing:
        print("missing: " + ", ".join(missing), file=sys.stderr)
        return 1
    PyInstaller.__main__.run(build_args())
    print(f"built {ROOT / 'dist' / 'FortniteRecap.exe'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
