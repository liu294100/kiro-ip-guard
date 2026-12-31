from __future__ import annotations

import ast
import re
import unittest
from pathlib import Path

from ip_guard.aitools import crossmigrate
from ip_guard.aitools.constants import KIND_LABEL
from ip_guard.i18n import EN_TRANSLATIONS

ROOT = Path(__file__).resolve().parents[1]
CJK = re.compile(r"[\u4e00-\u9fff]")
PLACEHOLDER = re.compile(r"%[sd]|\{\w+\}")


def _ui_texts() -> list[str]:
    tree = ast.parse((ROOT / "ip_guard" / "ai_pages.py").read_text(encoding="utf-8"))
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "T" and node.args:
            arg = node.args[0]
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                out.append(arg.value)
    for node in ast.walk(tree):  # page TITLE / HINT class attributes, translated where they are shown
        if isinstance(node, ast.ClassDef):
            for stmt in node.body:
                if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str) \
                        and any(getattr(t, "id", "") in ("TITLE", "HINT") for t in stmt.targets):
                    out.append(stmt.value.value)
    cm_tree = ast.parse((ROOT / "ip_guard" / "aitools" / "crossmigrate.py").read_text(encoding="utf-8"))
    for node in ast.walk(cm_tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "_t" and node.args:
            arg = node.args[0]
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                out.append(arg.value)
    out += ["错误", "注意", "提示", "全局", "项目", "本机", "用户", "全部"]
    out += list(KIND_LABEL.values()) + list(crossmigrate.KIND_LABEL.values())
    for info in crossmigrate.SOURCES.values():
        out += [info["label"], info["global"], info["project"]]
    return [t for t in dict.fromkeys(out) if CJK.search(t)]


class AiPagesI18nTests(unittest.TestCase):
    def test_every_ai_page_text_has_english(self) -> None:
        missing = [t for t in _ui_texts() if t not in EN_TRANSLATIONS]
        self.assertEqual([], missing)

    def test_placeholders_keep_their_order(self) -> None:
        for text in _ui_texts():
            with self.subTest(text=text):
                self.assertEqual(PLACEHOLDER.findall(text), PLACEHOLDER.findall(EN_TRANSLATIONS[text]))

    def test_no_chinese_literal_outside_translation(self) -> None:
        tree = ast.parse((ROOT / "ip_guard" / "ai_pages.py").read_text(encoding="utf-8"))
        wrapped = {id(n.args[0]) for n in ast.walk(tree)
                   if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "T" and n.args}
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and any(getattr(t, "id", "") in ("TITLE", "HINT") for t in node.targets):
                wrapped.add(id(node.value))
        loose = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and CJK.search(node.value):
                if id(node) not in wrapped and node.col_offset > 0 and not node.value.startswith(("\n", "AI 配置 pages")):
                    loose.append(node.value)
        # module-level label tables are translated where they are shown
        self.assertEqual([], [t for t in loose if t not in {"错误", "注意", "提示", "全局", "项目", "本机", "用户", "全部"}])


if __name__ == "__main__":
    unittest.main()
