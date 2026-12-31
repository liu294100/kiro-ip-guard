"""mcp-hub: one local process serves every stdio MCP server of all-mcp.json over streamable HTTP.

Before: every Kiro / KiroCrew session starts its own copy of every MCP server (19 servers x 4-6 sessions, 4 GB per
session). With the hub, mcp.json (generated from all-mcp.json by Kiro 配置管理) points each server at

    http://127.0.0.1:<port>/mcp/<server name>

and all sessions share one copy of each server. Server names, tool names, disabled / autoApprove / disabledTools stay
as they were, so nothing that uses them changes.

- lazy (default): a server's tool / prompt / resource lists are cached on disk (keyed by its command, args, env, cwd).
  Listing is answered from the cache; the process starts on the first real call and stops after idleMinutes without
  calls. A server with no cache yet is started once at hub start to fill it, then stopped again.
- all-mcp.json is watched: an added, removed or changed server is started / stopped / restarted on its own.
- so are the server's own script files (local files in args, plus the other *.py next to a .py entry script):
  when they change, that server is restarted and its cached lists are read again, so a new tool shows up without
  touching the config. Servers started from a package name (npx / uvx ...) have no local files and are not watched.
- loopback only, Host and Origin checked (no browser page can reach it through DNS rebinding).

    python hub.py [--config ~/.kiro/settings/all-mcp.json] [--port 18790]

all-mcp.json is mcp.json's format plus an optional "hub" block (defaults) and an optional per-server "hub" key:

    {"hub": {"port": 18790, "lazy": true, "idleMinutes": 20},
     "mcpServers": {"cmdb-deploy": {"command": "python", "args": [...], "hub": {"lazy": false}},
                    "playwright":  {"command": "npx", "args": [...], "hub": false}}}   <- false: not served here

State, cache and logs: ~/.kiro/mcp-hub/  (hub.json, cache/<name>.json, logs/hub.log, logs/<name>.log)
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import logging
import logging.handlers
import os
import re
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import anyio
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from mcp import types
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.exceptions import McpError

VERSION = "1.0.0"
HOME = Path.home()
HUB_DIR = Path(os.environ.get("MCP_HUB_HOME") or HOME / ".kiro" / "mcp-hub")
DEFAULT_CONFIG = HOME / ".kiro" / "settings" / "all-mcp.json"
DEFAULT_PORT = 18790
DEFAULTS: dict[str, Any] = {"lazy": True, "idleMinutes": 20, "startTimeout": 90, "warmParallel": 4}
WATCH_SEC = 3.0
PING_SEC = 30.0

log = logging.getLogger("mcp-hub")

SECURITY = TransportSecuritySettings(
    enable_dns_rebinding_protection=True,
    allowed_hosts=["127.0.0.1", "127.0.0.1:*", "localhost", "localhost:*", "[::1]:*"],
    allowed_origins=["http://127.0.0.1", "http://127.0.0.1:*", "http://localhost", "http://localhost:*"],
)

# request type -> result type, forwarded as they are
RESULT: dict[type, type] = {
    types.ListToolsRequest: types.ListToolsResult,
    types.CallToolRequest: types.CallToolResult,
    types.ListPromptsRequest: types.ListPromptsResult,
    types.GetPromptRequest: types.GetPromptResult,
    types.ListResourcesRequest: types.ListResourcesResult,
    types.ListResourceTemplatesRequest: types.ListResourceTemplatesResult,
    types.ReadResourceRequest: types.ReadResourceResult,
    types.SubscribeRequest: types.EmptyResult,
    types.UnsubscribeRequest: types.EmptyResult,
    types.CompleteRequest: types.CompleteResult,
}
# which capability a request needs (a server only advertises what its backend has)
CAP_OF: dict[type, str] = {
    types.ListToolsRequest: "tools", types.CallToolRequest: "tools",
    types.ListPromptsRequest: "prompts", types.GetPromptRequest: "prompts",
    types.ListResourcesRequest: "resources", types.ListResourceTemplatesRequest: "resources",
    types.ReadResourceRequest: "resources", types.SubscribeRequest: "resources", types.UnsubscribeRequest: "resources",
    types.CompleteRequest: "completions",
}
# list requests answered from the cache: request type -> (cache key, the request method for paging)
LISTS: dict[type, str] = {
    types.ListToolsRequest: "tools", types.ListPromptsRequest: "prompts",
    types.ListResourcesRequest: "resources", types.ListResourceTemplatesRequest: "resourceTemplates",
}
LIST_CAP = {"tools": "tools", "prompts": "prompts", "resources": "resources", "resourceTemplates": "resources"}
LIST_METHOD = {"tools": "tools/list", "prompts": "prompts/list", "resources": "resources/list",
               "resourceTemplates": "resources/templates/list"}
LIST_REQ = {v: k for k, v in LISTS.items()}

_VAR = re.compile(r"\$\{(?:env:)?([A-Za-z_][A-Za-z0-9_]*)\}")


def expand(v: Any) -> Any:
    """${VAR} and ${env:VAR} from the hub's environment (as Kiro does); unknown names stay as written."""
    if isinstance(v, str):
        return _VAR.sub(lambda m: os.environ.get(m.group(1), m.group(0)), v)
    return v


