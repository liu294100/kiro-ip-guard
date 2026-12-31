"""Codex: `$CODEX_HOME` (default ~/.codex) for the user, `.codex/` and AGENTS.md in a (trusted) project.

hooks     hooks.json (same shape as Claude Code's), and [hooks] inline in config.toml (read only here)
steering  AGENTS.md / AGENTS.override.md (project root and CODEX_HOME)
skills    <CODEX_HOME>/skills, ~/.agents/skills, project .agents/skills and .codex/skills: <name>/SKILL.md
mcp       config.toml [mcp_servers.<name>] (read only here: TOML is edited as a whole file)
agents    config.toml [profiles.<name>]
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .. import masking
from ..model import Item
from ..textio import ParseError, load_toml, read_text
from .common import broken, event_hook_items, md_item, mcp_items, read_json_file, skill_items

TOOLS = ["codex"]


def codex_home(home: Path) -> Path:
    env = os.environ.get("CODEX_HOME")
    return Path(env) if env else home / ".codex"


def collect_global(home: Path) -> list[Item]:
    ch = codex_home(home)
    out: list[Item] = []
    out += _layer(ch, "global")
    for name in ("AGENTS.md", "AGENTS.override.md"):
        f = ch / name
        if f.is_file():
            out.append(md_item("steering", TOOLS, "global", f, "~/.codex/" + name))
    out += skill_items(ch / "skills", TOOLS, "global")
    out += skill_items(home / ".agents" / "skills", TOOLS, "global")
    return out


def collect_project(root: Path) -> list[Item]:
    out: list[Item] = []
    out += _layer(root / ".codex", "project")
    f = root / "AGENTS.override.md"
    if f.is_file():
        out.append(md_item("steering", TOOLS, "project", f, "AGENTS.override.md"))
    out += skill_items(root / ".agents" / "skills", TOOLS, "project")
    out += skill_items(root / ".codex" / "skills", TOOLS, "project")
    return out


def _layer(base: Path, scope: str) -> list[Item]:
    out: list[Item] = []
    hj = base / "hooks.json"
    if hj.is_file():
        data, problem = read_json_file(hj)
        if problem:
            out.append(broken("hook", TOOLS, scope, hj, problem))
        else:
            items = event_hook_items(data, hj, TOOLS, scope)
            for it in items:
                it.notes.append("Codex 只跑你在 /hooks 里信任过的 hook；停用再启用后内容不变，不用重新信任")
            out += items
    ct = base / "config.toml"
    if ct.is_file():
        out += _config_toml(ct, scope)
    return out


def _config_toml(f: Path, scope: str) -> list[Item]:
    try:
        data = load_toml(read_text(f))
    except ParseError as exc:
        return [broken("mcp", TOOLS, scope, f, str(exc))]
    except OSError as exc:
        return [broken("mcp", TOOLS, scope, f, "打不开：%s" % exc.strerror)]
    out: list[Item] = []
    out += mcp_items(data.get("mcp_servers"), f, TOOLS, scope, toggle=None, editable=True, disabled_key=None,
                     enabled_key="enabled")
    inline = event_hook_items({"hooks": data.get("hooks")} if isinstance(data.get("hooks"), dict) else {}, f, TOOLS,
                              scope, toggle=None)
    for it in inline:
        it.notes.append("写在 config.toml 的 [hooks] 里：在原文件里改")
    out += inline
    profiles = data.get("profiles")
    if isinstance(profiles, dict):
        for name, prof in profiles.items():
            if not isinstance(prof, dict):
                continue
            summary = " · ".join(str(prof[k]) for k in ("model", "approval_policy", "sandbox_mode") if prof.get(k))
            out.append(Item(kind="agent", tools=TOOLS, scope=scope, name=str(name), path=str(f), key="profile:%s" % name,
                            summary=summary or "profile", detail=masking.mask_obj(prof), raw={str(name): masking.mask_obj(prof)},
                            notes=["Codex profile：codex --profile %s" % name]))
    return out


def toml_secrets(f: Path) -> list[str]:
    try:
        data: Any = load_toml(read_text(f))
    except (ParseError, OSError):
        return []
    return masking.find_secrets(data)
