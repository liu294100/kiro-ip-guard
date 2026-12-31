from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

import pystray
from PIL import Image, ImageDraw
from pystray import Menu, MenuItem

from . import __version__, features
from .core import CheckResult, GuardService
from .i18n import translate
from .resources import icon_path, request_model_trace
from .update import (
    SETTINGS_EXIT_ALREADY_OPEN,
    SETTINGS_EXIT_RESTART_FOR_UPDATE,
    ReleaseInfo,
    can_self_update,
    check_latest_release,
    cleanup_previous_install,
    install_release,
    launch_installed,
    uses_installer,
)

LOG = logging.getLogger("kiro_ip_guard")
# Check soon after start, then every 30 minutes. A failed check (offline,
# GitHub reset) is retried after 10 minutes instead of waiting a full cycle.
_UPDATE_FIRST_CHECK_SECONDS = 20
_UPDATE_INTERVAL_SECONDS = 30 * 60
_UPDATE_RETRY_SECONDS = 10 * 60
_UPDATE_DISABLED_POLL_SECONDS = 60 * 60


class TrayApplication:
    def __init__(self, service: GuardService, show_settings: bool = False) -> None:
        self.service = service
        self._show_settings_on_start = show_settings
        self.service.on_result = self._on_result
        self._settings_lock = threading.Lock()
        self._update_lock = threading.Lock()
        self._update_stop_event = threading.Event()
        self._latest_release: ReleaseInfo | None = None
        self._self_update_supported = can_self_update()
        self._installing = False
        self._settings_process: subprocess.Popen[bytes] | None = None
        self.icon = pystray.Icon(
            "kiro-ip-guard",
            self._make_icon("idle"),
            f"Kiro IP Guard v{__version__}",
            menu=self._build_menu(),
        )

    def _t(self, text: str, **values: object) -> str:
        return translate(self.service.config.language, text, **values)

    @staticmethod
    def _make_icon(state: str) -> Image.Image:
        colors = {"ok": "#16a34a", "blocked": "#dc2626", "idle": "#f59e0b"}
        asset = icon_path("small")
        if asset.is_file():
            with Image.open(asset) as source:
                image = source.convert("RGBA").resize((64, 64), Image.Resampling.LANCZOS)
            draw = ImageDraw.Draw(image)
            draw.ellipse((42, 42, 62, 62), fill=colors[state], outline="white", width=2)
            if state == "ok":
                draw.line((46, 52, 51, 57), fill="white", width=3)
                draw.line((51, 57, 59, 47), fill="white", width=3)
            elif state == "blocked":
                draw.line((47, 47, 58, 58), fill="white", width=3)
                draw.line((58, 47, 47, 58), fill="white", width=3)
            else:
                draw.line((52, 47, 52, 54), fill="white", width=3)
                draw.ellipse((51, 57, 53, 59), fill="white")
            return image

        image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.ellipse((4, 4, 60, 60), fill="#111827", outline="#d1d5db", width=3)
        draw.polygon(((32, 12), (50, 21), (47, 43), (32, 54), (17, 43), (14, 21)), fill=colors[state])
        draw.rectangle((29, 23, 35, 40), fill="white")
        draw.ellipse((29, 44, 35, 50), fill="white")
        return image

    def _build_menu(self) -> Menu:
        tools = ()
        if features.MODEL_TRACE:
            tools = (MenuItem(lambda _: self._t("模型检测（ModelTrace）"), self._open_model_trace), Menu.SEPARATOR)
        return Menu(
            MenuItem(lambda _: self._status_text(), None, enabled=False),
            Menu.SEPARATOR,
            MenuItem(
                lambda _: self._t("开启监控"),
                self._toggle,
                checked=lambda _: self.service.config.enabled,
            ),
            MenuItem(lambda _: self._t("打开设置…"), self._open_settings, default=True),
            MenuItem(lambda _: self._t("立即检查（刷新地区缓存）"), self._check_now),
            MenuItem(lambda _: self._t("重新加载配置"), self._reload),
            MenuItem(lambda _: self._t("打开配置目录"), self._open_config_dir),
            Menu.SEPARATOR,
            MenuItem(lambda _: self._t("检查更新…"), self._check_updates),
            MenuItem(
                lambda _: self._t(
                    "安装更新 v{version}（自动重启）"
                    if self._self_update_supported
                    else "下载新版本 v{version}…",
                    version=self._latest_release.version if self._latest_release else "",
                ),
                self._install_or_open_release,
                visible=lambda _: self._latest_release is not None,
                enabled=lambda _: not self._installing,
            ),
            MenuItem(
                lambda _: self._t("查看更新说明…"),
                self._open_release,
                visible=lambda _: self._latest_release is not None and self._self_update_supported,
            ),
            Menu.SEPARATOR,
            *tools,
            MenuItem(lambda _: self._t("退出"), self._exit),
        )

    def run(self) -> None:
        self.service.start()
        threading.Thread(
            target=cleanup_previous_install,
            name="update-cleanup",
            daemon=True,
        ).start()
        threading.Thread(
            target=self._automatic_update_loop,
            name="update-checker",
            daemon=True,
        ).start()
        self.icon.run(setup=self._on_icon_ready)

    def _on_icon_ready(self, icon: pystray.Icon) -> None:
        icon.visible = True
        if self._show_settings_on_start:
            self._launch_settings(install_update=False)

    def _status_text(self) -> str:
        prefix = self._t("运行中") if self.service.config.enabled else self._t("已暂停")
        return f"{prefix} | {self.service.last_result.message[:80]}"

    def _toggle(self, icon: pystray.Icon, item: MenuItem) -> None:
        self.service.set_enabled(not self.service.config.enabled)
        icon.update_menu()

    def _check_now(self, icon: pystray.Icon, item: MenuItem) -> None:
        threading.Thread(
            target=self.service.check_once,
            kwargs={"enforce": True, "force_refresh": True},
            daemon=True,
        ).start()

    # pystray picks how to call a menu action from its parameter count and
    # only accepts 0, 1 or 2 (icon, item). Keep menu handlers at exactly
    # (icon, item) and put extra options on separate helpers.
    def _open_settings(self, icon: pystray.Icon, item: MenuItem) -> None:
        self._launch_settings(install_update=False)

    def _open_model_trace(self, icon: pystray.Icon, item: MenuItem) -> None:
        self._launch_settings(model_trace=True)

    def _launch_settings(self, install_update: bool = False, *, model_trace: bool = False) -> bool:
        """Start settings or route ModelTrace to the existing window."""
        if not self._settings_lock.acquire(blocking=False):
            if model_trace and request_model_trace(self.service.config_path):
                return True
            self._notify(
                self._t("设置窗口已经打开，可在“启动与更新”页点击“立即更新”。")
                if install_update
                else self._t("设置窗口已经打开"),
                "Kiro IP Guard",
            )
            return False
        extra = ["--install-update"] if install_update else ["--settings"]
        if model_trace:
            extra.append("--model-trace")

        def worker() -> None:
            launch_failed = False
            try:
                if getattr(sys, "frozen", False):
                    command = [sys.executable, *extra, "--config", str(self.service.config_path)]
                    working_directory = None
                else:
                    command = [sys.executable, "-m", "ip_guard", *extra, "--config", str(self.service.config_path)]
                    working_directory = str(Path(__file__).resolve().parents[1])
                process = subprocess.Popen(command, cwd=working_directory)
                self._settings_process = process
                returncode = process.wait()
                self._settings_process = None
                if returncode == SETTINGS_EXIT_RESTART_FOR_UPDATE:
                    self._restart_after_settings_update()
                    return
                if returncode == SETTINGS_EXIT_ALREADY_OPEN:
                    # Another settings window (e.g. opened from a shortcut) was brought to the front.
                    if install_update:
                        self._notify(self._t("设置窗口已经打开，可在“启动与更新”页点击“立即更新”。"), "Kiro IP Guard")
                    return
                if returncode == 0 and not self._installing:
                    self.service.reload_config()
                    self._notify(self._t("设置窗口已关闭，配置已应用"), "Kiro IP Guard")
            except (OSError, ValueError) as exc:
                launch_failed = True
                self._notify(self._t("无法打开或应用设置：{error}", error=exc), "Kiro IP Guard")
            finally:
                self._settings_lock.release()
                try:
                    self.icon.update_menu()
                except Exception:
                    LOG.debug("Tray menu update failed", exc_info=True)
            if launch_failed and install_update and self._latest_release is not None:
                # The progress window could not start; install silently instead.
                self._start_silent_install(self._latest_release)

        threading.Thread(target=worker, name="settings-launcher", daemon=True).start()
        return True

    def _restart_after_settings_update(self) -> None:
        """The settings window replaced the executable; start it and exit this process."""
        target = Path(sys.executable).resolve() if getattr(sys, "frozen", False) else None
        self._installing = True
        self._update_stop_event.set()
        self.service.stop()
        if target is not None and uses_installer(target):
            # The settings window started Setup.exe; it restarts the program when done.
            self.icon.stop()
            return
        if target is not None:
            from .update import _current_target  # the .app bundle on macOS

            try:
                launch_installed(_current_target() or target, arguments=["--after-update"])
            except Exception as exc:
                LOG.warning("Could not start the updated build: %s", exc)
                self._notify(self._t("新版本已安装，但无法自动启动：{error}。请手动重新打开程序。", error=exc), "Kiro IP Guard")
        self.icon.stop()

    def _reload(self, icon: pystray.Icon, item: MenuItem) -> None:
        try:
            self.service.reload_config()
            self._notify(self._t("配置已重新加载"), "Kiro IP Guard")
        except ValueError as exc:
            self._notify(str(exc), self._t("配置错误"))
        icon.update_menu()

    def _open_config_dir(self, icon: pystray.Icon, item: MenuItem) -> None:
        path = self.service.config_path.parent
        try:
            if sys.platform == "win32":
                os.startfile(path)  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except OSError as exc:
            self._notify(self._t("无法打开目录: {error}", error=exc), "Kiro IP Guard")

    def _automatic_update_loop(self) -> None:
        if self._update_stop_event.wait(_UPDATE_FIRST_CHECK_SECONDS):
            return
        while not self._update_stop_event.is_set():
            if self.service.config.check_updates:
                ok = self._check_updates_worker(manual=False)
                wait_seconds = _UPDATE_INTERVAL_SECONDS if ok else _UPDATE_RETRY_SECONDS
            else:
                wait_seconds = _UPDATE_DISABLED_POLL_SECONDS
            self._update_stop_event.wait(wait_seconds)

    def _check_updates(self, icon: pystray.Icon, item: MenuItem) -> None:
        threading.Thread(
            target=self._check_updates_worker,
            kwargs={"manual": True},
            name="manual-update-check",
            daemon=True,
        ).start()

    def _check_updates_worker(self, manual: bool) -> bool:
        """Return False when the check itself failed, so the caller retries sooner."""
        if not self._update_lock.acquire(blocking=False):
            return True
        ok = True
        try:
            release = check_latest_release(__version__)
            self._latest_release = release
            if release is not None:
                auto_install = (
                    not manual
                    and self._self_update_supported
                    and self.service.config.auto_install_updates
                )
                if auto_install:
                    self._start_install(release)
                else:
                    self._notify(
                        self._t(
                            "发现新版本 v{version}，可从托盘菜单一键安装更新。"
                            if self._self_update_supported
                            else "发现新版本 v{version}，可从托盘菜单打开下载页。",
                            version=release.version,
                        ),
                        self._t("发现新版本"),
                    )
            elif manual:
                self._notify(
                    self._t("当前已是最新版本 v{version}", version=__version__),
                    "Kiro IP Guard",
                )
        except Exception as exc:
            ok = False
            if manual:
                self._notify(self._t("无法检查更新：{error}", error=exc), "Kiro IP Guard")
            else:
                LOG.info("Automatic update check failed (retry in %d min): %s", _UPDATE_RETRY_SECONDS // 60, exc)
        finally:
            self._update_lock.release()
            try:
                self.icon.update_menu()
            except Exception:
                LOG.debug("Tray menu update failed", exc_info=True)
        return ok

    def _open_release(self, icon: pystray.Icon, item: MenuItem) -> None:
        if self._latest_release is not None:
            webbrowser.open(self._latest_release.html_url)

    def _install_or_open_release(self, icon: pystray.Icon, item: MenuItem) -> None:
        release = self._latest_release
        if release is None:
            return
        if self._self_update_supported:
            # Manual install: show the settings window with a progress bar.
            self._launch_settings(install_update=True)
        else:
            webbrowser.open(release.html_url)

    def _start_install(self, release: ReleaseInfo) -> None:
        """Automatic upgrade: install silently in the background, no window.

        Manual updates (Settings -> Update now, tray -> Install update) show the
        progress window with percentages instead. If a settings window is open,
        the user is told to click "Update now" there instead of replacing the
        executable behind it.
        """
        if self._installing:
            return
        process = self._settings_process
        if process is not None and process.poll() is None:
            self._notify(self._t("设置窗口已经打开，可在“启动与更新”页点击“立即更新”。"), "Kiro IP Guard")
            return
        self._start_silent_install(release)

    def _start_silent_install(self, release: ReleaseInfo) -> None:
        """Background install without a window (automatic upgrades, and the fallback
        when the progress window cannot be started)."""
        if self._installing:
            return
        self._installing = True
        threading.Thread(
            target=self._install_worker,
            args=(release,),
            name="update-installer",
            daemon=True,
        ).start()

    def _install_worker(self, release: ReleaseInfo) -> None:
        # Silent: no notification per stage, only when the new version is about to start.
        try:
            target = install_release(release, __version__)
        except Exception as exc:
            LOG.warning("Update installation failed: %s", exc)
            self._notify(
                self._t("自动安装更新失败：{error}。可从托盘菜单打开下载页手动更新。", error=exc),
                "Kiro IP Guard",
            )
            self._installing = False
            try:
                self.icon.update_menu()
            except Exception:
                LOG.debug("Tray menu update failed", exc_info=True)
            return

        installer = uses_installer(target)
        self._notify(
            self._t("正在后台静默升级到 v{version}，完成后自动重启。", version=release.version)
            if installer
            else self._t("已安装 v{version}，正在重启……", version=release.version),
            "Kiro IP Guard",
        )
        self._update_stop_event.set()
        self.service.stop()
        self._close_settings_window()
        if installer:
            # Setup.exe closes this process, upgrades in place and starts the new version.
            self.icon.stop()
            return
        try:
            launch_installed(target, arguments=["--after-update"])
        except Exception as exc:
            LOG.warning("Could not start the updated build: %s", exc)
            self._notify(
                self._t("新版本已安装，但无法自动启动：{error}。请手动重新打开程序。", error=exc),
                "Kiro IP Guard",
            )
        self.icon.stop()

    def _close_settings_window(self) -> None:
        """The settings window runs from the old executable; close it before restarting."""
        process = self._settings_process
        if process is None or process.poll() is not None:
            return
        try:
            process.terminate()
            process.wait(timeout=5)
        except Exception:
            LOG.debug("Could not close the settings window", exc_info=True)

    def _on_result(self, result: CheckResult) -> None:
        state = "idle" if result.compliant is None else ("ok" if result.compliant else "blocked")
        self.icon.icon = self._make_icon(state)
        self.icon.title = f"Kiro IP Guard - {result.message[:100]}"
        try:
            self.icon.update_menu()
        except Exception:
            LOG.debug("Tray menu is not ready", exc_info=True)
        if result.compliant is False or result.compliant is None:
            self._notify(result.message, "Kiro IP Guard")

    def _notify(self, message: str, title: str) -> None:
        try:
            self.icon.notify(message[:250], title)
        except Exception:
            LOG.debug("System notifications are unavailable", exc_info=True)

    def _exit(self, icon: pystray.Icon, item: MenuItem) -> None:
        self._update_stop_event.set()
        self.service.stop()
        self._close_settings_window()
        icon.stop()
