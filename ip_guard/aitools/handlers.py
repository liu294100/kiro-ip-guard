"""JSON replies, the owner-only guard and the routes. aiohttp's `web` and the owner check are passed in, so the routes
also run under plain pytest with a fake `web`."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Awaitable, Callable

from .service import Service
from .writer import WriteError

try:
    from aiohttp import web as _web
except Exception:  # noqa: BLE001
    _web = None

OWNER_ONLY = "只有 KiroCrew 仪表盘的主人本人能用 Kiro 配置管理"
UNREADABLE = "页面发来的内容读不懂：刷新页面再试"


def host_is_owner(request: Any) -> bool:
    """KiroCrew's own owner predicate; fails closed if the host moved it."""
    try:
        from kiro_crew.dashboard.handlers.source_providers import is_owner_dashboard_request
    except Exception:  # noqa: BLE001
        return False
    try:
        return bool(is_owner_dashboard_request(request))
    except Exception:  # noqa: BLE001
        return False


class Kit:
    def __init__(self, web: Any, *, is_owner: Callable[[Any], bool] | None = None) -> None:
        self.web = web
        self.is_owner = is_owner or host_is_owner

    def json(self, data: Any, status: int = 200) -> Any:
        return self.web.json_response(data, status=status, dumps=lambda o: json.dumps(o, ensure_ascii=False, default=str))

    def err(self, status: int, code: str, message: str) -> Any:
        return self.json({"error": message, "code": code}, status=status)

    def deny(self, request: Any) -> Any | None:
        """This app reads and writes the owner's config files: only the owner's own dashboard requests get through."""
        if request.get("user") is None:
            return self.err(401, "unauthenticated", "没登录 KiroCrew 仪表盘：重新打开它，登录以后再试")
        if request.get("app"):
            return self.err(403, "app_token_forbidden", OWNER_ONLY + "：别的 app 不能调用它")
        try:
            owner = bool(self.is_owner(request))
        except Exception:  # noqa: BLE001
            owner = False
        if not owner:
            return self.err(403, "owner_only", OWNER_ONLY + "：用主人的账号登录仪表盘")
        return None

    def guarded(self, fn: Callable[[Any], Awaitable[Any]]) -> Callable[[Any, Any], Awaitable[Any]]:
        async def handler(request: Any, ctx: Any) -> Any:  # noqa: ARG001 - host contract
            denied = self.deny(request)
            if denied is not None:
                return denied
            try:
                return await fn(request)
            except WriteError as exc:
                return self.err(exc.status, exc.code, str(exc))
            except (KeyError, IndexError, ValueError) as exc:
                return self.err(409, "changed", "文件内容和页面看到的对不上（%s）：刷新一下再试" % exc)

        return handler


async def read_body(request: Any) -> dict[str, Any]:
    if not request.can_read_body:
        return {}
    try:
        data = await request.json()
    except (ValueError, UnicodeDecodeError):
        raise WriteError(UNREADABLE, "invalid_json") from None
    if not isinstance(data, dict):
        raise WriteError(UNREADABLE, "invalid_json")
    return data


def _s(body: dict[str, Any], key: str) -> str:
    v = body.get(key)
    if not isinstance(v, str) or not v:
        raise WriteError("缺少 %s" % key, "bad_request")
    return v


