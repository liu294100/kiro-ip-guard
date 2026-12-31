"""IDE 0.x `.kiro.hook` → v1 `.kiro/hooks/<name>.json` (kiro.dev/docs/ide/whats-new-v1/hooks).

  when.type      → trigger (constants.LEGACY_TRIGGER; userTriggered has no v1 form and is left alone)
  when.patterns  → matcher: the globs as one regex (file triggers match the file path)
  when.toolTypes → matcher: the tool categories joined with |
  then askAgent  → action {"type": "agent", "prompt"}; then runCommand → {"type": "command", "command"}
  enabled: false → enabled: false
The old file is removed in the same change (it is in the backup), so the hook does not run twice.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .constants import LEGACY_TRIGGER
from .textio import ParseError, dump_json, json_style, load_json, read_text, sha
from .writer import Change


class MigrateError(Exception):
    pass


def glob_to_regex(glob: str) -> str:
    g = glob.replace("\\", "/")
    out = []
    i = 0
    while i < len(g):
        c = g[i]
        if g.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
            continue
        if g.startswith("**", i):
            out.append(".*")
            i += 2
            continue
        if c == "*":
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        elif c == "{":
            j = g.find("}", i)
            if j > i:
                out.append("(?:" + "|".join(re.escape(x) for x in g[i + 1:j].split(",")) + ")")
                i = j + 1
                continue
            out.append(re.escape(c))
        else:
            out.append(re.escape(c))
        i += 1
    return "".join(out)


def convert(old: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """(the v1 hook entry, notes for the person to check)."""
    notes: list[str] = []
    when = old.get("when") if isinstance(old.get("when"), dict) else {}
    then = old.get("then") if isinstance(old.get("then"), dict) else {}
    wtype = str(when.get("type") or "")
    trig = LEGACY_TRIGGER.get(wtype)
    if not trig:
        if wtype == "userTriggered":
            raise MigrateError("手动触发（userTriggered）的 hook 在 v1 里没有对应写法：Kiro 建议改成 manual 的 steering 文件")
        raise MigrateError("不认识的触发方式：%s" % (wtype or "（空）"))
    entry: dict[str, Any] = {"name": str(old.get("name") or "migrated-hook")}
    if old.get("description"):
        entry["description"] = old["description"]
    entry["trigger"] = trig
    pats = when.get("patterns")
    tools = when.get("toolTypes")
    if isinstance(pats, list) and pats:
        rx = [glob_to_regex(str(p)) for p in pats]
        entry["matcher"] = "(?:%s)$" % "|".join(rx) if len(rx) > 1 else rx[0] + "$"
        notes.append("matcher 是从 glob %s 换成的正则，请核对" % ", ".join(map(str, pats)))
    elif isinstance(tools, list) and tools:
        entry["matcher"] = "|".join(str(t) for t in tools)
    ttype = str(then.get("type") or "")
    if ttype == "askAgent":
        entry["action"] = {"type": "agent", "prompt": str(then.get("prompt") or "")}
    elif ttype in ("runCommand", "shellCommand", "command"):
        entry["action"] = {"type": "command", "command": str(then.get("command") or then.get("prompt") or "")}
        if then.get("timeout"):
            entry["timeout"] = then["timeout"]
    else:
        raise MigrateError("不认识的动作：%s" % (ttype or "（空）"))
    if old.get("enabled") is False:
        entry["enabled"] = False
    return entry, notes


def target_for(legacy: Path) -> Path:
    stem = legacy.name[: -len(".kiro.hook")] if legacy.name.endswith(".kiro.hook") else legacy.stem
    t = legacy.with_name(stem + ".json")
    n = 2
    while t.exists():
        t = legacy.with_name("%s-v1%s.json" % (stem, "" if n == 2 else "-%d" % n))
        n += 1
    return t


def plan(legacy: Path) -> tuple[list[Change], list[str], str]:
    """The changes that migrate one legacy file: create the v1 file, delete the old one."""
    text = read_text(legacy)
    try:
        old = load_json(text)
    except ParseError as exc:
        raise MigrateError(str(exc)) from None
    if not isinstance(old, dict):
        raise MigrateError("不是一个 hook 对象")
    entry, notes = convert(old)
    target = target_for(legacy)
    new_text = dump_json({"version": "v1", "hooks": [entry]}, json_style(text))  # same indent and line ends as before
    changes = [Change(str(target), new_text, None, "create"), Change(str(legacy), None, sha(text), "delete")]
    return changes, notes, str(target)
