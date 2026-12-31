"""Kiro (IDE 1.x + CLI V3): `.kiro/` in a project, `~/.kiro/` for every project.

hooks     .kiro/hooks/*.json (v1: {"version": "v1", "hooks": [...]}), legacy IDE 0.x *.kiro.hook (when/then)
steering  .kiro/steering/**/*.md (front matter `inclusion`: always | fileMatch + fileMatchPattern | manual | auto)
skills    .kiro/skills/<name>/SKILL.md
mcp       .kiro/settings/mcp.json {"mcpServers": {name: {..., "disabled": true}}}
agents    .kiro/agents/*.md (front matter + prompt) or *.json
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .. import masking
from ..constants import LEGACY_TRIGGER
from ..model import Item
from .common import broken, files, md_item, mcp_items, read_json_file, skill_items

TOOLS = ["kiro"]


def collect(base: Path, scope: str) -> list[Item]:
    """Everything under one `.kiro` folder (a project's or ~/.kiro)."""
    if not base.is_dir():
        return []
    out: list[Item] = []
    out += hooks(base, scope)
    out += steering(base, scope)
    out += skill_items(base / "skills", TOOLS, scope)
    out += mcp(base, scope)
    out += agents(base, scope)
    return out


def hooks(base: Path, scope: str) -> list[Item]:
    out: list[Item] = []
    for f in files(base / "hooks", "*.json"):
        data, problem = read_json_file(f)
        if problem:
            out.append(broken("hook", TOOLS, scope, f, problem))
            continue
        if not isinstance(data, dict) or not isinstance(data.get("hooks"), list):
            out.append(broken("hook", TOOLS, scope, f, "不是 v1 hook 文件：缺少 \"hooks\" 数组"))
            continue
        for i, h in enumerate(data["hooks"]):
            if not isinstance(h, dict):
                continue
            out.append(_v1_item(h, f, i, scope, version=data.get("version")))
    for f in files(base / "hooks", "*.kiro.hook"):
        data, problem = read_json_file(f)
        if problem:
            out.append(broken("hook", TOOLS, scope, f, problem))
            continue
        out.append(_legacy_item(data if isinstance(data, dict) else {}, f, scope))
    return out


def _v1_item(h: dict[str, Any], f: Path, i: int, scope: str, *, version: Any) -> Item:
    action = h.get("action") if isinstance(h.get("action"), dict) else {}
    atype = str(action.get("type") or "")
    what = action.get("command") if atype == "command" else action.get("prompt")
    detail = {
        "file": f.name,
        "version": version,
        "trigger": h.get("trigger"),
        "matcher": h.get("matcher"),
        "action": atype,
        "command" if atype == "command" else "prompt": masking.mask_text(str(what or ""))[:2000],
        "timeout": h.get("timeout"),
        "description": h.get("description"),
        "confirm": bool(h.get("confirm")),
    }
    trig = str(h.get("trigger") or "?")
    m = h.get("matcher")
    return Item(
        kind="hook", tools=TOOLS, scope=scope, name=str(h.get("name") or "%s#%d" % (f.stem, i)), path=str(f),
        key=str(i), summary="%s%s → %s" % (trig, (" · %s" % m) if m else "", atype or "?"),
        enabled=h.get("enabled", True) is not False, toggle="kiro-enabled", detail=detail,
        secrets=masking.find_secrets(h), raw=masking.mask_obj(h),
    )


def _legacy_item(data: dict[str, Any], f: Path, scope: str) -> Item:
    when = data.get("when") if isinstance(data.get("when"), dict) else {}
    then = data.get("then") if isinstance(data.get("then"), dict) else {}
    old = str(when.get("type") or "")
    detail = {
        "file": f.name,
        "legacy_trigger": old,
        "trigger": LEGACY_TRIGGER.get(old),
        "patterns": when.get("patterns"),
        "toolTypes": when.get("toolTypes"),
        "action": then.get("type"),
        "prompt": masking.mask_text(str(then.get("prompt") or then.get("command") or ""))[:2000],
        "description": data.get("description"),
    }
    return Item(
        kind="hook", tools=TOOLS, scope=scope, name=str(data.get("name") or f.stem), path=str(f), key="legacy",
        summary="旧格式 %s → %s" % (old or "?", then.get("type") or "?"), enabled=data.get("enabled", True) is not False,
        toggle="kiro-enabled", legacy=True, detail=detail, secrets=masking.find_secrets(data), raw=masking.mask_obj(data),
        notes=["IDE 0.x 旧格式（.kiro.hook）：CLI V3 不读它，可以一键迁移成 v1"],
    )


def steering(base: Path, scope: str) -> list[Item]:
    out: list[Item] = []
    sdir = base / "steering"
    for f in files(sdir, "**/*.md"):
        rel = str(f.relative_to(sdir)).replace("\\", "/")
        it = md_item("steering", TOOLS, scope, f, rel[:-3] if rel.endswith(".md") else rel, base=sdir)
        inc = it.detail.get("inclusion") or ("always" if f.name != "AGENTS.md" else "always (AGENTS.md)")
        it.detail["inclusion"] = inc
        pat = it.detail.get("fileMatchPattern")
        pat_s = ", ".join(map(str, pat)) if isinstance(pat, list) else (str(pat) if pat else "")
        it.summary = ("%s%s · %s" % (inc, (" " + pat_s) if pat_s else "", it.summary)).strip(" ·")[:160]
        out.append(it)
    return out


def mcp(base: Path, scope: str) -> list[Item]:
    f = base / "settings" / "mcp.json"
    if not f.is_file():
        return []
    data, problem = read_json_file(f)
    if problem:
        return [broken("mcp", TOOLS, scope, f, problem)]
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    if servers is None:
        return [broken("mcp", TOOLS, scope, f, "缺少 \"mcpServers\"")]
    return mcp_items(servers, f, TOOLS, scope, toggle="kiro-mcp", editable=True)


def agents(base: Path, scope: str) -> list[Item]:
    out: list[Item] = []
    adir = base / "agents"
    for f in files(adir, "*.md"):
        it = md_item("agent", TOOLS, scope, f, f.stem)
        it.name = str(it.detail.get("name") or f.stem)
        out.append(it)
    for f in files(adir, "*.json"):
        data, problem = read_json_file(f)
        if problem:
            out.append(broken("agent", TOOLS, scope, f, problem))
            continue
        d = data if isinstance(data, dict) else {}
        detail = {
            "tools": d.get("tools"),
            "model": d.get("model"),
            "mcpServers": sorted((d.get("mcpServers") or {}).keys()) if isinstance(d.get("mcpServers"), dict) else None,
            "resources": d.get("resources"),
            "inline_hooks": _count_inline_hooks(d.get("hooks")),
            "includeMcpJson": d.get("includeMcpJson"),
        }
        it = Item(kind="agent", tools=TOOLS, scope=scope, name=str(d.get("name") or f.stem), path=str(f),
                  summary=str(d.get("description") or "")[:160], detail=detail, secrets=masking.find_secrets(d),
                  raw=masking.mask_obj(d))
        if detail["inline_hooks"]:
            it.notes.append("这个 agent 自带 %d 个 hook（写在 agent 文件里）" % detail["inline_hooks"])
        out.append(it)
    return out


def _count_inline_hooks(h: Any) -> int:
    if isinstance(h, list):
        return len(h)
    if isinstance(h, dict):
        return sum(len(v) if isinstance(v, list) else 1 for v in h.values())
    return 0
