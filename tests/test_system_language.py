from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from ip_guard import i18n
from ip_guard.core import GuardConfig


class SystemLanguageTests(unittest.TestCase):
    def setUp(self) -> None:
        i18n.system_language.cache_clear()

    def tearDown(self) -> None:
        i18n.system_language.cache_clear()

    def test_default_follows_the_system(self) -> None:
        self.assertEqual("auto", GuardConfig().normalized().language)
        with patch("ip_guard.i18n.system_language", return_value="en"):
            self.assertEqual("en", i18n.effective_language("auto"))
        with patch("ip_guard.i18n.system_language", return_value="zh-CN"):
            self.assertEqual("zh-CN", i18n.effective_language(None))
            self.assertEqual("en", i18n.effective_language("en"))  # an explicit choice wins

    def _windows(self, lang_id: int) -> str:
        kernel32 = MagicMock()
        kernel32.GetUserDefaultUILanguage.return_value = lang_id
        windll = MagicMock(kernel32=kernel32)
        with patch("ip_guard.i18n.platform.system", return_value="Windows"), \
                patch("ctypes.windll", windll, create=True):
            i18n.system_language.cache_clear()
            return i18n.system_language()

    def test_windows_uses_the_ui_language(self) -> None:
        self.assertEqual("zh-CN", self._windows(0x0804))  # zh-CN
        self.assertEqual("zh-CN", self._windows(0x0404))  # zh-TW
        self.assertEqual("en", self._windows(0x0409))     # en-US, whatever the region format
        self.assertEqual("en", self._windows(0x0411))     # ja-JP -> English UI

    def test_environment_on_linux(self) -> None:
        with patch("ip_guard.i18n.platform.system", return_value="Linux"), \
                patch.dict("os.environ", {"LC_ALL": "", "LC_MESSAGES": "", "LANG": "zh_CN.UTF-8"}):
            self.assertEqual("zh-CN", i18n.system_language())


if __name__ == "__main__":
    unittest.main()
