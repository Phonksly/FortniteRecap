"""
Looks at the app's window from inside the hidden desktop it runs on, and prints JSON.

The tests start it on the same hidden desktop as the app, because a program sees only the windows of its own desktop.

    window_probe.py look            the app's windows: visible, minimized, inner size in CSS px, the app's icon, a
                                    dark title bar, on a screen
    window_probe.py close           asks the app's window to close as its close button does (WM_SYSCOMMAND SC_CLOSE)
    window_probe.py away            moves the app's (hidden) window to a place on no screen, without showing it
    window_probe.py endsession      asks the app's window what Windows asks at a shutdown or log-off
                                    (WM_QUERYENDSESSION); the answer 1 means "you may end me"
    window_probe.py cover STOPFILE  opens a plain window in front of the app's and samples, every 50 ms, whether the
                                    app's window is visible and whether it is in front of the cover window, until the
                                    stop file exists (at most two minutes)
"""
import ctypes
import json
import sys
import time
from ctypes import wintypes
from pathlib import Path

TITLE = "FortniteRecap"
APP_ICON = Path(__file__).resolve().parents[2] / "fortniterecap" / "assets" / "icon.ico"
COVER_TITLE = "Cover window"
WM_GETICON = 0x007F
ICON_BIG = 1
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
MONITOR_DEFAULTTONULL = 0
SWP_NOSIZE, SWP_NOZORDER, SWP_NOACTIVATE = 0x0001, 0x0004, 0x0010
AWAY = -30000  # a place on no screen, as after the window's monitor was unplugged
WM_SYSCOMMAND = 0x0112
SC_CLOSE = 0xF060
WM_QUERYENDSESSION = 0x0011
SMTO_ABORTIFHUNG = 0x0002
PM_REMOVE = 0x0001
WS_OVERLAPPEDWINDOW_VISIBLE = 0x10CF0000
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)

user32 = ctypes.WinDLL("user32", use_last_error=True)
ENUM_PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [ENUM_PROC, wintypes.LPARAM]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetDpiForWindow.argtypes = [wintypes.HWND]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
user32.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM, wintypes.UINT,
                                       wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                                   wintypes.HINSTANCE, wintypes.LPVOID]
user32.PeekMessageW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
user32.TranslateMessage.argtypes = [ctypes.c_void_p]
user32.DispatchMessageW.argtypes = [ctypes.c_void_p]
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.MonitorFromWindow.restype = wintypes.HMONITOR
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                wintypes.UINT]
user32.SendMessageW.argtypes =[wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.SendMessageW.restype = ctypes.c_void_p
user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int,
                              wintypes.UINT]
user32.LoadImageW.restype = wintypes.HANDLE
user32.GetIconInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
user32.DestroyIcon.argtypes = [wintypes.HANDLE]
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
gdi32 = ctypes.WinDLL("gdi32")
gdi32.GetObjectW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p]
gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
                            ctypes.c_void_p, wintypes.UINT]
gdi32.DeleteObject.argtypes = [wintypes.HANDLE]
dwmapi = ctypes.WinDLL("dwmapi")
dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]


class ICONINFO(ctypes.Structure):
    _fields_ = [("fIcon", wintypes.BOOL), ("xHotspot", wintypes.DWORD), ("yHotspot", wintypes.DWORD),
                ("hbmMask", wintypes.HBITMAP), ("hbmColor", wintypes.HBITMAP)]


class BITMAP(ctypes.Structure):
    _fields_ = [("bmType", wintypes.LONG), ("bmWidth", wintypes.LONG), ("bmHeight", wintypes.LONG),
                ("bmWidthBytes", wintypes.LONG), ("bmPlanes", wintypes.WORD), ("bmBitsPixel", wintypes.WORD),
                ("bmBits", ctypes.c_void_p)]


def icon_pixels(icon: int) -> tuple[int, bytes]:
    """An icon's size and its colour pixels as 32-bit rows; (0, b"") when it has none."""
    info = ICONINFO()
    if not icon or not user32.GetIconInfo(icon, ctypes.byref(info)):
        return 0, b""
    try:
        bitmap = BITMAP()
        if not info.hbmColor or not gdi32.GetObjectW(info.hbmColor, ctypes.sizeof(bitmap), ctypes.byref(bitmap)):
            return 0, b""
        width, height = bitmap.bmWidth, bitmap.bmHeight
        header = (ctypes.c_uint32 * 10)(40, width, -height, 1 | (32 << 16), 0, 0, 0, 0, 0, 0)  # BITMAPINFOHEADER
        pixels = ctypes.create_string_buffer(width * height * 4)
        dc = user32.GetDC(None)
        gdi32.GetDIBits(dc, info.hbmColor, 0, height, pixels, header, 0)
        user32.ReleaseDC(None, dc)
        return width, pixels.raw
    finally:
        gdi32.DeleteObject(info.hbmMask)
        gdi32.DeleteObject(info.hbmColor)