def served(spec: Any) -> bool:
    """A stdio server not marked "hub": false. url / http servers are left to the client."""
    if not isinstance(spec, dict) or spec.get("hub") is False:
        return False
    if spec.get("url") or str(spec.get("type") or "").lower() in ("http", "sse", "streamable-http", "streamablehttp"):
        return False
    return bool(spec.get("command"))


def spec_hash(spec: dict[str, Any]) -> str:
    keep = {k: spec.get(k) for k in ("command", "args", "env", "cwd")}
    return hashlib.sha256(json.dumps(keep, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def code_files(spec: dict[str, Any]) -> list[Path]:
    """The server's own code on disk: args that are existing files (relative ones resolved against cwd), and for a .py
    entry script also the other *.py in its folder (a server split into modules). Empty for npx / uvx package names."""
    base = Path(str(expand(spec.get("cwd") or HOME)))
    out: list[Path] = []
    for a in spec.get("args") or []:
        a = str(expand(a))
        if not a or a.startswith("-") or len(a) > 400:
            continue
        p = Path(a) if Path(a).is_absolute() else base / a
        try:
            if not p.is_file():
                continue
        except (OSError, ValueError):
            continue
        out.append(p)
        if p.suffix.lower() == ".py":
            with contextlib.suppress(OSError):
                out += sorted(q for q in p.parent.glob("*.py") if q != p)[:50]
    return list(dict.fromkeys(out))


def code_stamp(spec: dict[str, Any]) -> str:
    """Fingerprint (path, mtime, size) of code_files; "" when there is nothing local to watch."""
    parts = []
    for p in code_files(spec):
        try:
            st = p.stat()
        except OSError:
            continue
        parts.append("%s|%d|%d" % (p, st.st_mtime_ns, st.st_size))
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:16] if parts else ""


def safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name)[:80] or "_"


def read_json(path: Path) -> Any:
    data = path.read_bytes()
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    return json.loads(data.decode("utf-8"))


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _dump(model: Any) -> Any:
    return model.model_dump(mode="json", by_alias=True, exclude_none=True)


class StartFailed(Exception):
    pass


