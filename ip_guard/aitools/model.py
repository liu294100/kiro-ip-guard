"""The one shape every tool's files are read into."""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .textio import norm


def item_id(path: str | Path, key: str = "") -> str:
    return hashlib.sha1(("%s#%s" % (norm(path), key)).encode("utf-8")).hexdigest()[:12]


def project_id(root: str | Path) -> str:
    return "p" + hashlib.sha1(norm(root).encode("utf-8")).hexdigest()[:10]


@dataclass
class Item:
    """One hook / steering file / skill / MCP server / agent, as one tool sees it.

    path   the native file it lives in (a hook file can hold several hooks: key says which one)
    toggle how 启用/停用 is written back, None when it cannot be switched here:
           kiro-enabled  `enabled: false` on the hook (v1 entry or legacy file)
           kiro-mcp      `disabled: true` on the server in mcp.json
           park          Claude / Codex hook group: taken out of the file into this app's 暂存, put back on enable
           claude-mcpjson  a project .mcp.json server listed in .claude/settings.local.json disabledMcpjsonServers
    """

    kind: str
    tools: list[str]
    scope: str
    name: str
    path: str
    key: str = ""
    summary: str = ""
    enabled: bool | None = True
    toggle: str | None = None
    editable: bool = True
    legacy: bool = False
    problem: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)
    secrets: list[str] = field(default_factory=list)
    shadowed_by: str | None = None
    notes: list[str] = field(default_factory=list)
    raw: Any = None  # this item as the file has it (secrets masked), for 「在文件里的原文」
    id: str = ""

    def __post_init__(self) -> None:
        if not self.id:
            self.id = item_id(self.path, "%s:%s" % (self.kind, self.key))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Issue:
    """What `doctor` found. level: error 会出错 / warn 该改 / info 提示. fix: the fix this app can do, or None."""

    code: str
    level: str
    message: str
    path: str
    item: str | None = None
    project: str | None = None
    fix: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Project:
    root: str
    name: str
    tools: list[str]
    id: str = ""

    def __post_init__(self) -> None:
        if not self.id:
            self.id = project_id(self.root)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
