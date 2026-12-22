from __future__ import annotations

import ast
import unittest
from pathlib import Path

TRAY = Path(__file__).resolve().parents[1] / "ip_guard" / "tray.py"


class TrayMenuActionTests(unittest.TestCase):
    """pystray only accepts menu actions with 0, 1 or 2 parameters (icon, item).

    A handler with a third parameter, even one with a default value, makes
    pystray raise ValueError while building the menu, so the app crashes on
    start. This test reads tray.py directly and does not need pystray.
    """

    def test_menu_handlers_take_at_most_icon_and_item(self) -> None:
        tree = ast.parse(TRAY.read_text(encoding="utf-8"))
        methods = {
            node.name: node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef)
        }
        handlers: set[str] = set()
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "MenuItem"):
                continue
            if len(node.args) < 2:
                continue
            action = node.args[1]
            if (
                isinstance(action, ast.Attribute)
                and isinstance(action.value, ast.Name)
                and action.value.id == "self"
            ):
                handlers.add(action.attr)

        self.assertIn("_open_settings", handlers)
        for name in sorted(handlers):
            with self.subTest(handler=name):
                self.assertIn(name, methods, f"menu handler {name} is not defined")
                args = methods[name].args
                count = len(args.posonlyargs) + len(args.args) - 1  # minus self
                self.assertLessEqual(
                    count, 2, f"{name} has {count} parameters; pystray allows at most 2"
                )


if __name__ == "__main__":
    unittest.main()
