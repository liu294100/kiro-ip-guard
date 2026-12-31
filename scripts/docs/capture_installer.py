r"""Take the README screenshots of the installer wizard (English): welcome, install folder, options.

    .venv\Scripts\python scripts\docs\capture_installer.py [--out docs\images] [--setup release\...-Setup-v<ver>.exe]

Windows only. Needs dist\KiroIPGuard.exe and the Setup.exe from scripts\windows\build-installer.ps1,
plus Inno Setup 6 (the same ISCC.exe the build uses).

Nothing is installed: each page is the first page of a wizard that is closed right after the capture.
Two throw-away variants of installer\KiroIPGuard.iss (welcome page / folder page turned off) are compiled
into a temporary folder, so no button is ever clicked. Windows are captured with PrintWindow, so other
windows on top of the wizard do not end up in the picture.
"""

from __future__ import annotations

import argparse
import ctypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ip_guard import __version__  # noqa: E402
from scripts.docs.installer_mask import mask_install_path  # noqa: E402

parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
parser.add_argument("--out", type=Path, default=ROOT / "docs" / "images")
parser.add_argument("--setup", type=Path, default=ROOT / "release" / f"KiroIPGuard-Windows-x64-Setup-v{__version__}.exe")
parser.add_argument("--exe", type=Path, default=ROOT / "dist" / "KiroIPGuard.exe")
args = parser.parse_args()
if sys.platform != "win32":
    raise SystemExit("capture_installer.py runs on Windows only")
for required in (args.setup, args.exe):
    if not required.is_file():
        raise SystemExit(f"missing {required}: run release.bat (or build.cmd + build-installer.ps1) first")

import psutil  # noqa: E402
from PIL import Image  # noqa: E402

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:  # noqa: BLE001
    pass
OUT = args.out.resolve()
OUT.mkdir(parents=True, exist_ok=True)

u, g = ctypes.windll.user32, ctypes.windll.gdi32
u.GetWindowDC.restype = ctypes.c_void_p
u.GetWindowDC.argtypes = (wintypes.HWND,)
u.ReleaseDC.argtypes = (wintypes.HWND, ctypes.c_void_p)
u.PrintWindow.argtypes = (wintypes.HWND, ctypes.c_void_p, ctypes.c_uint)
g.CreateCompatibleDC.restype = ctypes.c_void_p
g.CreateCompatibleDC.argtypes = (ctypes.c_void_p,)
g.DeleteDC.argtypes = (ctypes.c_void_p,)
g.CreateCompatibleBitmap.restype = ctypes.c_void_p
g.CreateCompatibleBitmap.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_int)
g.SelectObject.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
g.DeleteObject.argtypes = (ctypes.c_void_p,)
g.GetDIBits.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint)
WNDENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", ctypes.c_long), ("biYPelsPerMeter", ctypes.c_long),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


def text(h: int) -> str:
    n = u.GetWindowTextLengthW(h)
    b = ctypes.create_unicode_buffer(n + 1)
    u.GetWindowTextW(h, b, n + 1)
    return b.value


def top_windows(pids: set[int]) -> list[int]:
    out: list[int] = []

    @WNDENUM
    def cb(h, _):  # noqa: ANN001, ANN202
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(h, ctypes.byref(pid))
        if pid.value in pids and u.IsWindowVisible(h) and text(h):
            out.append(h)
        return True

    u.EnumWindows(cb, 0)
    return out


def labels(h: int) -> list[str]:
    out: list[str] = []

    @WNDENUM
    def cb(c, _):  # noqa: ANN001, ANN202
        if u.IsWindowVisible(c) and text(c):
            out.append(text(c).replace("&", ""))
        return True

    u.EnumChildWindows(h, cb, 0)
    return out


def folder_field(h: int, window: wintypes.RECT) -> tuple[int, int, int, int]:
    """Find the visible Inno Setup path edit in PrintWindow coordinates at any DPI."""
    fields = []

    @WNDENUM
    def cb(child, _):  # noqa: ANN001, ANN202
        cls = ctypes.create_unicode_buffer(128)
        if u.IsWindowVisible(child) and u.GetClassNameW(child, cls, len(cls)) and cls.value.lower().endswith("edit"):
            rect = wintypes.RECT()
            if u.GetWindowRect(child, ctypes.byref(rect)):
                fields.append((rect.left - window.left, rect.top - window.top,
                               rect.right - window.left, rect.bottom - window.top))
        return True

    u.EnumChildWindows(h, cb, 0)
    if len(fields) != 1:
        raise RuntimeError("Cannot identify the install folder field; screenshot not saved")
    return fields[0]


