from __future__ import annotations

import os
import plistlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ip_guard.autostart import (
    AUTOSTART_FLAG,
    WINDOWS_RUN_LOCATION,
    autostart_path,
    install_autostart,
    is_autostart_installed,
    remove_autostart,
)


class AutostartTests(unittest.TestCase):
    def test_windows_source_mode_uses_pythonw_and_can_be_removed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            python = root / "venv" / "Scripts" / "python.exe"
            pythonw = python.with_name("pythonw.exe")
            python.parent.mkdir(parents=True)
            python.touch()
            pythonw.touch()
            config = root / "config.json"

            with (
                patch("ip_guard.autostart.platform.system", return_value="Windows"),
                patch.dict(os.environ, {"APPDATA": str(root / "AppData")}),
                patch.object(sys, "executable", str(python)),
            ):
                destination = install_autostart(config)
                content = destination.read_text(encoding="utf-8")
                self.assertIn(str(pythonw.resolve()), content)
                self.assertIn("-m ip_guard", content)
                self.assertIn(AUTOSTART_FLAG, content)
                self.assertTrue(is_autostart_installed())
                self.assertEqual(destination, remove_autostart())
                self.assertFalse(destination.exists())

    def test_windows_frozen_mode_uses_run_key_and_replaces_legacy_script(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "Kiro IP Guard" / "KiroIPGuard.exe"
            executable.parent.mkdir(parents=True)
            executable.touch()
            config = root / "config.json"
            registry: dict[str, str] = {}

            with (
                patch("ip_guard.autostart.platform.system", return_value="Windows"),
                patch.dict(os.environ, {"APPDATA": str(root / "AppData")}),
                patch.object(sys, "executable", str(executable)),
                patch.object(sys, "frozen", True, create=True),
                patch("ip_guard.autostart._read_run_value", side_effect=lambda: registry.get("value")),
                patch("ip_guard.autostart._write_run_value", side_effect=lambda command: registry.__setitem__("value", command)),
                patch("ip_guard.autostart._delete_run_value", side_effect=lambda: registry.pop("value", None)),
            ):
                legacy = autostart_path("Windows")
                legacy.parent.mkdir(parents=True)
                legacy.write_text("@echo off\r\n", encoding="utf-8")

                destination = install_autostart(config)
                self.assertEqual(WINDOWS_RUN_LOCATION, str(destination))
                command = registry["value"]
                self.assertIn(f'"{executable.resolve()}"', command)
                self.assertIn(AUTOSTART_FLAG, command)
                self.assertIn("--config", command)
                self.assertNotIn("_MEI", command)
                self.assertFalse(legacy.exists())
                self.assertTrue(is_autostart_installed())

                remove_autostart()
                self.assertNotIn("value", registry)
                self.assertFalse(is_autostart_installed())

    def test_macos_source_mode_writes_launch_agent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            python = root / ".venv" / "bin" / "python"
            python.parent.mkdir(parents=True)
            python.touch()
            config = root / "config.json"

            with (
                patch("ip_guard.autostart.platform.system", return_value="Darwin"),
                patch("ip_guard.autostart.Path.home", return_value=root),
                patch.object(sys, "executable", str(python)),
            ):
                destination = install_autostart(config)
                with destination.open("rb") as stream:
                    payload = plistlib.load(stream)
                self.assertEqual("com.local.kiro-ip-guard", payload["Label"])
                self.assertEqual(str(python.resolve()), payload["ProgramArguments"][0])
                self.assertIn("-m", payload["ProgramArguments"])
                self.assertIn(AUTOSTART_FLAG, payload["ProgramArguments"])
                self.assertTrue(payload["RunAtLoad"])


if __name__ == "__main__":
    unittest.main()