class Backend:
    """One stdio server: its process (when running), its cached lists, and the MCP server the hub shows for it."""

    def __init__(self, hub: "Hub", name: str, spec: dict[str, Any]) -> None:
        self.hub = hub
        self.name = name
        self.spec: dict[str, Any] = {}
        self.hash = ""
        self.code = ""         # code_stamp of the scripts the cache was built from
        self.code_seen = ""    # a changed stamp seen once; acted on when the next check sees the same (file written)
        self.lazy = True
        self.idle = 20.0
        self.state = "stopped"          # stopped | starting | running | error
        self.session: ClientSession | None = None
        self.started_at: float | None = None
        self.last_used: float | None = None
        self.calls = 0
        self.hits = 0          # every request from a session, cached lists included
        self.cache_hits = 0
        self.last_hit: float | None = None
        self.errors = 0
        self.starts = 0
        self.active = 0
        self.last_error: str | None = None
        self.failed_at = 0.0
        self._lock = anyio.Lock()
        self._ready: anyio.Event | None = None
        self._stop: anyio.Event | None = None
        self._done: anyio.Event | None = None
        self._unmount = anyio.Event()
        self.manager: StreamableHTTPSessionManager | None = None
        self.server: Server = Server(name, version=VERSION)
        self.cache_file = HUB_DIR / "cache" / (safe(name) + ".json")
        self.cache: dict[str, Any] = {}
        self.set_spec(spec)
        self.code = code_stamp(spec)
        self._load_cache()

    # ------------------------------------------------------------------ config + cache

    def set_spec(self, spec: dict[str, Any]) -> None:
        self.spec = spec
        self.hash = spec_hash(spec)
        opts = spec.get("hub") if isinstance(spec.get("hub"), dict) else {}
        self.lazy = bool(opts.get("lazy", self.hub.defaults["lazy"]))
        self.idle = float(opts.get("idleMinutes", self.hub.defaults["idleMinutes"]))
        self.start_timeout = float(opts.get("startTimeout", self.hub.defaults["startTimeout"]))

    def _load_cache(self) -> None:
        try:
            c = read_json(self.cache_file)
        except (OSError, ValueError):
            c = {}
        ok = isinstance(c, dict) and c.get("hash") == self.hash
        if ok and c.get("code", "") != self.code:
            log.info("%s: scripts changed since the cache was saved, reading the lists again", self.name)
            ok = False
        self.cache = c if ok else {}
        self._apply(self.cache.get("capabilities"), self.cache.get("instructions"))

    def _save_cache(self) -> None:
        self.cache["hash"] = self.hash
        self.cache["code"] = self.code
        self.cache["saved"] = time.strftime("%Y-%m-%d %H:%M:%S")
        try:
            write_json(self.cache_file, self.cache)
        except OSError as exc:
            log.warning("%s: cache not written: %s", self.name, exc)

    def cached(self, key: str) -> list[Any] | None:
        v = self.cache.get(key)
        return v if isinstance(v, list) else None

    def cache_complete(self) -> bool:
        caps = self.cache.get("capabilities")
        if not isinstance(caps, dict):
            return False
        return all(self.cached(k) is not None for k, cap in LIST_CAP.items() if cap in caps)

    def drop_cache(self) -> None:
        self.cache = {}
        with contextlib.suppress(OSError):
            self.cache_file.unlink()

    def _apply(self, caps: Any, instructions: Any) -> None:
        """Advertise what the backend has: tools always (until known), prompts / resources / completions if it has them."""
        have = set(caps.keys()) if isinstance(caps, dict) else {"tools"}
        for rtype, rres in RESULT.items():
            if CAP_OF[rtype] in have:
                self.server.request_handlers[rtype] = self._handler(rtype, rres)
            else:
                self.server.request_handlers.pop(rtype, None)
        self.server.instructions = instructions if isinstance(instructions, str) else None

    def _handler(self, rtype: type, rres: type):
        async def handle(req: Any) -> types.ServerResult:
            return await self.forward(req, rres)

        return handle

    # ------------------------------------------------------------------ forwarding

    async def forward(self, req: Any, rres: type) -> types.ServerResult:
        key = LISTS.get(type(req))
        cursor = getattr(getattr(req, "params", None), "cursor", None)
        self.hits += 1
        self.last_hit = time.time()
        if key and not cursor and self.session is None:
            items = self.cached(key)
            if items is not None:
                self.cache_hits += 1
                return types.ServerResult(rres.model_validate({key: items}))
        is_call = isinstance(req, types.CallToolRequest)
        self.last_used = time.time()
        try:
            s = await self.ensure()
        except Exception as exc:  # noqa: BLE001
            msg = "[mcp-hub] %s 没启动起来：%s（日志：%s）" % (self.name, exc, self.log_file)
            if is_call:
                return types.ServerResult(types.CallToolResult(content=[types.TextContent(type="text", text=msg)], isError=True))
            raise McpError(types.ErrorData(code=types.INTERNAL_ERROR, message=msg)) from None
        self.active += 1
        try:
            # rebuilt from method + params: the parsed request still carries the client's jsonrpc / id fields
            body: dict[str, Any] = {"method": req.method}
            if getattr(req, "params", None) is not None:
                body["params"] = _dump(req.params)
            res = await s.send_request(types.ClientRequest(type(req).model_validate(body)), rres)
        except McpError as exc:
            self.errors += 1
            if exc.error.code == types.CONNECTION_CLOSED:
                self._dead("连接断开：%s" % exc.error.message)
                msg = "[mcp-hub] %s 的进程退出了，下次调用会自动重启：%s" % (self.name, exc.error.message)
                if is_call:
                    return types.ServerResult(types.CallToolResult(content=[types.TextContent(type="text", text=msg)], isError=True))
            raise
        except (anyio.ClosedResourceError, anyio.BrokenResourceError, anyio.EndOfStream) as exc:
            self.errors += 1
            self._dead("连接断开：%r" % exc)
            msg = "[mcp-hub] %s 的进程退出了，下次调用会自动重启" % self.name
            if is_call:
                return types.ServerResult(types.CallToolResult(content=[types.TextContent(type="text", text=msg)], isError=True))
            raise McpError(types.ErrorData(code=types.INTERNAL_ERROR, message=msg)) from None
        finally:
            self.active -= 1
            self.last_used = time.time()
        if is_call:
            self.calls += 1
        if key and not cursor and not getattr(res, "nextCursor", None):
            self.cache[key] = _dump(res).get(key, [])
            self._save_cache()
        return types.ServerResult(res)

    # ------------------------------------------------------------------ process lifecycle

    @property
    def log_file(self) -> Path:
        return HUB_DIR / "logs" / (safe(self.name) + ".log")

    async def ensure(self) -> ClientSession:
        if self.session is not None:
            return self.session
        async with self._lock:
            if self.session is not None:
                return self.session
            if self.state == "error" and time.time() - self.failed_at < 5:
                raise StartFailed(self.last_error or "刚刚启动失败")
            self._ready, self._stop, self._done = anyio.Event(), anyio.Event(), anyio.Event()
            self.state = "starting"
            self.starts += 1
            assert self.hub.tg is not None
            self.hub.tg.start_soon(self._run, self._ready, self._stop, self._done)
            try:
                with anyio.fail_after(self.start_timeout):
                    await self._ready.wait()
            except TimeoutError:
                self._stop.set()
                self.last_error = "%d 秒内没启动完成" % self.start_timeout
                raise StartFailed(self.last_error) from None
            if self.session is None:
                raise StartFailed(self.last_error or "启动失败")
            return self.session

    async def _run(self, ready: anyio.Event, stop: anyio.Event, done: anyio.Event) -> None:
        sp = self.spec
        env = {**os.environ, **{str(k): str(expand(v)) for k, v in (sp.get("env") or {}).items()}}
        params = StdioServerParameters(
            command=str(expand(sp["command"])), args=[str(expand(a)) for a in sp.get("args") or []], env=env,
            cwd=str(expand(sp.get("cwd") or HOME)),
        )
        self.log_file.parent.mkdir(parents=True, exist_ok=True)
        errlog = open(self.log_file, "a", encoding="utf-8", errors="replace")  # noqa: SIM115
        reason = None
        try:
            errlog.write("\n=== %s start %s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), params.command, " ".join(params.args)))
            errlog.flush()
            async with stdio_client(params, errlog=errlog) as (r, w):
                async with ClientSession(r, w, client_info=types.Implementation(name="mcp-hub", version=VERSION)) as s:
                    init = await s.initialize()
                    caps = _dump(init.capabilities)
                    self.cache.update({"capabilities": caps, "instructions": init.instructions,
                                       "serverInfo": _dump(init.serverInfo)})
                    self._apply(caps, init.instructions)
                    self.session = s
                    self.state = "running"
                    self.started_at = self.last_used = time.time()
                    self.last_error = None
                    log.info("%s: running", self.name)
                    ready.set()
                    reason = await self._watch(s, stop)
        except Exception as exc:  # noqa: BLE001
            reason = "%s: %s" % (type(exc).__name__, _first(exc))
            log.warning("%s: %s", self.name, reason)
        finally:
            self.session = None
            if stop.is_set() and reason in (None, "stop", "idle"):
                self.state = "stopped"
            else:
                self.state = "error"
                self.failed_at = time.time()
                self.last_error = reason or self.last_error or "进程退出了"
            with contextlib.suppress(Exception):
                errlog.write("=== %s %s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), self.state, reason or ""))
                errlog.close()
            ready.set()
            done.set()

    async def _watch(self, s: ClientSession, stop: anyio.Event) -> str:
        """Until stopped: ping every PING_SEC, stop after idleMinutes without calls (lazy servers)."""
        while True:
            with anyio.move_on_after(PING_SEC):
                await stop.wait()
                return "stop"
            if self.lazy and self.idle > 0 and self.active == 0 and self.last_used and \
                    time.time() - self.last_used > self.idle * 60:
                log.info("%s: idle %.0f min, stopping", self.name, self.idle)
                stop.set()
                return "idle"
            try:
                with anyio.fail_after(15):
                    await s.send_ping()
            except Exception as exc:  # noqa: BLE001
                return "ping 失败：%s" % _first(exc)

    def _dead(self, why: str) -> None:
        self.last_error = why
        if self._stop is not None:
            self._stop.set()

    async def stop(self) -> None:
        if self._stop is not None:
            self._stop.set()
        if self._done is not None and self.state in ("starting", "running"):
            with anyio.move_on_after(15):
                await self._done.wait()

    async def refresh_lists(self) -> None:
        """Fill the cache with every page of every list the backend has. A list that does not answer within a minute
        (a database server listing every table as a resource) is cached as empty rather than holding the warm-up."""
        s = await self.ensure()
        caps = self.cache.get("capabilities") or {}
        rtypes = {"tools": types.ListToolsResult, "prompts": types.ListPromptsResult,
                  "resources": types.ListResourcesResult, "resourceTemplates": types.ListResourceTemplatesResult}
        for key, cap in LIST_CAP.items():
            if cap not in caps:
                continue
            items: list[Any] = []
            cursor = None
            try:
                for _ in range(50):
                    params = types.PaginatedRequestParams(cursor=cursor) if cursor else None
                    req = LIST_REQ[key](method=LIST_METHOD[key], params=params)
                    with anyio.fail_after(60):
                        res = await s.send_request(types.ClientRequest(req), rtypes[key])
                    items += _dump(res).get(key, [])
                    cursor = res.nextCursor
                    if not cursor:
                        break
            except Exception as exc:  # noqa: BLE001
                if key == "tools":
                    raise
                log.warning("%s: %s list not cached: %s", self.name, key, _first(exc) if not isinstance(exc, TimeoutError) else "60 秒没回")
                items = self.cached(key) or []
            self.cache[key] = items
        self._save_cache()

    async def warm(self) -> None:
        """Start once to learn the lists, then stop again (lazy) or keep running."""
        async with self.hub.warm_limit:
            try:
                await self.refresh_lists()
                log.info("%s: cached %d tools", self.name, len(self.cached("tools") or []))
            except Exception as exc:  # noqa: BLE001
                log.warning("%s: warm-up failed: %s", self.name, _first(exc))
                return
            if self.lazy and self.active == 0:
                await self.stop()

    def view(self) -> dict[str, Any]:
        return {
            "name": self.name, "state": self.state, "lazy": self.lazy, "idleMinutes": self.idle,
            "tools": len(self.cached("tools") or []), "cached": bool(self.cache.get("capabilities")),
            "calls": self.calls, "errors": self.errors, "starts": self.starts, "active": self.active,
            "requests": self.hits, "from_cache": self.cache_hits, "last_request": _ts(self.last_hit),
            "last_error": self.last_error, "started_at": _ts(self.started_at) if self.session else None,
            "last_used": _ts(self.last_used), "command": self.spec.get("command"), "args": self.spec.get("args") or [],
            "log": str(self.log_file), "watched_files": len(code_files(self.spec)),
        }


class Hub:
    def __init__(self, config: Path, port: int) -> None:
        self.config = config
        self.port = port
        self.backends: dict[str, Backend] = {}
        self.defaults = dict(DEFAULTS)
        self.mtime = 0.0
        self.tg: anyio.abc.TaskGroup | None = None
        self.started = time.time()
        self.config_error: str | None = None
        self.skipped: list[str] = []
        self.server: uvicorn.Server | None = None
        self.warm_limit = anyio.Semaphore(int(DEFAULTS["warmParallel"]))
        self._reconcile_lock = anyio.Lock()

    def read(self) -> dict[str, dict[str, Any]]:
        data = read_json(self.config)
        if not isinstance(data, dict) or not isinstance(data.get("mcpServers"), dict):
            raise ValueError("缺少 \"mcpServers\"")
        hub = data.get("hub") if isinstance(data.get("hub"), dict) else {}
        self.defaults = {**DEFAULTS, **{k: hub[k] for k in DEFAULTS if k in hub}}
        servers = data["mcpServers"]
        self.skipped = sorted(n for n, s in servers.items() if not served(s))
        return {str(n): s for n, s in servers.items() if served(s)}

    async def reconcile(self) -> None:
        async with self._reconcile_lock:
            try:
                self.mtime = self.config.stat().st_mtime
                want = self.read()
                self.config_error = None
            except (OSError, ValueError) as exc:
                self.config_error = "%s 读不了：%s" % (self.config, exc)
                log.error(self.config_error)
                return
            for name in [n for n in self.backends if n not in want]:
                b = self.backends.pop(name)
                log.info("%s: removed from config", name)
                await b.stop()
                b._unmount.set()
            for name, spec in want.items():
                b = self.backends.get(name)
                if b is None:
                    b = Backend(self, name, spec)
                    self.backends[name] = b
                    await self._mount(b)
                    log.info("%s: added", name)
                elif spec_hash(spec) != b.hash:
                    log.info("%s: config changed, restarting", name)
                    await b.stop()
                    b.set_spec(spec)
                    b.code, b.code_seen = code_stamp(spec), ""
                    b.drop_cache()
                    b._apply(None, None)
                else:
                    b.set_spec(spec)
                    continue
                if not b.cache_complete() or not b.lazy:
                    assert self.tg is not None
                    self.tg.start_soon(b.warm)

    async def _mount(self, b: Backend) -> None:
        b.manager = StreamableHTTPSessionManager(app=b.server, stateless=True, json_response=True, security_settings=SECURITY)
        started = anyio.Event()

        async def keep() -> None:
            assert b.manager is not None
            async with b.manager.run():
                started.set()
                await b._unmount.wait()

        assert self.tg is not None
        self.tg.start_soon(keep)
        await started.wait()

    async def watch(self) -> None:
        while True:
            await anyio.sleep(WATCH_SEC)
            try:
                m = self.config.stat().st_mtime
            except OSError:
                continue
            if m != self.mtime:
                log.info("config changed: reloading")
                await self.reconcile()
            await self.check_code()

    async def check_code(self) -> None:
        """Restart a server whose scripts changed and read its lists again. A new stamp must be seen on two checks in
        a row (an editor still writing the file), and a server busy with a call waits for the next round."""
        async with self._reconcile_lock:
            for b in list(self.backends.values()):
                code = code_stamp(b.spec)
                if code == b.code:
                    b.code_seen = ""
                    continue
                if code != b.code_seen or b.active:
                    b.code_seen = code
                    continue
                log.info("%s: scripts changed, restarting and reading the lists again", b.name)
                await b.stop()
                b.code, b.code_seen = code, ""
                b.state = "stopped" if b.state == "error" else b.state
                b.failed_at = 0
                b.drop_cache()
                b._apply(None, None)
                assert self.tg is not None
                self.tg.start_soon(b.warm)

    async def stop_all(self) -> None:
        with anyio.move_on_after(20):
            async with anyio.create_task_group() as tg:
                for b in list(self.backends.values()):
                    tg.start_soon(b.stop)

    def view(self) -> dict[str, Any]:
        return {"version": VERSION, "pid": os.getpid(), "port": self.port, "config": str(self.config),
                "python": sys.executable, "started": _ts(self.started), "defaults": self.defaults,
                "config_error": self.config_error, "not_served": self.skipped,
                "servers": [b.view() for b in sorted(self.backends.values(), key=lambda x: x.name.lower())]}


# ---------------------------------------------------------------------- http


def _local(request: Request) -> bool:
    """Admin calls: loopback client, loopback Host, no foreign Origin."""
    client = request.client.host if request.client else ""
    if client not in ("127.0.0.1", "::1", "localhost"):
        return False
    host = (request.headers.get("host") or "").rsplit(":", 1)[0]
    if host not in ("127.0.0.1", "localhost", "[::1]"):
        return False
    origin = request.headers.get("origin")
    return not origin or re.match(r"^http://(127\.0\.0\.1|localhost)(:\d+)?$", origin) is not None


class McpEndpoint:
    """/mcp/<name>: the named server's streamable HTTP endpoint."""

    def __init__(self, hub: Hub) -> None:
        self.hub = hub

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        name = unquote(str(scope.get("path_params", {}).get("name", "")))
        b = self.hub.backends.get(name)
        if b is None or b.manager is None:
            known = ", ".join(sorted(self.hub.backends))
            await JSONResponse({"error": "mcp-hub 里没有这个服务器：%s（有：%s）" % (name, known)}, status_code=404)(scope, receive, send)
            return
        await b.manager.handle_request(scope, receive, send)


def build_app(hub: Hub) -> Starlette:
    async def status(request: Request) -> JSONResponse:
        return JSONResponse(hub.view())

    async def admin(request: Request) -> JSONResponse:
        if not _local(request):
            return JSONResponse({"error": "只接受本机请求"}, status_code=403)
        action = request.path_params["action"]
        name = unquote(request.path_params.get("name", "") or "")
        if action == "reload":
            await hub.reconcile()
            return JSONResponse({"ok": True, **hub.view()})
        if action == "shutdown":
            if hub.server is not None:
                hub.server.should_exit = True
            return JSONResponse({"ok": True})
        b = hub.backends.get(name)
        if b is None:
            return JSONResponse({"error": "没有这个服务器：%s" % name}, status_code=404)
        if action == "stop":
            await b.stop()
        elif action in ("restart", "start"):
            await b.stop()
            b.code, b.code_seen = code_stamp(b.spec), ""
            b.state = "stopped" if b.state == "error" else b.state
            b.failed_at = 0
            try:
                await b.refresh_lists()
            except Exception as exc:  # noqa: BLE001
                return JSONResponse({"ok": False, "error": _first(exc), "server": b.view()}, status_code=500)
        elif action == "forget":
            await b.stop()
            b.code, b.code_seen = code_stamp(b.spec), ""
            b.drop_cache()
            assert hub.tg is not None
            hub.tg.start_soon(b.warm)
        else:
            return JSONResponse({"error": "不认识的操作：%s" % action}, status_code=400)
        return JSONResponse({"ok": True, "server": b.view()})

    @contextlib.asynccontextmanager
    async def lifespan(app: Starlette):  # noqa: ARG001
        async with anyio.create_task_group() as tg:
            hub.tg = tg
            await hub.reconcile()
            tg.start_soon(hub.watch)
            write_json(HUB_DIR / "hub.json", {"pid": os.getpid(), "port": hub.port, "config": str(hub.config),
                                              "python": sys.executable, "script": str(Path(__file__).resolve()),
                                              "started": _ts(hub.started), "version": VERSION})
            log.info("mcp-hub %s on 127.0.0.1:%d, %d servers", VERSION, hub.port, len(hub.backends))
            try:
                yield
            finally:
                log.info("shutting down")
                await hub.stop_all()
                with contextlib.suppress(OSError):
                    (HUB_DIR / "hub.json").unlink()
                tg.cancel_scope.cancel()

    endpoint = McpEndpoint(hub)
    return Starlette(routes=[
        Route("/status", status, methods=["GET"]),
        Route("/health", lambda r: JSONResponse({"ok": True, "pid": os.getpid()}), methods=["GET"]),
        Route("/admin/{action}", admin, methods=["POST"]),
        Route("/admin/{action}/{name:path}", admin, methods=["POST"]),
        Route("/mcp/{name}", endpoint),
        Route("/mcp/{name}/", endpoint),
    ], lifespan=lifespan)


# ---------------------------------------------------------------------- main


def _first(exc: BaseException) -> str:
    """The first real message of an exception (ExceptionGroups nest the useful one)."""
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    if isinstance(exc, McpError):
        return exc.error.message
    return (str(exc) or type(exc).__name__).splitlines()[0][:300]


def _ts(t: float | None) -> str | None:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t)) if t else None


