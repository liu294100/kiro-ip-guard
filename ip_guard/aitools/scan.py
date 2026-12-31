"""Finding the projects, reading what each layer has, and putting global + project together as it takes effect."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Iterable

from . import masking
from .adapters import claude, codex, kiro
from .adapters.common import md_item
from .constants import PROJECT_MARKERS, SKIP_DIRS
from .model import Item, Project
from .textio import norm


def find_projects(roots: Iterable[str], depth: int = 3, exclude: Iterable[str] = (), extra: Iterable[str] = (),
                  home: Path | None = None) -> list[Project]:
    """Folders under `roots` (up to `depth` levels down) that hold any tool's config. A project's own subfolders are
    still walked: a module of a multi-module repo can have its own `.kiro`."""
    seen: dict[str, Project] = {}
    skip = set(SKIP_DIRS) | {e for e in exclude if "/" not in e and "\\" not in e}
    skip_paths = {norm(e).lower() for e in exclude if "/" in e or "\\" in e}

    def visit(d: Path, level: int) -> None:
        if norm(d).lower() in skip_paths:
            return
        try:
            entries = list(os.scandir(d))
        except OSError:
            return
        names = {e.name for e in entries}
        tools = _tools_of(d, names, home)
        if tools:
            p = Project(root=str(d), name=d.name, tools=tools)
            seen.setdefault(norm(d).lower(), p)
        if level >= depth:
            return
        for e in entries:
            if not e.is_dir(follow_symlinks=False) or e.name in skip or e.name in PROJECT_MARKERS:
                continue
            if e.name.startswith(".") and e.name not in (".verify-baseline",):
                continue
            visit(Path(e.path), level + 1)

    for r in roots:
        rp = Path(r)
        if rp.is_dir():
            visit(rp, 0)
    for x in extra:
        xp = Path(x)
        if xp.is_dir():
            tools = _tools_of(xp, {e.name for e in os.scandir(xp)}, home)
            seen.setdefault(norm(xp).lower(), Project(root=str(xp), name=xp.name, tools=tools or ["kiro"]))
    out = sorted(seen.values(), key=lambda p: norm(p.root).lower())
    _disambiguate(out)
    return out


def _disambiguate(projects: list[Project]) -> None:
    """Two projects called `kit`: name them `brain-kit/kit` and `brain-kit-team/kit`."""
    by: dict[str, list[Project]] = {}
    for p in projects:
        by.setdefault(p.name.lower(), []).append(p)
    for same in by.values():
        if len(same) < 2:
            continue
        for p in same:
            parts = Path(p.root).parts
            p.name = "/".join(parts[-2:]) if len(parts) >= 2 else p.name
        again: dict[str, list[Project]] = {}
        for p in same:
            again.setdefault(p.name.lower(), []).append(p)
        for twice in again.values():
            if len(twice) > 1:
                for p in twice:
                    p.name = "/".join(Path(p.root).parts[-3:])


def _tools_of(d: Path, names: set[str], home: Path | None = None) -> list[str]:
    """Which tools a folder has config for. The home folder is the global layer, never a project."""
    if home is not None and norm(d).lower() == norm(home).lower():
        return []
    tools = []
    if ".kiro" in names and (d / ".kiro").is_dir():
        tools.append("kiro")
    if ".claude" in names or "CLAUDE.md" in names or ".mcp.json" in names:
        tools.append("claude")
    if ".codex" in names or ".agents" in names:
        tools.append("codex")
    if "AGENTS.md" in names:
        for t in ("kiro", "codex"):
            if t not in tools:
                tools.append(t)
    return [t for t in ("kiro", "claude", "codex") if t in tools]


def global_items(home: Path) -> list[Item]:
    out: list[Item] = []
    out += kiro.collect(home / ".kiro", "global")
    out += claude.collect_global(home)
    out += codex.collect_global(home)
    return out


def project_items(root: Path, home: Path) -> list[Item]:
    out: list[Item] = []
    out += kiro.collect(root / ".kiro", "project")
    out += claude.collect_project(root)
    out += claude.local_mcp(home, root)
    out += codex.collect_project(root)
    f = root / "AGENTS.md"
    if f.is_file():  # read by Kiro (always included) and Codex
        out.append(md_item("steering", ["kiro", "codex"], "project", f, "AGENTS.md"))
    return out


def with_parked(items: list[Item], parked: list[dict[str, Any]], owner: str) -> list[Item]:
    """Hook groups this app took out of a Claude / Codex file to switch them off, shown as 停用.
    owner: "global" or the project's root, as the parked record says."""
    want = owner if owner == "global" else norm(owner).lower()
    for p in parked:
        if p.get("owner") != want:
            continue
        group = p.get("group") or {}
        matcher = str(group.get("matcher") or "")
        cmds = " ; ".join(str(h.get("command") or "") for h in group.get("hooks") or [] if isinstance(h, dict))
        it = Item(kind="hook", tools=p["tools"], scope=p["scope"],
                  name="%s%s" % (p["event"], (" · " + matcher) if matcher else ""), path=p["path"],
                  key="parked:%s" % p["id"], summary=masking.mask_text(cmds)[:160], enabled=False, toggle="park",
                  detail={"trigger": p["event"], "matcher": matcher, "parked_at": p.get("at"),
                          "handlers": masking.mask_obj(group.get("hooks") or [])},
                  raw={p["event"]: [masking.mask_obj(group)]},
                  notes=["已停用：这组 hook 暂存在 Kiro 配置管理里，启用时放回原文件"])
        items.append(it)
    return items


def effective(project_items_: list[Item], global_items_: list[Item]) -> list[Item]:
    """Global and project together. A project item with the same tool, kind and name as a global one takes its place
    for skills, steering files and MCP servers (both run for hooks)."""
    idx: dict[tuple[str, str, str], Item] = {}
    for it in project_items_:
        for t in it.tools:
            idx[(t, it.kind, _same_key(it))] = it
    out = list(project_items_)
    for g in global_items_:
        if g.kind != "hook":
            for t in g.tools:
                hit = idx.get((t, g.kind, _same_key(g)))
                if hit is not None:
                    g.shadowed_by = hit.id
                    hit.notes.append("覆盖了全局的同名%s" % {"skill": " skill", "steering": " steering", "mcp": " MCP 服务器", "agent": " agent"}.get(g.kind, "配置"))
                    break
        out.append(g)
    return out


def _same_key(it: Item) -> str:
    n = it.name
    if it.kind == "steering":
        n = n.split("/")[-1]
    return n.lower()


def counts(items: list[Item]) -> dict[str, dict[str, int]]:
    """{tool: {kind: n}} for the overview table."""
    out: dict[str, dict[str, int]] = {}
    for it in items:
        for t in it.tools:
            out.setdefault(t, {}).setdefault(it.kind, 0)
            out[t][it.kind] += 1
    return out
