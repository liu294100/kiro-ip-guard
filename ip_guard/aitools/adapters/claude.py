"""Claude Code: `.claude/` and the CLAUDE.md files in a project, `~/.claude/` and `~/.claude.json` for the user.

hooks     settings.json / settings.local.json  {"hooks": {Event: [{matcher, hooks: [...]}]}}
steering  CLAUDE.md, .claude/CLAUDE.md, CLAUDE.local.md, .claude/rules/**/*.md, ~/.claude/CLAUDE.md
skills    .claude/skills/<name>/SKILL.md, ~/.claude/skills/<name>/SKILL.md
mcp       project .mcp.json {"mcpServers"}; user and per-project (local) servers in ~/.claude.json (read only here:
          that file is Claude Code's own state, rewritten while it runs)
agents    .claude/agents/*.md, ~/.claude/agents/*.md
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..model import Item
from ..textio import norm
from .common import broken, event_hook_items, files, md_item, mcp_items, read_json_file, skill_items

TOOLS = ["claude"]


def collect_project(root: Path) -> list[Item]:
    out: list[Item] = []
    cdir = root / ".claude"
    for name in ("settings.json", "settings.local.json"):
        out += _settings_hooks(cdir / name, "project")
    for f in (root / "CLAUDE.md", cdir / "CLAUDE.md", root / "CLAUDE.local.md"):
        if f.is_file():
            out.append(md_item("steering", TOOLS, "project", f, str(f.relative_to(root)).replace("\\", "/")))
    out += _rules(cdir / "rules", "project")
    out += skill_items(cdir / "skills", TOOLS, "project")
    out += _agents(cdir / "agents", "project")
    out += _mcp_json(root)
    return out


def collect_global(home: Path) -> list[Item]:
    out: list[Item] = []
    cdir = home / ".claude"
    out += _settings_hooks(cdir / "settings.json", "global")
    f = cdir / "CLAUDE.md"
    if f.is_file():
        out.append(md_item("steering", TOOLS, "global", f, "~/.claude/CLAUDE.md"))
    out += _rules(cdir / "rules", "global")
    out += skill_items(cdir / "skills", TOOLS, "global")
    out += _agents(cdir / "agents", "global")
    data = _claude_json(home)
    if isinstance(data, dict):
        out += mcp_items(data.get("mcpServers"), home / ".claude.json", TOOLS, "global", toggle=None, editable=False,
                         disabled_key=None, key_prefix="user:")
    return out


def local_mcp(home: Path, root: Path) -> list[Item]:
    """Servers `claude mcp add` (local scope) recorded for this one project inside ~/.claude.json."""
    data = _claude_json(home)
    projects = data.get("projects") if isinstance(data, dict) else None
    if not isinstance(projects, dict):
        return []
    want = norm(root).lower()
    for key, proj in projects.items():
        if norm(key).lower() == want and isinstance(proj, dict):
            items = mcp_items(proj.get("mcpServers"), home / ".claude.json", TOOLS, "project", toggle=None,
                              editable=False, disabled_key=None, key_prefix="local:%s:" % want)
            for it in items:
                it.notes.append("local 范围：只记在 ~/.claude.json 里，只对这个项目生效")
            return items
    return []


_CJ_CACHE: dict[str, tuple[float, Any]] = {}


def _claude_json(home: Path) -> Any:
    f = home / ".claude.json"
    try:
        mtime = f.stat().st_mtime
    except OSError:
        return None
    hit = _CJ_CACHE.get(str(f))
    if hit and hit[0] == mtime:
        return hit[1]
    data, _problem = read_json_file(f)
    _CJ_CACHE[str(f)] = (mtime, data)
    return data


def _settings_hooks(f: Path, scope: str) -> list[Item]:
    if not f.is_file():
        return []
    data, problem = read_json_file(f)
    if problem:
        return [broken("hook", TOOLS, scope, f, problem)]
    items = event_hook_items(data, f, TOOLS, scope)
    if isinstance(data, dict) and data.get("disableAllHooks") is True:
        for it in items:
            it.enabled = False
            it.toggle = None
            it.notes.append("这个文件写了 disableAllHooks: true，里面的 hook 都不会跑")
    return items


def _rules(base: Path, scope: str) -> list[Item]:
    return [md_item("steering", TOOLS, scope, f, "rules/" + str(f.relative_to(base)).replace("\\", "/")[:-3], base=base)
            for f in files(base, "**/*.md")]


def _agents(base: Path, scope: str) -> list[Item]:
    out = []
    for f in files(base, "*.md"):
        it = md_item("agent", TOOLS, scope, f, f.stem)
        it.name = str(it.detail.get("name") or f.stem)
        out.append(it)
    return out


def _mcp_json(root: Path) -> list[Item]:
    f = root / ".mcp.json"
    if not f.is_file():
        return []
    data, problem = read_json_file(f)
    if problem:
        return [broken("mcp", TOOLS, "project", f, problem)]
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    items = mcp_items(servers, f, TOOLS, "project", toggle="claude-mcpjson", editable=True, disabled_key=None)
    off, on, all_on = mcpjson_choices(root)
    for it in items:
        if it.name in off:
            it.enabled = False
        elif not all_on and on is not None and it.name not in on:
            it.notes.append("Claude Code 第一次用到时会问你要不要启用这个项目的 .mcp.json 服务器")
    return items


def mcpjson_choices(root: Path) -> tuple[set[str], set[str] | None, bool]:
    """(disabledMcpjsonServers, enabledMcpjsonServers or None, enableAllProjectMcpServers) across the project's
    settings.json and settings.local.json."""
    off: set[str] = set()
    on: set[str] | None = None
    all_on = False
    for name in ("settings.json", "settings.local.json"):
        f = root / ".claude" / name
        if not f.is_file():
            continue
        data, _ = read_json_file(f)
        if not isinstance(data, dict):
            continue
        off |= {str(x) for x in data.get("disabledMcpjsonServers") or []}
        if isinstance(data.get("enabledMcpjsonServers"), list):
            on = (on or set()) | {str(x) for x in data["enabledMcpjsonServers"]}
        all_on = all_on or data.get("enableAllProjectMcpServers") is True
    return off, on, all_on
