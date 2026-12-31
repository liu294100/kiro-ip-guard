from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

from ip_guard import settings
from ip_guard.update import SETTINGS_EXIT_ALREADY_OPEN


class SettingsSingleWindowTests(unittest.TestCase):
    def test_second_settings_window_focuses_the_first(self) -> None:
        with (
            patch("ip_guard.settings.acquire_settings_window", return_value=False),
            patch("ip_guard.settings.focus_window_titled", return_value=True) as focus,
            patch("ip_guard.settings.tk.Tk") as tk_root,
        ):
            code = settings.run_settings(Path("config.json"))
        self.assertEqual(SETTINGS_EXIT_ALREADY_OPEN, code)
        focus.assert_called_once_with("Kiro IP Guard v")
        tk_root.assert_not_called()


if __name__ == "__main__":
    unittest.main()
