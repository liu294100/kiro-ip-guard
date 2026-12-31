"""Every write this app makes: only to a tool's own config files, shown as a diff first, backed up, written atomically.

A change is (path, new text or None for delete, the sha the page saw). The sha check means a file someone changed since
the page read it is never overwritten: the page reads it again instead.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import shutil
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from . import masking
from .textio import norm, read_text, sha

# what may be written, relative to a project root
_PROJECT_FILES = {"AGENTS.md", "AGENTS.override.md", "CLAUDE.md", "CLAUDE.local.md", ".mcp.json"}
_PROJECT_DIRS = {".kiro", ".claude", ".codex", ".agents"}
# and relative to the home folder: the config parts only, never sessions, caches, logins
_HOME_ALLOWED = (
    ".kiro/hooks/", ".kiro/steering/", ".kiro/skills/", ".kiro/agents/", ".kiro/settings/mcp.json",
    ".kiro/settings/all-mcp.json",  # MCP Hub mode: the file you maintain; mcp.json is generated from it
    ".claude/settings.json", ".claude/CLAUDE.md", ".claude/skills/", ".claude/agents/", ".claude/rules/",
    ".codex/config.toml", ".codex/hooks.json", ".codex/AGENTS.md", ".codex/AGENTS.override.md", ".codex/skills/",
    ".agents/skills/",
)
_SUFFIXES = (".json", ".md", ".toml", ".hook", ".yaml", ".yml")


class WriteError(Exception):
    def __init__(self, message: str, code: str = "write_refused", status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


def is_managed(path: str | Path, project_roots: Iterable[str], home: Path) -> bool:
    p = norm(Path(path))
    low = p.lower()
    if ".." in Path(path).parts or not low.endswith(_SUFFIXES):
        return False
    h = norm(home).lower() + "/"
    if low.startswith(h):
        rel = low[len(h):]
        if rel == ".claude.json":
            return False
        if rel == ".quickwork/mcp_config.json" or re.fullmatch(r"\.quickwork/profiles/[^/]+/mcp_config\.json", rel):
            return True  # AWS Quick's MCP servers (MCP Hub client)
        if any(rel == a.lower() or (a.endswith("/") and rel.startswith(a.lower())) for a in _HOME_ALLOWED):
            return True
    for r in project_roots:
        rr = norm(r).lower() + "/"
        if not low.startswith(rr):
            continue
        rel = p[len(rr):]
        first = rel.split("/")[0]
        if rel in _PROJECT_FILES or first in _PROJECT_DIRS:
            return True
    return False


@dataclass
class Change:
    path: str
    text: str | None          # None: delete the file
    expect: str | None = None  # sha of the text the page saw; None: the file must not exist yet (create)
    op: str = "edit"


def current(path: str) -> tuple[str | None, str | None]:
    p = Path(path)
    if not p.exists():
        return None, None
    t = read_text(p)
    return t, sha(t)


def diff(path: str, old: str | None, new: str | None) -> str:
    a = [x + "\n" for x in (old or "").splitlines()]  # CRLF and LF files diff the same way
    b = [x + "\n" for x in (new or "").splitlines()]
    name = Path(path).name
    out = "".join(difflib.unified_diff(a, b, fromfile="a/" + name if old is not None else "/dev/null",
                                       tofile="b/" + name if new is not None else "/dev/null", n=3))
    return masking.mask_text(out)


def preview(changes: list[Change]) -> list[dict[str, Any]]:
    out = []
    for c in changes:
        old, now = current(c.path)
        out.append({"path": c.path, "op": c.op, "diff": diff(c.path, old, c.text), "stale": _stale(c, now),
                    "exists": old is not None})
    return out


def _stale(c: Change, now: str | None) -> bool:
    if c.expect is None:
        return now is not None  # a new file: something already there is not overwritten
    return now != c.expect


class Writer:
    def __init__(self, data_dir: Path, *, project_roots: Iterable[str], home: Path) -> None:
        self.backups = data_dir / "backups"
        self.index = self.backups / "index.jsonl"
        self.roots = list(project_roots)
        self.home = home

    def apply(self, changes: list[Change], *, label: str) -> dict[str, Any]:
        """All or nothing: every target is checked first, then written; the first failure puts back what was written."""
        for c in changes:
            if not is_managed(c.path, self.roots, self.home):
                raise WriteError("这个文件不归 Kiro 配置管理改：%s" % c.path, "not_managed", 403)
            old, now = current(c.path)
            if _stale(c, now):
                raise WriteError("文件在你打开之后被改过了：%s。刷新一下再改" % Path(c.path).name, "stale", 409)
        batch = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        done: list[tuple[Change, str | None, str | None]] = []
        try:
            for c in changes:
                old, _ = current(c.path)
                bak = self._backup(batch, c.path, old)
                if c.text is None:
                    if old is not None:
                        os.remove(c.path)
                else:
                    atomic_write(Path(c.path), c.text)
                done.append((c, old, bak))
        except OSError as exc:
            for c, old, _bak in reversed(done):
                try:
                    if old is None:
                        os.remove(c.path)
                    else:
                        atomic_write(Path(c.path), old)
                except OSError:
                    pass
            raise WriteError("写不进去：%s（%s）。已经改回原样" % (exc.strerror or exc, getattr(exc, "filename", "")), "io", 500)
        rec = {
            "id": batch, "at": time.strftime("%Y-%m-%d %H:%M:%S"), "label": label,
            "files": [{"path": c.path, "op": c.op, "backup": bak, "existed": old is not None,
                       "after": sha(c.text) if c.text is not None else None} for c, old, bak in done],
        }
        self.backups.mkdir(parents=True, exist_ok=True)
        with open(self.index, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return rec

    def _backup(self, batch: str, path: str, old: str | None) -> str | None:
        if old is None:
            return None
        # short names: Windows paths stop at 260 characters (the index keeps the full path)
        dest = self.backups / batch / ("%s-%s" % (hashlib.sha1(norm(path).encode("utf-8")).hexdigest()[:8], Path(path).name))
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)
        return str(dest)

    def history(self, limit: int = 50) -> list[dict[str, Any]]:
        if not self.index.is_file():
            return []
        rows = []
        for line in read_text(self.index).splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
        undone = {r.get("undoes") for r in rows if r.get("undoes")}
        rows = [r for r in rows if not r.get("undoes")]  # the marker rows only say what was undone
        for r in rows:
            r["undone"] = r["id"] in undone
        return list(reversed(rows))[:limit]

    def undo(self, batch: str) -> dict[str, Any]:
        """Put the files of one change back as they were before it, if nobody changed them since."""
        rec = next((r for r in self.history(10_000) if r["id"] == batch), None)
        if rec is None:
            raise WriteError("找不到这次修改：%s" % batch, "no_change", 404)
        if rec.get("undone"):
            raise WriteError("这次修改已经撤销过了", "undone", 409)
        changes = []
        for f in rec["files"]:
            _, now = current(f["path"])
            if now != f.get("after"):
                raise WriteError("%s 在这次修改之后又被改过，不能直接撤销：请在编辑器里手动改回" % Path(f["path"]).name, "stale", 409)
            if f["existed"]:
                text = read_text(Path(f["backup"]))
                changes.append(Change(f["path"], text, now, "undo"))
            else:
                changes.append(Change(f["path"], None, now, "undo"))
        out = self.apply(changes, label="撤销：" + rec.get("label", ""))
        with open(self.index, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"id": out["id"] + "-u", "undoes": batch, "at": out["at"], "label": "", "files": []},
                                ensure_ascii=False) + "\n")
        return out

    def prune(self, keep_days: int) -> int:
        """Drop backup folders older than keep_days (the index keeps the record)."""
        if keep_days <= 0 or not self.backups.is_dir():
            return 0
        cutoff = time.time() - keep_days * 86400
        n = 0
        for d in self.backups.iterdir():
            if d.is_dir() and d.stat().st_mtime < cutoff:
                shutil.rmtree(d, ignore_errors=True)
                n += 1
        return n


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".ksm-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
