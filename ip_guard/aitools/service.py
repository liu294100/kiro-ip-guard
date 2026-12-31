"""What the page and the CLI can ask for. Synchronous on purpose: the routes run it in a thread, the CLI calls it."""

from __future__ import annotations

import copy
import os
import threading
import time
from pathlib import Path
from typing import Any

from . import clients, doctor, masking, mcphub, migrate, scan
from .constants import APP_TITLE
from .model import Item, Project
from .settings import Parked, Settings
from .textio import ParseError, dump_json, front_matter, json_style, load_json, load_toml, norm, read_text, sha
from .writer import Change, WriteError, Writer, is_managed, preview

CACHE_SEC = 120


class NotFound(WriteError):
    def __init__(self, message: str) -> None:
        super().__init__(message, "not_found", 404)


class Service:
    def __init__(self, data_dir: Path, home: Path | None = None) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.home = Path(home) if home else Path.home()
        self.settings = Settings(self.data_dir, self.home)
        self.parked = Parked(self.data_dir)
        self._lock = threading.RLock()
        self._projects: list[Project] = []
        self._scanned = 0.0
        self.writer = Writer(self.data_dir, project_roots=[], home=self.home)

    # ---------------------------------------------------------------- reading

    def projects(self, refresh: bool = False) -> list[Project]:
        with self._lock:
            if refresh or not self._scanned or time.time() - self._scanned > CACHE_SEC:
                s = self.settings.data
                self._projects = scan.find_projects(s["roots"], s["depth"], s["exclude"], s["extra"], home=self.home)
                self._scanned = time.time()
                self.writer.roots = [p.root for p in self._projects]
            return list(self._projects)

    def project(self, pid: str) -> Project:
        for p in self.projects():
            if p.id == pid:
                return p
        for p in self.projects(refresh=True):
            if p.id == pid:
                return p
        raise NotFound("找不到这个项目（可能已经删掉或移走了）：刷新一下")

    def _global_items(self) -> list[Item]:
        items = scan.global_items(self.home)
        self._heal_parked(items)
        mcphub.annotate(items, self.home)
        return scan.with_parked(items, self.parked.all(), "global")

    def _project_items(self, p: Project) -> list[Item]:
        items = scan.project_items(Path(p.root), self.home)
        self._heal_parked(items)
        return scan.with_parked(items, self.parked.all(), p.root)

    def _global_issues(self, items: list[Item]) -> list[Any]:
        return doctor.check(items, root=None, project="global") + mcphub.issues(self.home, self.data_dir)

    def status(self) -> dict[str, Any]:
        s = self.settings.data
        return {"app": APP_TITLE, "roots": s["roots"], "home": str(self.home), "os": os.name,
                "projects": len(self.projects()), "scanned_at": time.strftime("%H:%M:%S", time.localtime(self._scanned))}

    def overview(self, refresh: bool = False) -> dict[str, Any]:
        rows = []
        for p in self.projects(refresh):
            items = self._project_items(p)
            issues = doctor.check(items, root=Path(p.root), project=p.id)
            rows.append({**p.to_dict(), "counts": scan.counts(items), "total": len(items),
                         "issues": _level_counts(issues), "empty": not items})
        g = self._global_items()
        gi = self._global_issues(g)
        return {"projects": rows, "global": {"counts": scan.counts(g), "total": len(g), "issues": _level_counts(gi)},
                "status": self.status()}

    def project_view(self, pid: str) -> dict[str, Any]:
        p = self.project(pid)
        mine = self._project_items(p)
        issues = doctor.check(mine, root=Path(p.root), project=p.id)
        items = scan.effective(mine, self._global_items())
        return {"project": p.to_dict(), "items": [i.to_dict() for i in items], "issues": [i.to_dict() for i in issues]}

    def global_view(self) -> dict[str, Any]:
        items = self._global_items()
        issues = self._global_issues(items)
        return {"home": str(self.home), "items": [i.to_dict() for i in items], "issues": [i.to_dict() for i in issues]}

    def problems(self) -> dict[str, Any]:
        out = []
        for p in self.projects():
            for i in doctor.check(self._project_items(p), root=Path(p.root), project=p.id):
                d = i.to_dict()
                d["project_name"] = p.name
                out.append(d)
        for i in self._global_issues(self._global_items()):
            d = i.to_dict()
            d["project_name"] = "全局"
            out.append(d)
        return {"issues": out, "counts": _level_counts_d(out)}

    def _find(self, owner: str, item_id: str) -> tuple[Item, str]:
        if owner == "global":
            items, root = self._global_items(), "global"
        else:
            p = self.project(owner)
            items, root = self._project_items(p), p.root
        for it in items:
            if it.id == item_id:
                return it, root
        raise NotFound("找不到这一项：文件可能刚被改过，刷新一下")

    def read_file(self, path: str, reveal: bool = False) -> dict[str, Any]:
        self.projects()
        if not Path(path).is_file():
            raise NotFound("文件不存在：%s" % path)
        text = read_text(Path(path))
        managed = is_managed(path, self.writer.roots, self.home)
        secret = masking.has_secret_text(text)
        return {"path": path, "sha": sha(text), "text": text if (reveal or not secret) else masking.mask_text(text),
                "masked": secret and not reveal, "has_secrets": secret, "editable": managed,
                "lang": Path(path).suffix.lstrip(".") or "txt"}

    # ---------------------------------------------------------------- writing

    def _run(self, changes: list[Change], label: str, dry_run: bool, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        self.projects()
        for c in changes:
            if not is_managed(c.path, self.writer.roots, self.home):
                raise WriteError("这个文件不归 Kiro 配置管理改：%s" % c.path, "not_managed", 403)
        if dry_run:
            return {"preview": preview(changes), **(extra or {})}
        rec = self.writer.apply(changes, label=label)
        return {"applied": rec, **(extra or {})}

    def save_file(self, path: str, text: str, expect: str, dry_run: bool = True) -> dict[str, Any]:
        if masking.MASK in text and masking.has_secret_text(read_text(Path(path)) if Path(path).is_file() else ""):
            raise WriteError("编辑内容里还有「%s」：先点「显示明文」再改，不然密钥会被换成占位符" % masking.MASK, "masked_text")
        validate_text(path, text)
        changes = [Change(path, text, expect)]
        extra: dict[str, Any] = {}
        if mcphub.is_all_mcp(path, self.home) and mcphub.active(self.home):
            try:
                gen = mcphub.regenerated(self.home, text)
            except ParseError as exc:
                raise WriteError("没保存：%s" % exc, "invalid") from None
            if gen is not None:
                changes.append(gen)
                extra["notes"] = ["mcp.json 是从 all-mcp.json 生成的：这次一起更新；Hub 会自动按新配置启停服务器"]
            try:
                changes, cnotes = self._with_clients(changes, True)
            except ParseError:
                cnotes = []
            if cnotes:
                extra["notes"] = extra.get("notes", []) + cnotes
        elif mcphub.is_all_mcp(path, self.home):
            extra["notes"] = ["现在是直连模式：只保存 all-mcp.json，一键切回 Hub 模式时才生效"]
        elif mcphub.active(self.home) and mcphub.is_global_mcp(path, self.home):
            extra["notes"] = ["现在是 Hub 模式：mcp.json 是生成的，长期的改动请改 all-mcp.json（这次改的开关、新加的服务器，点「同步」会收回 all-mcp.json）"]
        out = self._run(changes, "编辑 %s" % Path(path).name, dry_run, extra)
        if not dry_run and len(changes) > 1:
            mcphub.remember(self.data_dir, load_json(changes[1].text or "{}"))
        return out

    def toggle(self, owner: str, item_id: str, enabled: bool, dry_run: bool = True) -> dict[str, Any]:
        with self._lock:
            it, root = self._find(owner, item_id)
            if it.toggle is None:
                raise WriteError("「%s」在这里不能直接启用/停用：%s" % (it.name, "；".join(it.notes) or "到原文件里改"), "no_toggle")
            if bool(it.enabled) == enabled:
                return {"preview": [], "unchanged": True}
            label = "%s %s" % ("启用" if enabled else "停用", it.name)
            if it.toggle == "kiro-enabled":
                return self._run([_kiro_enabled(it, enabled)], label, dry_run)
            if it.toggle == "kiro-mcp":
                if mcphub.active(self.home) and mcphub.is_global_mcp(it.path, self.home):
                    changes = mcphub.toggle_changes(self.home, it.name, enabled)
                    out = self._run(changes, label, dry_run, {"notes": ["Hub 模式：开关写进 all-mcp.json，mcp.json 跟着重新生成"]})
                    if not dry_run:
                        mcphub.remember(self.data_dir, load_json(changes[1].text or "{}"))
                    return out
                return self._run([_kiro_mcp(it, enabled)], label, dry_run)
            if it.toggle == "claude-mcpjson":
                return self._run([_claude_mcpjson(Path(root), it.name, enabled)], label, dry_run)
            if it.toggle == "park":
                return self._park(it, root, enabled, label, dry_run)
            raise WriteError("不认识的开关：%s" % it.toggle, "no_toggle")

    def _park(self, it: Item, root: str, enabled: bool, label: str, dry_run: bool) -> dict[str, Any]:
        f = Path(it.path)
        text = read_text(f) if f.is_file() else ""
        data = load_json(text) if text.strip() else {}
        style = json_style(text) if text else None
        hooks = data.setdefault("hooks", {})
        if not enabled:
            event, gi = it.key.rsplit("#", 1)
            groups = hooks.get(event) or []
            group = copy.deepcopy(groups[int(gi)])
            del groups[int(gi)]
            if not groups:
                hooks.pop(event, None)
            out = self._run([Change(str(f), dump_json(data, style), sha(text))], label, dry_run)
            if not dry_run:
                self.parked.add(owner=root, path=str(f), event=event, group=group, index=int(gi), tools=it.tools,
                                scope=it.scope)
            return out
        pid = it.key.split(":", 1)[1]
        rec = self.parked.get(pid)
        if rec is None:
            raise NotFound("暂存里找不到这组 hook")
        groups = hooks.setdefault(rec["event"], [])
        groups.insert(min(int(rec.get("index") or 0), len(groups)), rec["group"])
        out = self._run([Change(str(f), dump_json(data, style), sha(text) if text else None)], label, dry_run)
        if not dry_run:
            self.parked.remove(pid)
        return out

    def _heal_parked(self, items: list[Item]) -> None:
        """A parked group that is back in its file (an undo put the file back) is no longer parked."""
        rows = self.parked.all()
        if not rows:
            return
        files: dict[str, Any] = {}
        for r in rows:
            f = r["path"]
            if f not in files:
                try:
                    files[f] = load_json(read_text(Path(f))) if Path(f).is_file() else {}
                except (ParseError, OSError):
                    files[f] = None
            data = files[f]
            if isinstance(data, dict) and r["group"] in ((data.get("hooks") or {}).get(r["event"]) or []):
                self.parked.remove(r["id"])

    def migrate(self, owner: str, item_id: str, dry_run: bool = True) -> dict[str, Any]:
        it, _root = self._find(owner, item_id)
        if not it.legacy:
            raise WriteError("「%s」不是旧格式，不用迁移" % it.name, "not_legacy")
        try:
            changes, notes, target = migrate.plan(Path(it.path))
        except migrate.MigrateError as exc:
            raise WriteError(str(exc), "cannot_migrate") from None
        return self._run(changes, "迁移 %s" % Path(it.path).name, dry_run, {"notes": notes, "target": target})

    def migrate_all(self, owner: str, dry_run: bool = True) -> dict[str, Any]:
        """Every legacy hook of one project (or of ~/.kiro) in one change."""
        items = self._global_items() if owner == "global" else self._project_items(self.project(owner))
        changes: list[Change] = []
        notes: list[str] = []
        skipped: list[str] = []
        for it in items:
            if not it.legacy:
                continue
            try:
                c, n, _t = migrate.plan(Path(it.path))
            except migrate.MigrateError as exc:
                skipped.append("%s：%s" % (it.name, exc))
                continue
            changes += c
            notes += n
        if not changes:
            return {"preview": [], "notes": notes, "skipped": skipped, "unchanged": True}
        return self._run(changes, "迁移 %d 个旧格式 hook" % (len(changes) // 2), dry_run, {"notes": notes, "skipped": skipped})

    def history(self) -> dict[str, Any]:
        return {"changes": self.writer.history()}

    def undo(self, batch: str) -> dict[str, Any]:
        self.projects()
        return {"applied": self.writer.undo(batch)}

    def save_settings(self, body: dict[str, Any]) -> dict[str, Any]:
        try:
            out = self.settings.save(body)
        except ValueError as exc:
            raise WriteError(str(exc), "bad_settings") from None
        self.projects(refresh=True)
        return out

    # ---------------------------------------------------------------- MCP Hub

    def _hub_python(self) -> str | None:
        return str(self.settings.data.get("hub_python") or "") or None

    def hub_view(self) -> dict[str, Any]:
        return mcphub.view(self.home, self.data_dir, self._hub_python())

    def hub_memory(self) -> dict[str, Any]:
        return mcphub.memory(self.home)

    def hub_plan(self, action: str, dry_run: bool = True, purge: bool = False) -> dict[str, Any]:
        """on / off / sync (init / restore: the old names). A diff first; on apply the hub is started (on, sync) or
        stopped (off), and its autostart follows: on turns it on, off turns it off."""
        action = {"init": "on", "restore": "off"}.get(action, action)
        with self._lock:
            port = mcphub.current_port(self.home)  # before off(purge) deletes all-mcp.json
            try:
                changes, notes, label = mcphub.plan(action, self.home, self.data_dir, purge)
            except ValueError as exc:
                raise WriteError(str(exc), "hub") from None
            changes, cnotes = self._with_clients(changes, action != "off")
            notes = notes + cnotes
            if not changes:
                out: dict[str, Any] = {"preview": [], "notes": notes, "unchanged": True}
                if not dry_run and action == "off":
                    out["hub"] = mcphub.stop(self.home, port)
                    out["autostart"] = mcphub.autostart(self.home, False)
                elif not dry_run:
                    out["hub"] = mcphub.start(self.home, self._hub_python())
                return out
            if not dry_run:
                mcphub.snapshot(self.home, self.data_dir, "切换前自动备份：" + label, auto=True)
            out = self._run(changes, label, dry_run, {"notes": notes})
            if dry_run:
                return out
            self._remember(changes)
            if action == "off":
                out["hub"] = mcphub.stop(self.home, port)
                out["autostart"] = mcphub.autostart(self.home, False)
                return out
            started = mcphub.start(self.home, self._hub_python())
            out["hub"] = started
            if started.get("ok"):
                if action == "on":
                    out["autostart"] = mcphub.autostart(self.home, True, self._hub_python())
                return out
            if action == "on":
                # mcp.json must not point at a hub that is not there: put the direct servers back right away
                back, _n, _l = mcphub.plan("off", self.home, self.data_dir)
                if back:
                    out["rolled_back"] = self.writer.apply(back, label="Hub 没启动起来：mcp.json 先改回直连")
                    self._remember(back)
            return out

    def _remember(self, changes: list[Change]) -> None:
        """Which server names the mcp.json just written has: sync / on use it to tell a deleted server from a new one."""
        c = next((x for x in changes if mcphub.is_global_mcp(x.path, self.home)), None)
        if c is not None and c.text is not None:
            mcphub.remember(self.data_dir, load_json(c.text))

    def hub_backups(self) -> dict[str, Any]:
        return {"backups": mcphub.list_snapshots(self.data_dir), "files": mcphub.files_view(self.home)}

    def hub_backup(self, label: str = "") -> dict[str, Any]:
        with self._lock:
            return {"backup": mcphub.snapshot(self.home, self.data_dir, label)}

    def hub_backup_delete(self, sid: str) -> dict[str, Any]:
        try:
            mcphub.delete_snapshot(self.data_dir, sid)
        except ValueError as exc:
            raise WriteError(str(exc), "no_backup", 404) from None
        return {"ok": True}

    def hub_backup_restore(self, sid: str, dry_run: bool = True) -> dict[str, Any]:
        with self._lock:
            port = mcphub.current_port(self.home)
            try:
                changes, notes, label, meta = mcphub.snapshot_changes(self.home, self.data_dir, sid)
            except ValueError as exc:
                raise WriteError(str(exc), "no_backup", 404) from None
            if not changes:
                return {"preview": [], "notes": ["现在的两个文件和这个备份一模一样"], "unchanged": True}
            if not dry_run:
                mcphub.snapshot(self.home, self.data_dir, "恢复「%s」前自动备份" % meta.get("label"), auto=True)
            out = self._run(changes, label, dry_run, {"notes": notes})
            if dry_run:
                return out
            self._remember(changes)
            hub_on = mcphub.mode(self.home) == "hub"
            follow, fnotes = self._with_clients([], hub_on)
            if follow:
                out["clients"] = self.writer.apply(follow, label="恢复备份后同步客户端（KiroCrew / Quick）")
                out["notes"] = (out.get("notes") or []) + fnotes
            if hub_on:
                out["hub"] = mcphub.start(self.home, self._hub_python())
            else:
                out["hub"] = mcphub.stop(self.home, port)
            return out

    def hub_add(self, text: str, overwrite: bool = False, dry_run: bool = True) -> dict[str, Any]:
        with self._lock:
            try:
                changes, notes, label = mcphub.add_changes(self.home, text, overwrite)
            except (ValueError, ParseError) as exc:
                raise WriteError(str(exc), "hub_add") from None
            out = self._run(changes, label, dry_run, {"notes": notes})
            if not dry_run:
                self._remember(changes)
            return out

    def hub_create(self, target: str, dry_run: bool = True) -> dict[str, Any]:
        """Make a missing mcp.json / all-mcp.json from the other one (or an empty mcp.json)."""
        with self._lock:
            try:
                changes, notes, label, after = mcphub.create_changes(self.home, target)
            except (ValueError, ParseError) as exc:
                raise WriteError(str(exc), "hub_create") from None
            out = self._run(changes, label, dry_run, {"notes": notes})
            if dry_run:
                return out
            self._remember(changes)
            if after == "hub":
                out["hub"] = mcphub.start(self.home, self._hub_python())
            return out

    def hub_server(self, name: str, field: str, value: bool, dry_run: bool = True) -> dict[str, Any]:
        with self._lock:
            try:
                changes, notes, label = mcphub.server_changes(self.home, name, field, value)
            except (ValueError, ParseError) as exc:
                raise WriteError(str(exc), "hub_server") from None
            if field == "hub":
                changes, cnotes = self._with_clients(changes, True)
                notes = notes + cnotes
            out = self._run(changes, label, dry_run, {"notes": notes})
            if not dry_run:
                self._remember(changes)
            return out

    def _with_clients(self, changes: list[Change], hub_on: bool) -> tuple[list[Change], list[str]]:
        """Add the client files (KiroCrew agent specs, AWS Quick) that must follow this all-mcp.json and mode."""
        all_f = mcphub.files(self.home)[1]
        c_all = next((x for x in changes if mcphub.is_all_mcp(x.path, self.home)), None)
        cur_text = read_text(all_f) if all_f.is_file() else None
        if c_all is not None and c_all.text is not None:
            all_after = load_json(c_all.text)
        else:
            all_after = load_json(cur_text) if cur_text and cur_text.strip() else None
        if not isinstance(all_after, dict):
            return changes, []
        cc, notes, new_all = clients.reconcile(self.home, self.data_dir, all_after, hub_on)
        if new_all != all_after and not (c_all is not None and c_all.text is None):
            text = dump_json(new_all, json_style(c_all.text if c_all is not None else (cur_text or "")))
            if c_all is not None:
                c_all.text = text
            else:
                changes = changes + [Change(str(all_f), text, sha(cur_text) if cur_text is not None else None)]
                # mcp.json does not change: hub-only copies are never exported
        return changes + cc, notes

    def hub_clients(self, client: str, on: bool, dry_run: bool = True) -> dict[str, Any]:
        """Route a client (kirocrew / quick) through the hub, or put it back to direct."""
        if client not in clients.CLIENTS:
            raise WriteError("不认识的客户端：%s" % client, "bad_request")
        with self._lock:
            all_f = mcphub.files(self.home)[1]
            if not all_f.is_file():
                raise WriteError("还没有 all-mcp.json：先切到 Hub 模式", "hub")
            text = read_text(all_f)
            data = load_json(text)
            data.setdefault("hub", {}).setdefault("clients", {})[client] = bool(on)
            changes = [Change(str(all_f), dump_json(data, json_style(text)), sha(text))]
            changes, notes = self._with_clients(changes, mcphub.active(self.home))
            label = "%s %s" % (clients.LABEL[client], "接入 Hub" if on else "改回直连")
            if not mcphub.active(self.home):
                notes.append("现在是原来模式：开关先记在 all-mcp.json 里，切到 Hub 模式时生效")
            return self._run(changes, label, dry_run, {"notes": notes})

    def hub_ctl(self, action: str, name: str | None = None) -> dict[str, Any]:
        if action == "start":
            return mcphub.start(self.home, self._hub_python())
        if action == "stop":
            return mcphub.stop(self.home)
        if action in ("reload", "restart", "forget", "stop-server"):
            if action != "reload" and not name:
                raise WriteError("缺少服务器名", "bad_request")
            return mcphub.admin(self.home, "stop" if action == "stop-server" else action, name)
        if action in ("autostart-on", "autostart-off", "autostart"):
            on = {"autostart-on": True, "autostart-off": False}.get(action)
            return mcphub.autostart(self.home, on, self._hub_python())
        raise WriteError("不认识的操作：%s" % action, "bad_request")

    def startup(self) -> None:
        self.writer.prune(int(self.settings.data.get("keep_days") or 0))


# ---------------------------------------------------------------------- the changes


def _kiro_enabled(it: Item, enabled: bool) -> Change:
    text = read_text(Path(it.path))
    data = load_json(text)
    target = data if it.legacy else data["hooks"][int(it.key)]
    if enabled:
        if it.legacy:
            target["enabled"] = True
        else:
            target.pop("enabled", None)
    else:
        target["enabled"] = False
    return Change(it.path, dump_json(data, json_style(text)), sha(text))


def _kiro_mcp(it: Item, enabled: bool) -> Change:
    text = read_text(Path(it.path))
    data = load_json(text)
    srv = data["mcpServers"][it.name]
    if enabled:
        srv.pop("disabled", None)
    else:
        srv["disabled"] = True
    return Change(it.path, dump_json(data, json_style(text)), sha(text))


def _claude_mcpjson(root: Path, name: str, enabled: bool) -> Change:
    f = root / ".claude" / "settings.local.json"
    text = read_text(f) if f.is_file() else ""
    data = load_json(text) if text.strip() else {}
    off = [x for x in data.get("disabledMcpjsonServers") or [] if x != name]
    if not enabled:
        off.append(name)
    if off:
        data["disabledMcpjsonServers"] = off
    else:
        data.pop("disabledMcpjsonServers", None)
    if enabled and isinstance(data.get("enabledMcpjsonServers"), list) and name not in data["enabledMcpjsonServers"]:
        data["enabledMcpjsonServers"].append(name)
    return Change(str(f), dump_json(data, json_style(text) if text else None), sha(text) if f.is_file() else None)


def validate_text(path: str, text: str) -> None:
    """Refuse to save a file its tool could not read."""
    p = Path(path)
    name = p.name.lower()
    try:
        if name.endswith((".json", ".hook")):
            data = load_json(text)
            if norm(p.parent).endswith("/.kiro/hooks") and name.endswith(".json"):
                if not isinstance(data, dict) or not isinstance(data.get("hooks"), list):
                    raise ParseError("Kiro hook 文件要有 \"version\": \"v1\" 和 \"hooks\" 数组")
        elif name.endswith(".toml"):
            load_toml(text)
        elif name.endswith(".md"):
            _fm, _body, problem = front_matter(text)
            if problem:
                raise ParseError(problem)
    except ParseError as exc:
        raise WriteError("没保存：%s" % exc, "invalid") from None


def _level_counts(issues: list[Any]) -> dict[str, int]:
    return _level_counts_d([i.to_dict() for i in issues])


def _level_counts_d(issues: list[dict[str, Any]]) -> dict[str, int]:
    out = {"error": 0, "warn": 0, "info": 0}
    for i in issues:
        out[i["level"]] = out.get(i["level"], 0) + 1
    return out
