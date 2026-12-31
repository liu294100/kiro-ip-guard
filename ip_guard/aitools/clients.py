"""The hub's other clients: KiroCrew's agent specs and AWS Quick's MCP config.

KiroCrew does not run mcp.json's servers from mcp.json: a rebuild copies each server into
~/.kiro/agents/kirocrew*.json and keeps the command it copied (a source that switched to a url never replaces a command
already there, and a url already there is never turned back into a command). So in Hub mode the copied entries are
switched to the hub url here, and switched back here when Hub mode is turned off.

AWS Quick keeps its own servers in ~/.quickwork/profiles/<profile>/mcp_config.json (and ~/.quickwork/mcp_config.json).
An entry that launches the same program with the same args and env as a server the hub runs points at that server;
one that differs (another env, another account) gets a hub-only copy in all-mcp.json named quick-<name>
("hub": {"export": false}, never written to mcp.json); servers that need the session's own browser, desktop or shell
stay direct. Quick reads its file at start only: it has to be restarted.

The entries as they were before routing are kept in the app data dir (clients-originals.json), so turning a client
off puts back exactly what was there. all-mcp.json's "hub" block holds the switches:
    "hub": {"clients": {"kirocrew": true, "quick": true}}       (absent: both on)
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

from . import mcphub
from .textio import ParseError, dump_json, json_style, load_json, norm, read_text, sha
from .writer import Change, atomic_write

CLIENTS = ("kirocrew", "quick")
LABEL = {"kirocrew": "KiroCrew", "quick": "AWS Quick"}
ORIGINALS = "clients-originals.json"
LAUNCH_KEYS = ("command", "args", "env", "cwd", "type")
AGENT_LAUNCH = LAUNCH_KEYS + ("x-kirocrew-derived",)  # the derived record describes the command it resolved
QUICK_KEEP_DIRECT = re.compile(r"local[-_]?shell|computer[-_]?use|windows-mcp|builder-mcp", re.I)
_HASH = re.compile(r"-[0-9a-f]{8}$")


# ---------------------------------------------------------------------- where

def agent_files(home: Path) -> list[Path]:
    d = home / ".kiro" / "agents"
    return sorted(p for p in d.glob("*.json") if p.is_file()) if d.is_dir() else []


def quick_files(home: Path) -> list[Path]:
    q = home / ".quickwork"
    out = [q / "mcp_config.json"] + sorted((q / "profiles").glob("*/mcp_config.json")) if q.is_dir() else []
    return [p for p in out if p.is_file()]


def is_quick_config(path: str, home: Path) -> bool:
    rel = norm(path).lower()
    h = norm(home).lower() + "/"
    if not rel.startswith(h):
        return False
    rel = rel[len(h):]
    return rel == ".quickwork/mcp_config.json" or re.fullmatch(r"\.quickwork/profiles/[^/]+/mcp_config\.json", rel) is not None


def enabled(all_data: Any, client: str) -> bool:
    c = (((all_data or {}).get("hub") or {}).get("clients") or {}) if isinstance(all_data, dict) else {}
    return c.get(client, True) is not False


hub_only = mcphub.hub_only


# ---------------------------------------------------------------------- matching

def _cmd_key(cmd: Any) -> str:
    base = str(cmd or "").replace("\\", "/").rsplit("/", 1)[-1].lower()
    base = re.sub(r"\.(exe|cmd|bat)$", "", base)
    return "python" if re.fullmatch(r"python(w|3(\.\d+)?)?", base) else base


def _args_key(args: Any) -> list[str]:
    return [str(a).replace("\\", "/").lower() for a in args or []]


def same_launch(a: Any, b: Any) -> bool:
    if not (isinstance(a, dict) and isinstance(b, dict) and a.get("command") and b.get("command")):
        return False
    return (_cmd_key(a["command"]) == _cmd_key(b["command"]) and _args_key(a.get("args")) == _args_key(b.get("args"))
            and (a.get("env") or {}) == (b.get("env") or {}))


def secret_refs(spec: Any) -> list[str]:
    """env keys whose value is a client-side secret reference (AWS Quick: secret://...): only that client resolves it."""
    env = spec.get("env") if isinstance(spec, dict) else None
    return sorted(k for k, v in (env or {}).items() if isinstance(v, str) and re.match(r"^\s*secret://", v, re.I))


def keep_direct(name: str, spec: dict[str, Any]) -> str | None:
    if secret_refs(spec):
        return "env 用了 Quick 的密钥引用（secret://），只有 Quick 自己能解开，保持直连"
    why = mcphub.direct_reason(name, spec)
    if why:
        return why
    line = name + " " + str(spec.get("command") or "") + " " + " ".join(str(a) for a in spec.get("args") or [])
    if QUICK_KEEP_DIRECT.search(line):
        return "本机 shell / 桌面操作类，保持直连"
    return None


# ---------------------------------------------------------------------- originals

def _originals(data_dir: Path) -> dict[str, dict[str, Any]]:
    f = data_dir / ORIGINALS
    try:
        d = json.loads(read_text(f)) if f.is_file() else {}
    except ValueError:
        d = {}
    return d if isinstance(d, dict) else {}


def _save_originals(data_dir: Path, d: dict[str, Any]) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    atomic_write(data_dir / ORIGINALS, json.dumps(d, ensure_ascii=False, indent=1) + "\n")


def _load(f: Path) -> tuple[str | None, Any]:
    try:
        text = read_text(f)
        return text, load_json(text) if text.strip() else {}
    except (OSError, ParseError):
        return None, None


# ---------------------------------------------------------------------- the reconcile

def reconcile(home: Path, data_dir: Path, all_after: dict[str, Any], hub_on: bool) -> tuple[list[Change], list[str], dict[str, Any]]:
    """What every client file must become for this all-mcp.json and mode. Returns (changes, notes, all-mcp.json with
    any hub-only copies the Quick entries need). The originals record is updated as a side effect: it only ever
    stores an entry as it was while direct, so writing it during a preview is harmless."""
    new_all = copy.deepcopy(all_after) if isinstance(all_after, dict) else {"mcpServers": {}}
    servers = new_all.setdefault("mcpServers", {})
    port = mcphub.port_of(new_all)
    served = {n for n, s in servers.items() if mcphub.served(s)}
    orig = _originals(data_dir)
    changes: list[Change] = []
    notes: list[str] = []

    def put_back(fkey: str, name: str, cur: dict[str, Any], target: str | None, keep_private: bool) -> dict[str, Any] | None:
        o = (orig.get(fkey) or {}).get(name)
        if not isinstance(o, dict):
            src = servers.get(target or name)
            if not isinstance(src, dict) or not src.get("command"):
                return None
            o = {k: v for k, v in src.items() if k != "hub"}
        new = {k: copy.deepcopy(v) for k, v in o.items() if k in AGENT_LAUNCH}
        if keep_private:  # Quick: its "_quick" record and the rest as they were
            new.update({k: copy.deepcopy(v) for k, v in o.items() if k not in AGENT_LAUNCH})
            new.update({k: copy.deepcopy(v) for k, v in cur.items() if k.startswith("_")})
        else:            # KiroCrew: switches changed while routed (disabled, autoApprove...) are kept
            new.update({k: copy.deepcopy(v) for k, v in cur.items() if k != "url" and k not in AGENT_LAUNCH})
        return new

    # --- KiroCrew agent specs
    on = hub_on and enabled(new_all, "kirocrew")
    n_route = n_back = 0
    for f in agent_files(home):
        text, data = _load(f)
        ms = data.get("mcpServers") if isinstance(data, dict) else None
        if text is None or not isinstance(ms, dict):
            continue
        fkey = norm(f).lower()
        changed = False
        for name, e in list(ms.items()):
            if not isinstance(e, dict):
                continue
            cur = mcphub.hub_entry_name(e)
            want = on and name in served
            if want and cur is None and e.get("command"):
                orig.setdefault(fkey, {})[name] = copy.deepcopy(e)
                ms[name] = {"url": mcphub.hub_url(port, name), **{k: v for k, v in e.items() if k not in AGENT_LAUNCH and k != "url"}}
                changed, n_route = True, n_route + 1
            elif want and cur == name and e["url"] != mcphub.hub_url(port, name):
                e["url"] = mcphub.hub_url(port, name)
                changed = True
            elif not want and cur is not None:
                back = put_back(fkey, name, e, cur, keep_private=False)
                if back is None:
                    notes.append("KiroCrew %s 里的「%s」指向 Hub，但找不到原来的启动命令：没动它" % (f.name, name))
                    continue
                ms[name] = back
                changed, n_back = True, n_back + 1
        if changed:
            changes.append(Change(str(f), dump_json(data, json_style(text)), sha(text)))
    if n_route:
        notes.append("KiroCrew：agent 配置里 %d 个服务器改成连 Hub（KiroCrew 的会话不读 mcp.json，读的是 ~/.kiro/agents/kirocrew*.json 里复制的那份）"
                     "；新开会话或重启 KiroCrew 后生效" % n_route)
    if n_back:
        notes.append("KiroCrew：agent 配置里 %d 个服务器改回原来的启动命令；新开会话或重启 KiroCrew 后生效" % n_back)

    # --- AWS Quick
    on = hub_on and enabled(new_all, "quick")
    n_route = n_back = 0
    made: list[str] = []
    for f in quick_files(home):
        text, data = _load(f)
        ms = data.get("mcpServers") if isinstance(data, dict) else None
        if text is None or not isinstance(ms, dict):
            continue
        fkey = norm(f).lower()
        changed = False
        for name, e in list(ms.items()):
            if not isinstance(e, dict):
                continue
            cur = mcphub.hub_entry_name(e)
            if on and cur is None and e.get("command") and not e.get("disabled") and not keep_direct(name, e):
                spec = {k: v for k, v in e.items() if not k.startswith("_")}
                target = next((n for n in served if not hub_only(servers[n]) and same_launch(spec, servers[n])), None) \
                    or next((n for n in served if hub_only(servers[n]) and same_launch(spec, servers[n])), None)
                if target is None:
                    base = str((e.get("_quick") or {}).get("name") or _HASH.sub("", name))
                    target, i = "quick-" + base, 2
                    while target in servers:
                        target, i = "quick-%s-%d" % (base, i), i + 1
                    servers[target] = {**copy.deepcopy(spec), "hub": {"export": False, "client": "quick"}}
                    served.add(target)
                    made.append(target)
                orig.setdefault(fkey, {})[name] = copy.deepcopy(e)
                ms[name] = {"url": mcphub.hub_url(port, target), **{k: copy.deepcopy(v) for k, v in e.items() if k.startswith("_")}}
                changed, n_route = True, n_route + 1
            elif on and cur is not None and cur in served and not keep_direct(name, (orig.get(fkey) or {}).get(name) or {}):
                if e["url"] != mcphub.hub_url(port, cur):
                    e["url"] = mcphub.hub_url(port, cur)
                    changed = True
            elif cur is not None:
                back = put_back(fkey, name, e, cur, keep_private=True)
                if back is None:
                    notes.append("Quick 里的「%s」指向 Hub，但找不到原来的配置：没动它" % name)
                    continue
                ms[name] = back
                changed, n_back = True, n_back + 1
        if changed:
            changes.append(Change(str(f), dump_json(data, json_style(text)), sha(text)))
    stale = [n for n, s in servers.items() if hub_only(s) and s["hub"].get("client") == "quick" and secret_refs(s)]
    for n in stale:  # a hub-only copy made from secret references can never log in: drop it
        servers.pop(n)
    if stale:
        notes.append("去掉 Hub 里 %d 个用不了的 Quick 专用副本（env 是 Quick 的密钥引用，Hub 解不开）：%s" % (len(stale), "、".join(stale)))
    if made:
        notes.append("Quick 有 %d 个服务器和 Kiro 的配置不一样（账号、地址等 env 不同），在 Hub 里另开一份，只给 Quick 用、不写进 mcp.json：%s"
                     % (len(made), "、".join(made)))
    if n_route:
        notes.append("AWS Quick：%d 个服务器改成连 Hub；playwright、local-shell、filesystem、computer-use 这类保持直连。"
                     "Quick 只在启动时读配置：要重启 AWS Quick 桌面端才生效" % n_route)
    if n_back:
        notes.append("AWS Quick：%d 个服务器改回原来的配置；要重启 AWS Quick 桌面端才生效" % n_back)
    _save_originals(data_dir, orig)
    return changes, notes, new_all


# ---------------------------------------------------------------------- what the page shows

def view(home: Path, all_data: Any, hub_on: bool) -> dict[str, Any]:
    servers = ((all_data or {}).get("mcpServers") or {}) if isinstance(all_data, dict) else {}
    out: dict[str, Any] = {}
    for client, finder in (("kirocrew", agent_files), ("quick", quick_files)):
        rows = []
        for f in finder(home):
            _text, data = _load(f)
            ms = data.get("mcpServers") if isinstance(data, dict) else None
            if not isinstance(ms, dict) or not ms:
                continue
            routed = sorted(n for n, e in ms.items() if mcphub.hub_entry_name(e))
            direct = []
            for n, e in ms.items():
                if not (isinstance(e, dict) and e.get("command")) or mcphub.hub_entry_name(e):
                    continue
                if client == "kirocrew":
                    if n not in servers:
                        continue  # KiroCrew's own servers and ones it got elsewhere: not ours to route
                    why = None if mcphub.served(servers[n]) else "all-mcp.json 里写了 \"hub\": false"
                else:
                    why = keep_direct(n, e) or ("已停用" if e.get("disabled") else None)
                direct.append({"name": n, "why": why})
            if client == "kirocrew" and not routed and not direct:
                continue
            rows.append({"path": str(f), "name": f.name, "routed": routed, "direct": direct})
        out[client] = {"label": LABEL[client], "enabled": enabled(all_data, client), "files": rows,
                       "routed": sum(len(r["routed"]) for r in rows),
                       "pending": sum(1 for r in rows for d in r["direct"] if d["why"] is None) if hub_on else 0}
    return out
