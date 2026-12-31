from __future__ import annotations

import importlib.util
import re
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from ip_guard.aitools import crossmigrate as cm

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("demo_env", ROOT / "scripts" / "docs" / "demo_env.py")
demo_env = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(demo_env)  # type: ignore[union-attr]


class DocsScreenshotTests(unittest.TestCase):
    def test_demo_screenshots_are_not_blank_or_clipped(self) -> None:
        for name in ("ai-history", "ai-mcp-hub", "ai-migrate", "ai-migrate-diff", "tool-model-check"):
            with self.subTest(name=name), Image.open(ROOT / "docs" / "images" / f"{name}.png") as image:
                self.assertGreaterEqual(image.width, 560)
                self.assertGreaterEqual(image.height, 360)
                rgb = image.convert("RGB")
                self.assertEqual((0, 0, *rgb.size), rgb.getbbox())
                self.assertIsNone(rgb.getcolors(64), "Expected a rendered window, not a blank capture")


class DocsDemoEnvTests(unittest.TestCase):
    """The README screenshots are taken from this demo environment; keep it in step with the code."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.p = demo_env.build(Path(self._tmp.name) / "demo")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_rebuild_is_clean(self) -> None:
        stray = self.p["home"] / "stray.txt"
        stray.write_text("x", encoding="utf-8")
        demo_env.build(self.p["home"].parent)
        self.assertFalse(stray.exists())

    def test_global_tools_are_detected(self) -> None:
        found = cm.detect(None, self.p["home"])
        for tool in ("claude", "codex", "copilot", "dsh", "pi"):
            self.assertTrue(found[tool], tool)

    def test_global_migration_has_new_same_and_different(self) -> None:
        cands = [c for c in cm.plan(cm.ALL_SOURCES, None, self.p["home"]) if not c.info_only]
        kinds = {c.kind for c in cands}
        self.assertTrue({"steering", "skill", "mcp", "hook", "agent"} <= kinds, kinds)
        self.assertTrue(any(not c.exists for c in cands))
        self.assertTrue(any(c.exists and c.same for c in cands))   # release-notes skill
        self.assertTrue(any(c.exists and not c.same for c in cands))  # reviewer agent -> "Show diff"

    def test_projects_are_detected(self) -> None:
        roots = {p.name: p for p in (self.p["projects"] / n for n in demo_env.PROJECTS)}
        self.assertTrue(cm.detect(roots["web-shop"], self.p["home"])["claude"])
        self.assertTrue(cm.detect(roots["payments-api"], self.p["home"])["copilot"])
        self.assertTrue(cm.detect(roots["payments-api"], self.p["home"])["opencode"])
        self.assertTrue(cm.detect(roots["mobile-app"], self.p["home"])["antigravity"])

    def test_only_documentation_addresses_and_no_personal_paths_or_emails(self) -> None:
        files = demo_env.files()
        text = "\n".join([*files, *files.values()])
        ips = re.findall(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", text)
        self.assertEqual([], [ip for ip in ips if not ip.startswith(("198.51.100.", "203.0.113.", "192.0.2.", "127."))])
        self.assertNotRegex(text, r"(?i)\b[a-z]:[\\/]|/(?:Users|home)/[^/\s]+/")
        self.assertNotRegex(text, r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}\b")


if __name__ == "__main__":
    unittest.main()