def build_routes(svc: Service, AppRoute: Any, *, web: Any = None, is_owner: Any = None) -> list[Any]:  # noqa: N803
    web = web if web is not None else _web
    if web is None:
        raise RuntimeError("aiohttp is not installed: pass web=")
    kit = Kit(web, is_owner=is_owner)
    run = asyncio.to_thread

    async def health(request: Any, ctx: Any) -> Any:  # noqa: ARG001
        return kit.json({"ok": True})

    async def status(request: Any) -> Any:
        return kit.json(await run(svc.status))

    async def overview(request: Any) -> Any:
        return kit.json(await run(svc.overview, request.query.get("refresh") == "1"))

    async def project(request: Any) -> Any:
        return kit.json(await run(svc.project_view, str(request.match_info.get("pid", ""))))

    async def global_(request: Any) -> Any:
        return kit.json(await run(svc.global_view))

    async def problems(request: Any) -> Any:
        return kit.json(await run(svc.problems))

    async def get_file(request: Any) -> Any:
        path = str(request.query.get("path") or "")
        if not path:
            raise WriteError("缺少 path", "bad_request")
        return kit.json(await run(svc.read_file, path, request.query.get("reveal") == "1"))

    async def post_file(request: Any) -> Any:
        b = await read_body(request)
        text = b.get("text")
        if not isinstance(text, str):
            raise WriteError("缺少 text", "bad_request")
        return kit.json(await run(svc.save_file, _s(b, "path"), text, _s(b, "expect"), not b.get("apply")))

    async def toggle(request: Any) -> Any:
        b = await read_body(request)
        return kit.json(await run(svc.toggle, _s(b, "owner"), _s(b, "item"), bool(b.get("enabled")), not b.get("apply")))

    async def migrate(request: Any) -> Any:
        b = await read_body(request)
        if b.get("all"):
            return kit.json(await run(svc.migrate_all, _s(b, "owner"), not b.get("apply")))
        return kit.json(await run(svc.migrate, _s(b, "owner"), _s(b, "item"), not b.get("apply")))

    async def history(request: Any) -> Any:
        return kit.json(await run(svc.history))

    async def undo(request: Any) -> Any:
        b = await read_body(request)
        return kit.json(await run(svc.undo, _s(b, "id")))

    async def get_settings(request: Any) -> Any:
        return kit.json(svc.settings.view())

    async def post_settings(request: Any) -> Any:
        return kit.json(await run(svc.save_settings, await read_body(request)))

    async def hub(request: Any) -> Any:
        return kit.json(await run(svc.hub_view))

    async def hub_memory(request: Any) -> Any:
        return kit.json(await run(svc.hub_memory))

    async def hub_plan(request: Any) -> Any:
        b = await read_body(request)
        action = _s(b, "action")
        if action not in ("init", "sync", "restore", "on", "off"):
            raise WriteError("不认识的操作：%s" % action, "bad_request")
        return kit.json(await run(svc.hub_plan, action, not b.get("apply"), bool(b.get("purge"))))

    async def hub_ctl(request: Any) -> Any:
        b = await read_body(request)
        name = b.get("name")
        return kit.json(await run(svc.hub_ctl, _s(b, "action"), name if isinstance(name, str) and name else None))

    async def hub_backups(request: Any) -> Any:
        return kit.json(await run(svc.hub_backups))

    async def hub_backup(request: Any) -> Any:
        b = await read_body(request)
        label = b.get("label")
        return kit.json(await run(svc.hub_backup, label if isinstance(label, str) else ""))

    async def hub_backup_restore(request: Any) -> Any:
        b = await read_body(request)
        return kit.json(await run(svc.hub_backup_restore, _s(b, "id"), not b.get("apply")))

    async def hub_backup_delete(request: Any) -> Any:
        b = await read_body(request)
        return kit.json(await run(svc.hub_backup_delete, _s(b, "id")))

    async def hub_add(request: Any) -> Any:
        b = await read_body(request)
        text = b.get("text")
        if not isinstance(text, str):
            raise WriteError("缺少 text", "bad_request")
        return kit.json(await run(svc.hub_add, text, bool(b.get("overwrite")), not b.get("apply")))

    async def hub_create(request: Any) -> Any:
        b = await read_body(request)
        target = _s(b, "target")
        if target not in ("mcp", "all"):
            raise WriteError("target 要是 mcp 或 all", "bad_request")
        return kit.json(await run(svc.hub_create, target, not b.get("apply")))

    async def hub_server(request: Any) -> Any:
        b = await read_body(request)
        return kit.json(await run(svc.hub_server, _s(b, "name"), _s(b, "field"), bool(b.get("value")), not b.get("apply")))

    async def hub_clients(request: Any) -> Any:
        b = await read_body(request)
        return kit.json(await run(svc.hub_clients, _s(b, "client"), bool(b.get("on")), not b.get("apply")))

    g = kit.guarded
    return [
        AppRoute("GET", "/health", health),
        AppRoute("GET", "/status", g(status)),
        AppRoute("GET", "/overview", g(overview)),
        AppRoute("GET", "/projects/{pid}", g(project)),
        AppRoute("GET", "/global", g(global_)),
        AppRoute("GET", "/problems", g(problems)),
        AppRoute("GET", "/file", g(get_file)),
        AppRoute("POST", "/file", g(post_file)),
        AppRoute("POST", "/toggle", g(toggle)),
        AppRoute("POST", "/migrate", g(migrate)),
        AppRoute("GET", "/history", g(history)),
        AppRoute("POST", "/undo", g(undo)),
        AppRoute("GET", "/settings", g(get_settings)),
        AppRoute("POST", "/settings", g(post_settings)),
        AppRoute("GET", "/hub", g(hub)),
        AppRoute("GET", "/hub/memory", g(hub_memory)),
        AppRoute("POST", "/hub/plan", g(hub_plan)),
        AppRoute("POST", "/hub/ctl", g(hub_ctl)),
        AppRoute("GET", "/hub/backups", g(hub_backups)),
        AppRoute("POST", "/hub/backup", g(hub_backup)),
        AppRoute("POST", "/hub/backup/restore", g(hub_backup_restore)),
        AppRoute("POST", "/hub/backup/delete", g(hub_backup_delete)),
        AppRoute("POST", "/hub/add", g(hub_add)),
        AppRoute("POST", "/hub/create", g(hub_create)),
        AppRoute("POST", "/hub/server", g(hub_server)),
        AppRoute("POST", "/hub/clients", g(hub_clients)),
    ]
