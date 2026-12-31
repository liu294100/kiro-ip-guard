from __future__ import annotations

import os
import platform
import plistlib
import subprocess
import sys
from pathlib import Path

try:  # Windows only
    import winreg
except ImportError:  # pragma: no cover - macOS / Linux
    winreg = None  # type: ignore[assignment]

AUTOSTART_NAME = "KiroIPGuard"
LAUNCH_AGENT_ID = "com.local.kiro-ip-guard"
WINDOWS_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
WINDOWS_RUN_LOCATION = rf"HKCU\{WINDOWS_RUN_KEY}\{AUTOSTART_NAME}"
# Started at login the app stays silently in the tray; a manual start opens the window.
AUTOSTART_FLAG = "--autostart"


def _launch_command(config_path: Path) -> list[str]:
    executable = Path(sys.executable).resolve()
    if platform.system() == "Windows" and not getattr(sys, "frozen", False):
        pythonw = executable.with_name("pythonw.exe")
        if pythonw.exists():
            executable = pythonw
    if getattr(sys, "frozen", False):
        return [str(executable), AUTOSTART_FLAG, "--config", str(config_path)]
    return [str(executable), "-m", "ip_guard", AUTOSTART_FLAG, "--config", str(config_path)]


def _working_directory() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def _uses_run_key(system: str) -> bool:
    """The packaged Windows build starts from the per-user Run key: no console window flashes at login,
    and it is the same entry the installer writes when "开机自动启动" is ticked."""
    return system == "Windows" and bool(getattr(sys, "frozen", False))


def _read_run_value() -> str | None:
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WINDOWS_RUN_KEY) as key:
            value, _kind = winreg.QueryValueEx(key, AUTOSTART_NAME)
    except OSError:
        return None
    return str(value)


def _write_run_value(command: str) -> None:
    if winreg is None:
        raise RuntimeError("当前系统没有 Windows 注册表")
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, WINDOWS_RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, AUTOSTART_NAME, 0, winreg.REG_SZ, command)


def _delete_run_value() -> None:
    if winreg is None:
        return
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WINDOWS_RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, AUTOSTART_NAME)
    except OSError:
        pass


def autostart_path(system: str | None = None) -> Path:
    """The Startup-folder script (Windows source mode, and older packaged versions) or the macOS LaunchAgent."""
    system = system or platform.system()
    if system == "Windows":
        appdata = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        return appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / f"{AUTOSTART_NAME}.cmd"
    if system == "Darwin":
        return Path.home() / "Library" / "LaunchAgents" / f"{LAUNCH_AGENT_ID}.plist"
    raise RuntimeError("开机自启仅支持 Windows 和 macOS")


def is_autostart_installed() -> bool:
    system = platform.system()
    if _uses_run_key(system) and _read_run_value() is not None:
        return True
    return autostart_path(system).is_file()


def install_autostart(config_path: Path) -> Path:
    system = platform.system()
    command = _launch_command(config_path)
    working_dir = _working_directory()

    if _uses_run_key(system):
        _write_run_value(subprocess.list2cmdline(command))
        autostart_path(system).unlink(missing_ok=True)  # replaces the Startup script of older versions
        return Path(WINDOWS_RUN_LOCATION)

    if system == "Windows":
        destination = autostart_path(system)
        destination.parent.mkdir(parents=True, exist_ok=True)
        quoted = subprocess.list2cmdline(command)
        destination.write_text(
            f'@echo off\r\ncd /d "{working_dir}"\r\nstart "" {quoted}\r\n',
            encoding="utf-8",
        )
        return destination

    if system == "Darwin":
        destination = autostart_path(system)
        destination.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "Label": LAUNCH_AGENT_ID,
            "ProgramArguments": command,
            "WorkingDirectory": str(working_dir),
            "RunAtLoad": True,
            "KeepAlive": False,
        }
        with destination.open("wb") as stream:
            plistlib.dump(payload, stream)
        return destination

    raise RuntimeError("开机自启安装仅支持 Windows 和 macOS")


def remove_autostart() -> Path:
    system = platform.system()
    destination = autostart_path(system)
    destination.unlink(missing_ok=True)
    if _uses_run_key(system):
        _delete_run_value()
        return Path(WINDOWS_RUN_LOCATION)
    return destination
