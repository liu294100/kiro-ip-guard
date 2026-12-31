from __future__ import annotations

import ast
import io
import json
import random
import re
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from tkinter import ttk
from unittest.mock import MagicMock, patch

from ip_guard import features, feedback, model_trace, settings, tray
from ip_guard.__main__ import build_parser
from ip_guard.i18n import EN_TRANSLATIONS
from ip_guard.modeltrace import bank
from ip_guard.resources import request_model_trace


class BankTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.current = bank.load(self.directory)

    def update(self, data: bytes):
        response = io.BytesIO(data)
        response.geturl = lambda: bank.BANK_URL
        with patch("urllib.request.urlopen", return_value=response) as fetch:
            result = bank.update(self.directory, self.current)
        request = fetch.call_args.args[0]
        self.assertEqual(bank.BANK_URL, request.full_url)
        self.assertIsNone(request.data)
        return result

    def test_newer_bank_is_validated_and_retained_on_failure(self):
        self.assertTrue(bank.update_due(self.directory))
        newer = dict(self.current, built_at="2030-01-01T00:00:00+00:00")
        self.current = self.update(json.dumps(newer).encode())
        self.assertFalse(bank.update_due(self.directory))
        self.assertEqual(newer["built_at"], bank.load(self.directory)["built_at"])
        path = self.directory / bank.BUNDLED.name
        original = path.read_bytes()
        self.assertIs(self.current, self.update(bank.BUNDLED.read_bytes()))
        invalid = dict(newer, built_at="2031-01-01T00:00:00+00:00", v6_portable=dict(newer["v6_portable"], pvs=[]))
        for data in (b"not-json", json.dumps(invalid).encode(), json.dumps(dict(newer, schema="future")).encode()):
            with self.assertRaises((ValueError, IndexError)):
                self.update(data)
            self.assertEqual(original, path.read_bytes())
        path.write_bytes(b"truncated")
        self.assertNotEqual(newer["built_at"], bank.load(self.directory)["built_at"])

    def test_rejects_missing_short_or_excessive_responses(self):
        tasks = bank.fingerprint.generate_challenges()
        self.assertEqual(3, len({task["prompt"] for task in tasks}))
        for bad in ("", "123, 456", "1 " * 1100, "5" * 40000):
            with self.assertRaises(bank.InvalidAnswer) as error:
                bank.analyze(self.current, tasks, ["12 " * 330, bad, "15 " * 330])
            self.assertEqual(1, error.exception.args[0])


