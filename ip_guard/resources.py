from __future__ import annotations

import ctypes
import logging
import platform
import sys
from pathlib import Path
from typing import Any

LOG = logging.getLogger("kiro_ip_guard")
APP_USER_MODEL_ID = "Kiro.IPGuard"
_INSTANCE_MUTEX = "Local\\KiroIPGuard.Tray"
SETTINGS_MUTEX = "Local\\KiroIPGuard.Settings"
SETTINGS_WINDOW_TITLE_PREFIX = "Kiro IP Guard v"
_mutex_handles: dict[str, Any] = {}


def resource_path(relative_path: str) -> Path:
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    else:
        base = Path(__file__).resolve().parents[1]
    return base / relative_path


def icon_path(kind: str = "png") -> Path:
    names = {
        "png": "assets/kiro-ip-guard.png",
        "small": "assets/kiro-ip-guard-64.png",
        "ico": "assets/kiro-ip-guard.ico",
        "icns": "assets/kiro-ip-guard.icns",
    }
    return resource_path(names[kind])


def set_windows_app_id() -> None:
    if platform.system() != "Windows":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except (AttributeError, OSError):
        LOG.debug("无法设置 Windows AppUserModelID", exc_info=True)


def acquire_named_mutex(name: str, wait_seconds: float = 0.0) -> bool:
    """True when this process now holds the named mutex (Windows); always True elsewhere.

    The handle is kept for the life of the process, so the mutex is released when it exits.
    wait_seconds: keep trying that long, e.g. right after an update while the old process exits.
    """
    if platform.system() != "Windows":
        return True
    if name in _mutex_handles:
        return True
    import time

    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
        kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    except (AttributeError, OSError):
        return True
    deadline = time.monotonic() + max(0.0, wait_seconds)
    while True:
        handle = kernel32.CreateMutexW(None, False, name)
        if not handle:
            return True
        if ctypes.get_last_error() != 183:  # ERROR_ALREADY_EXISTS
            _mutex_handles[name] = handle
            return True
        kernel32.CloseHandle(handle)
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.5)


def acquire_single_instance(wait_seconds: float = 0.0) -> bool:
    """True when this is the only tray instance."""
    return acquire_named_mutex(_INSTANCE_MUTEX, wait_seconds)


def acquire_settings_window() -> bool:
    """True when no other settings window is open."""
    return acquire_named_mutex(SETTINGS_MUTEX)


def focus_window_titled(prefix: str) -> bool:
    """Bring the first visible top-level window of another process whose title starts with prefix
    to the front (restoring it when minimized). Windows only."""
    if platform.system() != "Windows":
        return False
    try:
        import os
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        found: list[int] = []
        own = os.getpid()
        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        @callback_type
        def callback(hwnd: int, _: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == own:
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            if buffer.value.startswith(prefix) and len(buffer.value) > len(prefix):
                found.append(hwnd)
                return False
            return True

        user32.EnumWindows(callback, 0)
        if not found:
            return False
        hwnd = found[0]
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        LOG.debug("无法切换到已打开的设置窗口", exc_info=True)
        return False


def model_trace_signal(config_path: Path) -> Path:
    return config_path.parent / "modeltrace" / "show.request"


def request_model_trace(config_path: Path) -> bool:
    """Signal the existing settings process without passing data or opening a port."""
    path = model_trace_signal(config_path)
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        return False
    focus_window_titled(SETTINGS_WINDOW_TITLE_PREFIX)
    return True


def apply_tk_window_icon(root: Any) -> None:
    try:
        import tkinter as tk

        png = icon_path("png")
        if png.is_file():
            image = tk.PhotoImage(file=str(png))
            root.iconphoto(True, image)
            root._kiro_icon_image = image
        if platform.system() == "Windows":
            ico = icon_path("ico")
            if ico.is_file():
                root.iconbitmap(str(ico))
    except Exception:
        LOG.debug("无法设置窗口图标", exc_info=True)