def capture(h: int, name: str) -> None:
    r = wintypes.RECT()
    u.GetWindowRect(h, ctypes.byref(r))
    w, ht = r.right - r.left, r.bottom - r.top
    hdc = u.GetWindowDC(h)
    mdc = g.CreateCompatibleDC(hdc)
    bmp = g.CreateCompatibleBitmap(hdc, w, ht)
    g.SelectObject(mdc, bmp)
    ok = u.PrintWindow(h, mdc, 2)  # PW_RENDERFULLCONTENT
    header = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -ht, 1, 32, 0, 0, 0, 0, 0, 0)
    buf = ctypes.create_string_buffer(w * ht * 4)
    g.GetDIBits(mdc, bmp, 0, ht, buf, ctypes.byref(header), 0)
    g.DeleteObject(bmp)
    g.DeleteDC(mdc)
    u.ReleaseDC(h, hdc)
    img = Image.frombuffer("RGB", (w, ht), buf, "raw", "BGRX", 0, 1)
    if not ok or img.getextrema()[0][1] == 0:
        raise RuntimeError("PrintWindow returned an empty image")
    if name == "installer-folder.png":
        mask_install_path(img, folder_field(h, r))
    img.save(OUT / name)
    print("saved", OUT / name, img.size)


def first_page(setup: Path, name: str, expect) -> None:  # noqa: ANN001
    """Start the wizard, wait for its first page, check it is the expected one, capture, close."""
    proc = subprocess.Popen([str(setup), "/LANG=english"])
    try:
        wizard = None
        for _ in range(60):
            time.sleep(0.5)
            try:
                pids = {proc.pid} | {c.pid for c in psutil.Process(proc.pid).children(recursive=True)}
            except psutil.NoSuchProcess:
                break
            for h in top_windows(pids):
                if text(h).startswith("Setup - ") and "Cancel" in labels(h):
                    wizard = h
            if wizard:
                break
        if not wizard:
            raise RuntimeError(f"{setup.name}: wizard window not found")
        time.sleep(1.2)
        found = labels(wizard)
        if not expect(found) or (name != "installer-folder.png" and any(x.startswith("Browse") for x in found)):
            raise RuntimeError(f"{name}: unexpected page; screenshot not saved")
        capture(wizard, name)
    finally:
        try:
            children = psutil.Process(proc.pid).children(recursive=True)
        except psutil.NoSuchProcess:
            children = []
        for child in children:
            try:
                child.kill()
            except psutil.NoSuchProcess:
                pass
        proc.kill()
        proc.wait(timeout=10)
        psutil.wait_procs(children, timeout=10)  # the wizard keeps its exe locked until it is gone


def find_iscc() -> Path:
    candidates = [os.environ.get("ISCC", ""), shutil.which("ISCC.exe") or "",
                  os.path.expandvars(r"%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"),
                  os.path.expandvars(r"%ProgramFiles%\Inno Setup 6\ISCC.exe"),
                  os.path.expandvars(r"%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe")]
    for c in candidates:
        if c and Path(c).is_file():
            return Path(c)
    raise SystemExit("Inno Setup 6 (ISCC.exe) not found: run scripts\\windows\\build-installer.ps1 -InstallInnoSetup once")


def variant(work: Path, name: str, disable: list[str]) -> Path:
    """A copy of the installer script whose wizard starts later; compiled into work/."""
    script = (ROOT / "installer" / "KiroIPGuard.iss").read_text(encoding="utf-8-sig")
    script = re.sub(r"(?m)^DisableWelcomePage=.*\r?\n", "", script)
    script = re.sub(r"(?m)^OutputBaseFilename=.*$", f"OutputBaseFilename={name}", script)
    script = script.replace("[Setup]\n", "[Setup]\n" + "".join(f"{d}=yes\n" for d in disable), 1)
    iss = ROOT / "installer" / f"_{name}.iss"  # next to the original: relative paths in it stay valid
    iss.write_text(script, encoding="utf-8-sig", newline="\r\n")
    try:
        subprocess.run([str(find_iscc()), "/Qp", f"/DAppVersion={__version__}", f"/DNumericVersion={__version__}",
                        f"/DSourceExe={args.exe.resolve()}", f"/DOutputDir={work}", str(iss)], check=True)
    finally:
        iss.unlink(missing_ok=True)
    return work / f"{name}.exe"


with tempfile.TemporaryDirectory(prefix="kiro-ip-guard-shots-", ignore_cleanup_errors=True) as tmp:
    work = Path(tmp)
    first_page(args.setup, "installer-welcome.png", lambda ls: "Next" in ls and "Back" not in ls)
    first_page(variant(work, "shot-folder", ["DisableWelcomePage"]), "installer-folder.png",
               lambda ls: "Browse..." in ls or any(x.startswith("Browse") for x in ls))
    first_page(variant(work, "shot-tasks", ["DisableWelcomePage", "DisableDirPage"]), "installer-tasks.png",
               lambda ls: "Next" in ls and not any(x.startswith("Browse") for x in ls))