class IntegrationTests(unittest.TestCase):
    def test_every_ui_string_is_translated(self):
        for module in (model_trace, feedback):
            tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and re.search("[一-龥]", node.value):
                    self.assertIn(node.value, EN_TRANSLATIONS)
                    fields = r"\{[^}]+\}"
                    self.assertCountEqual(re.findall(fields, node.value), re.findall(fields, EN_TRANSLATIONS[node.value]))

    def test_build_switch(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "build_feat.cfg"
            for value, expected in [("false", False), ("true", True)]:
                path.write_text(f"[features]\nmodel_trace = {value}\n", encoding="utf-8")
                self.assertEqual(expected, features.read_model_trace(path))
            path.write_text("[features]\nmodel_trace = typo\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                features.read_model_trace(path)

    def test_tray_uses_native_window_and_obeys_build_switch(self):
        service = MagicMock()
        service.config.language = "zh-CN"
        with patch("ip_guard.tray.pystray.Icon"), patch.object(features, "MODEL_TRACE", True):
            app = tray.TrayApplication(service)
            items = [i for i in app._build_menu().items if i is not tray.Menu.SEPARATOR]
            self.assertEqual(["模型检测（ModelTrace）", "退出"], [i.text for i in items[-2:]])
            self.assertEqual(["打开设置…"], [item.text for item in items if item.default])
            with patch.object(app, "_launch_settings") as launch, patch("webbrowser.open") as opened:
                items[-2](app.icon)
            launch.assert_called_once_with(model_trace=True)
            opened.assert_not_called()
            self.assertTrue(build_parser().parse_args(["--model-trace"]).model_trace)
            service.config.language = "en"
            self.assertEqual("Model check (ModelTrace)", items[-2].text)
        with patch.object(features, "MODEL_TRACE", False):
            self.assertFalse(any("ModelTrace" in i.text for i in app._build_menu().items))
            self.assertFalse(hasattr(build_parser().parse_args([]), "model_trace"))


class NativePageTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError:
            self.skipTest("no display")
        self.root.attributes("-alpha", 0)
        self.addCleanup(self.close_window)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = Path(tmp.name) / "config.json"

    def close_window(self):
        # Cancel Tcl timers, leaving each registered command for its owning widget to delete.
        for handle in self.root.tk.call("after", "info"):
            self.root.tk.call("after", "cancel", handle)
        self.root.destroy()

    def window(self, enabled=True):
        with (
            patch.object(features, "MODEL_TRACE", enabled),
            patch("ip_guard.ai_pages.AIConfigController"),
            patch("ip_guard.settings.is_autostart_installed", return_value=False),
            patch.object(self.root, "winfo_screenheight", return_value=700),
            patch.object(self.root, "winfo_screenwidth", return_value=1040),
        ):
            win = settings.SettingsWindow(self.root, self.config, settings.GuardConfig(language="zh-CN", check_updates=False))
            self.root.update_idletasks()
            return win

    def wait_for(self, ready):
        deadline = time.monotonic() + 12
        while not ready():
            self.root.update()
            self.assertLess(time.monotonic(), deadline, "worker did not finish")
            time.sleep(0.01)

    def test_model_check_last_in_ai_and_offline_analysis(self):
        with patch("webbrowser.open") as opened, patch("urllib.request.urlopen") as network:
            win = self.window()
            self.assertEqual(["ai_settings", "tool_modeltrace"], list(win.nav._items)[-2:])
            self.assertIsNone(win._model_page)
            with patch("ip_guard.resources.focus_window_titled"):
                self.assertTrue(request_model_trace(self.config))
            win.watch_model_trace_requests()
            self.assertEqual("tool_modeltrace", win._current_page)
            page = win._model_page
            self.wait_for(lambda: page.bank is not None)
            self.assertEqual(3, len(page.challenges))
            page.analyze_button.invoke()
            self.wait_for(lambda: not page.analyze_button.instate(["disabled"]))
            self.assertIn("第 1 题", win.status.get())
            rng = random.Random(66)
            for text in page.answers:
                text.insert("1.0", " ".join(str(rng.randint(1, 355)) for _ in range(320)))
            self.root.update()
            page.analyze_button.invoke()
            self.wait_for(lambda: page.tabs.index("current") == 3)
            self.assertEqual(len(page.bank["models"]), len(page.ranking.get_children()))
            self.assertIn("暂不归因", page.verdict.cget("text"))
            self.assertIn("97.28%", page.details.cget("text"))
            page.answers[0].delete("1.0", "end")
            self.root.update()
            self.assertFalse(page.ranking.get_children())
            opened.assert_not_called()
            network.assert_not_called()

    def test_feedback_pinned_without_model_trace_and_requires_both_checks(self):
        win = self.window(False)
        self.assertNotIn("tool_modeltrace", win.nav._items)
        self.assertNotIn("tool_modeltrace", win._pages)
        pin = win._pinned_nav
        win._menu_canvas.yview_moveto(1)
        self.root.update_idletasks()
        self.assertEqual(pin.master.winfo_height(), pin.winfo_y() + pin.winfo_height())
        pin._items["tool_feedback"]["label"].event_generate("<Button-1>")
        self.assertEqual(win._current_page, "tool_feedback")
        page = win._pages["tool_feedback"][1]
        checks = [c for frame in page.winfo_children() for c in frame.winfo_children() if isinstance(c, ttk.Checkbutton)]
        button, = [c for c in page.winfo_children() if isinstance(c, ttk.Button)]
        self.assertEqual(len(checks), 2)
        self.assertIn("Guard.check", str(ttk.Style(self.root).layout("TCheckbutton")))
        with patch("webbrowser.open", return_value=True) as opened:
            button.invoke()
            checks[0].invoke()
            button.invoke()
            opened.assert_not_called()
            checks[1].invoke()
            button.invoke()
            opened.assert_called_once_with("https://github.com/liu294100/kiro-ip-guard/issues")
            checks[0].invoke()
            self.assertTrue(button.instate(["disabled"]))


if __name__ == "__main__":
    unittest.main()
