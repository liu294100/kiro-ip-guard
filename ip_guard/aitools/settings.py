r"""The app's own settings and its 暂存 (parked hook groups). Both live in the data dir; nothing else is stored here:
the native files are the truth.

settings.json
  roots        folders to look for projects in (default: D:\\dev\\code and D:\\dev\\AI when they exist, else ~/workplace ...)
  depth        how many levels below a root a project may sit (default 3)
  exclude      folder names, or full paths, never walked
  extra        project folders to add by hand
  keep_days    how long backups are kept (default 30; 0 keeps them forever)
  hub_python   the Python that runs the MCP Hub (empty: the first one found that has the mcp package)
"""

from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path
from typing import Any

from .textio import norm, read_text
from .writer import atomic_write

DEFAULTS: dict[str, Any] = {"roots": [], "depth": 3, "exclude": [], "extra": [], "keep_days": 30, "hub_python": ""}


def default_roots(home: Path) -> list[str]:
    r"""D:\dev\code and D:\dev\AI on this kind of Windows machine; else the usual source folders. Not ~/workplace:
    KiroCrew keeps its own session folders there (each with an empty .kiro)."""
    if os.name == "nt":
        win = [c for c in (r"D:\dev\code", r"D:\dev\AI") if Path(c).is_dir()]
        if win:
            return win
    cands = [str(home / n) for n in ("code", "dev", "src", "projects", "workspace", "workplace")]
    return [c for c in cands if Path(c).is_dir()][:4]


class Settings:
    def __init__(self, data_dir: Path, home: Path) -> None:
        self.file = data_dir / "settings.json"
        self.home = home
        self.data = self._load()

    def _load(self) -> dict[str, Any]:
        data = dict(DEFAULTS)
        if self.file.is_file():
            try:
                saved = json.loads(read_text(self.file))
                if isinstance(saved, dict):
                    data.update({k: saved[k] for k in DEFAULTS if k in saved})
            except ValueError:
                pass
        if not data["roots"]:
            data["roots"] = default_roots(self.home)
        return data

    def view(self) -> dict[str, Any]:
        return dict(self.data)

    def save(self, body: dict[str, Any]) -> dict[str, Any]:
        """Checked before it is kept: every root must be a folder; numbers in range."""
        clean = dict(self.data)
        errors: list[str] = []
        if "roots" in body:
            roots = [str(r).strip() for r in body.get("roots") or [] if str(r).strip()]
            bad = [r for r in roots if not Path(r).is_dir()]
            if bad:
                errors.append("这些目录不存在：" + "、".join(bad))
            if not roots:
                errors.append("至少要有一个扫描目录")
            clean["roots"] = roots
        if "depth" in body:
            try:
                d = int(body["depth"])
            except (TypeError, ValueError):
                d = -1
            if not 0 <= d <= 6:
                errors.append("扫描深度要在 0 到 6 之间")
            clean["depth"] = d
        for k in ("exclude", "extra"):
            if k in body:
                clean[k] = [str(x).strip() for x in body.get(k) or [] if str(x).strip()]
        bad_extra = [x for x in clean["extra"] if not Path(x).is_dir()]
        if bad_extra:
            errors.append("手动添加的项目目录不存在：" + "、".join(bad_extra))
        if "keep_days" in body:
            try:
                kd = int(body["keep_days"])
            except (TypeError, ValueError):
                kd = -1
            if not 0 <= kd <= 3650:
                errors.append("备份保留天数要在 0 到 3650 之间")
            clean["keep_days"] = kd
        if "hub_python" in body:
            hp = str(body.get("hub_python") or "").strip()
            if hp and not Path(hp).is_file():
                errors.append("Hub 用的 Python 不存在：" + hp)
            clean["hub_python"] = hp
        if errors:
            raise ValueError("；".join(errors))
        self.file.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(self.file, json.dumps(clean, ensure_ascii=False, indent=2) + "\n")
        self.data = clean
        return self.view()


class Parked:
    """Claude Code / Codex hook groups taken out of their file to switch them off: {id, owner, path, event, group,
    index, tools, scope, at}. Put back (at the same place when it can) on enable."""

    def __init__(self, data_dir: Path) -> None:
        self.file = data_dir / "parked.json"

    def all(self) -> list[dict[str, Any]]:
        if not self.file.is_file():
            return []
        try:
            data = json.loads(read_text(self.file))
        except ValueError:
            return []
        return data if isinstance(data, list) else []

    def _save(self, rows: list[dict[str, Any]]) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(self.file, json.dumps(rows, ensure_ascii=False, indent=2) + "\n")

    def add(self, *, owner: str, path: str, event: str, group: Any, index: int, tools: list[str], scope: str) -> dict[str, Any]:
        rec = {"id": uuid.uuid4().hex[:10], "owner": owner if owner == "global" else norm(owner).lower(), "path": path,
               "event": event, "group": group, "index": index, "tools": tools, "scope": scope,
               "at": time.strftime("%Y-%m-%d %H:%M:%S")}
        rows = self.all()
        rows.append(rec)
        self._save(rows)
        return rec

    def get(self, pid: str) -> dict[str, Any] | None:
        return next((r for r in self.all() if r.get("id") == pid), None)

    def remove(self, pid: str) -> None:
        self._save([r for r in self.all() if r.get("id") != pid])