def has_app_icon(hwnd: int) -> bool:
    """Whether the window's big icon (title bar, taskbar) is the app's icon file, pixel for pixel, at its size."""
    size, pixels = icon_pixels(user32.SendMessageW(hwnd, WM_GETICON, ICON_BIG, 0))
    if not size:
        return False
    own = user32.LoadImageW(None, str(APP_ICON), IMAGE_ICON, size, size, LR_LOADFROMFILE)
    try:
        return icon_pixels(own) == (size, pixels)
    finally:
        user32.DestroyIcon(own)


def dark_title_bar(hwnd: int) -> bool:
    """Whether the title bar is dark (DWM attribute 20)."""
    value = ctypes.c_int(0)
    dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(value), ctypes.sizeof(value))
    return value.value == 1


def top_windows() -> list[tuple[int, str, str]]:
    """Every top-level window of this desktop, front to back: (handle, title, class)."""
    found: list[tuple[int, str, str]] = []

    def collect(hwnd: int, _: int) -> bool:
        title, cls = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, title, 256)
        user32.GetClassNameW(hwnd, cls, 256)
        found.append((hwnd, title.value, cls.value))
        return True

    user32.EnumWindows(ENUM_PROC(collect), 0)
    return found


def app_windows() -> list[int]:
    """The app's main windows (WinForms forms titled FortniteRecap)."""
    return [hwnd for hwnd, title, cls in top_windows() if title == TITLE and cls.startswith("WindowsForms")]


def describe(hwnd: int) -> dict:
    """What a test wants to know about one window."""
    rect = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    scale = user32.GetDpiForWindow(hwnd) / 96 or 1
    return {"visible": bool(user32.IsWindowVisible(hwnd)), "iconic": bool(user32.IsIconic(hwnd)),
            "cssWidth": round(rect.right / scale, 1), "cssHeight": round(rect.bottom / scale, 1),
            "appIcon": has_app_icon(hwnd), "darkTitleBar": dark_title_bar(hwnd),
            "onScreen": bool(user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONULL))}


def pump() -> None:
    """Handle this thread's pending window messages, so the cover window stays alive."""
    msg = wintypes.MSG()
    while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))


def cover(stop_file: Path) -> dict:
    """Put a window in front of the app's window and watch whether the app's window ever comes in front of it."""
    hwnd = user32.CreateWindowExW(0, "STATIC", COVER_TITLE, WS_OVERLAPPEDWINDOW_VISIBLE, 0, 0, 1600, 1400,
                                  None, None, None, None)
    print("cover ready", flush=True)
    samples = []
    end = time.monotonic() + 120
    while time.monotonic() < end and not stop_file.exists():
        pump()
        order = [h for h, _, _ in top_windows()]
        apps = app_windows()
        samples.append({
            "appVisible": any(user32.IsWindowVisible(h) for h in apps),
            "appInFront": any(order.index(h) < order.index(hwnd) for h in apps if h in order),
            "appIconic": any(user32.IsIconic(h) for h in apps),
        })
        time.sleep(0.05)
    return {"samples": len(samples),
            "appVisible": sum(s["appVisible"] for s in samples),
            "appInFront": sum(s["appInFront"] for s in samples),
            "appIconic": sum(s["appIconic"] for s in samples)}


def main() -> None:
    """Run the command given on the command line and print its JSON answer."""
    user32.SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)
    command = sys.argv[1]
    if command == "look":
        result = {"windows": [describe(h) for h in app_windows()]}
    elif command == "close":
        windows = app_windows()
        for hwnd in windows:
            user32.PostMessageW(hwnd, WM_SYSCOMMAND, SC_CLOSE, 0)
        result = {"closed": len(windows)}
    elif command == "away":
        windows = app_windows()
        for hwnd in windows:
            user32.SetWindowPos(hwnd, None, AWAY, AWAY, 0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)
        result = {"windows": [describe(h) for h in windows]}
    elif command == "endsession":
        answers = []
        for hwnd in app_windows():
            answer = ctypes.c_size_t()
            user32.SendMessageTimeoutW(hwnd, WM_QUERYENDSESSION, 0, 0, SMTO_ABORTIFHUNG, 10000, ctypes.byref(answer))
            answers.append(answer.value)
        result = {"answers": answers}
    elif command == "cover":
        result = cover(Path(sys.argv[2]))
    else:
        raise SystemExit(f"unknown command {command}")
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
