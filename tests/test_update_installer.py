from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from ip_guard import tray, update
from ip_guard.update import ReleaseInfo


class InstallerDetectionTests(unittest.TestCase):
    def test_installer_asset_name(self) -> None:
        self.assertEqual("KiroIPGuard-Windows-x64-Setup-v1.9.1.exe", update.installer_asset_name("1.9.1", "AMD64"))
        self.assertEqual("KiroIPGuard-Windows-arm64-Setup-v2.0.exe", update.installer_asset_name("2.0", "ARM64"))
        self.assertIsNone(update.installer_asset_name("1.0", "mips"))

    def test_uses_installer_needs_uninstaller_next_to_exe(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            exe = Path(directory) / "KiroIPGuard.exe"
            exe.touch()
            with patch("ip_guard.update.platform.system", return_value="Windows"):
                self.assertFalse(update.uses_installer(exe))
                (Path(directory) / "unins000.exe").touch()
                self.assertTrue(update.uses_installer(exe))
            with patch("ip_guard.update.platform.system", return_value="Darwin"):
                self.assertFalse(update.uses_installer(exe))


class SilentSetupTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.exe = self.root / "app" / "KiroIPGuard.exe"
        self.exe.parent.mkdir()
        self.exe.write_bytes(b"old")
        (self.exe.parent / "unins000.exe").touch()
        self.setup_bytes = b"new setup"
        self.release = ReleaseInfo(version="9.9.9", html_url="https://example/r", tag="v9.9.9")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _fake_download(self, digest: str):
        def download(url, destination, user_agent, timeout, on_bytes=None):
            if url.endswith("SHA256SUMS"):
                destination.write_text(f"{digest}  KiroIPGuard-Windows-x64-Setup-v9.9.9.exe\n", encoding="utf-8")
            else:
                self.assertIn("/v9.9.9/KiroIPGuard-Windows-x64-Setup-v9.9.9.exe", url)
                destination.write_bytes(self.setup_bytes)
                if on_bytes:
                    on_bytes(len(self.setup_bytes), len(self.setup_bytes))
        return download

    def _patches(self, digest: str):
        return (
            patch("ip_guard.update._current_target", return_value=self.exe),
            patch("ip_guard.update.can_self_update", return_value=True),
            patch("ip_guard.update.platform.system", return_value="Windows"),
            patch("ip_guard.update.platform.machine", return_value="AMD64"),
            patch("ip_guard.update.tempfile.gettempdir", return_value=str(self.root / "tmp")),
            patch("ip_guard.update._download", side_effect=self._fake_download(digest)),
            patch("ip_guard.update.subprocess.Popen"),
        )

    def test_downloads_verifies_and_starts_setup_silently(self) -> None:
        digest = hashlib.sha256(self.setup_bytes).hexdigest()
        stages: list[str] = []
        p = self._patches(digest)
        with p[0], p[1], p[2], p[3], p[4], p[5], p[6] as popen:
            target = update.install_release(self.release, "1.9.0", progress=stages.append)
        self.assertEqual(self.exe, target)
        self.assertEqual(["download", "verify", "install"], stages)
        self.assertEqual(b"old", self.exe.read_bytes())  # the installer replaces it, not the app
        command = popen.call_args.args[0]
        self.assertTrue(command[0].endswith("KiroIPGuard-Windows-x64-Setup-v9.9.9.exe"))
        for flag in ("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/restartapp=1"):
            self.assertIn(flag, command)

    def test_checksum_mismatch_does_not_start_setup(self) -> None:
        p = self._patches("0" * 64)
        with p[0], p[1], p[2], p[3], p[4], p[5], p[6] as popen:
            with self.assertRaises(RuntimeError):
                update.install_release(self.release, "1.9.0")
        popen.assert_not_called()
        self.assertFalse((self.root / "tmp" / "kiro-ip-guard-update" / "9.9.9" / "KiroIPGuard-Windows-x64-Setup-v9.9.9.exe").exists())


def _bare_tray() -> tray.TrayApplication:
    app = tray.TrayApplication.__new__(tray.TrayApplication)
    app.service = MagicMock()
    app.service.config.language = "zh-CN"
    app.icon = MagicMock()
    app._installing = False
    app._settings_process = None
    app._update_stop_event = MagicMock()
    app._notify = MagicMock()
    return app


class TrayUpgradeTests(unittest.TestCase):
    release = ReleaseInfo(version="9.9.9", html_url="https://example/r")

    def test_automatic_upgrade_is_silent(self) -> None:
        app = _bare_tray()
        with patch.object(app, "_start_silent_install") as silent, patch.object(app, "_launch_settings") as window:
            app._start_install(self.release)
        silent.assert_called_once_with(self.release)
        window.assert_not_called()

    def test_automatic_upgrade_waits_for_open_settings_window(self) -> None:
        app = _bare_tray()
        app._settings_process = MagicMock()
        app._settings_process.poll.return_value = None
        with patch.object(app, "_start_silent_install") as silent:
            app._start_install(self.release)
        silent.assert_not_called()
        app._notify.assert_called_once()

    def test_manual_install_shows_progress_window(self) -> None:
        app = _bare_tray()
        app._latest_release = self.release
        app._self_update_supported = True
        with patch.object(app, "_launch_settings") as window:
            app._install_or_open_release(None, None)
        window.assert_called_once_with(install_update=True)

    def test_installer_copy_exits_and_lets_setup_restart(self) -> None:
        app = _bare_tray()
        with (
            patch("ip_guard.tray.install_release", return_value=Path("C:/x/KiroIPGuard.exe")),
            patch("ip_guard.tray.uses_installer", return_value=True),
            patch("ip_guard.tray.launch_installed") as launch,
        ):
            app._install_worker(self.release)
        launch.assert_not_called()
        app.icon.stop.assert_called_once()
        app.service.stop.assert_called_once()

    def test_portable_copy_restarts_itself_after_update(self) -> None:
        app = _bare_tray()
        target = Path("C:/x/KiroIPGuard.exe")
        with (
            patch("ip_guard.tray.install_release", return_value=target),
            patch("ip_guard.tray.uses_installer", return_value=False),
            patch("ip_guard.tray.launch_installed") as launch,
        ):
            app._install_worker(self.release)
        launch.assert_called_once_with(target, arguments=["--after-update"])
        app.icon.stop.assert_called_once()


if __name__ == "__main__":
    unittest.main()