def _already_running(port: int) -> bool:
    import urllib.request

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # loopback: never through a proxy
    try:
        with opener.open("http://127.0.0.1:%d/health" % port, timeout=1.5) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001
        return False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="mcp-hub", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=os.environ.get("MCP_HUB_CONFIG") or str(DEFAULT_CONFIG))
    ap.add_argument("--port", type=int, default=0, help="默认取 all-mcp.json 的 hub.port，再没有就是 %d" % DEFAULT_PORT)
    a = ap.parse_args(argv)
    config = Path(a.config).expanduser()
    port = a.port
    if not port:
        try:
            port = int((read_json(config).get("hub") or {}).get("port") or DEFAULT_PORT)
        except Exception:  # noqa: BLE001
            port = DEFAULT_PORT
    (HUB_DIR / "logs").mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(HUB_DIR / "logs" / "hub.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    if sys.stderr is not None:
        root.addHandler(logging.StreamHandler(sys.stderr))
    for noisy in ("mcp.server.lowlevel.server", "mcp.server.streamable_http", "mcp.server.streamable_http_manager", "httpx"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    if _already_running(port):
        log.info("already running on port %d", port)
        return 0
    hub = Hub(config, port)
    server = uvicorn.Server(uvicorn.Config(build_app(hub), host="127.0.0.1", port=port, log_config=None,
                                           access_log=False, lifespan="on", timeout_graceful_shutdown=5))
    hub.server = server
    server.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
