r"""MCP Hub mode: all-mcp.json is the file you maintain, mcp.json is generated from it.

    ~/.kiro/settings/all-mcp.json   every MCP server as you write it (mcp.json's format + optional "hub" keys)
    ~/.kiro/settings/mcp.json       what Kiro / KiroCrew read: each stdio server becomes
                                    {"url": "http://127.0.0.1:<port>/mcp/<name>", disabled / autoApprove / ...}
                                    and is served by ONE shared hub process (mcphub/hub.py) for every session.
                                    Servers marked "hub": false, and url servers, are copied as they are.

Names, tool names and the disabled / autoApprove / disabledTools / timeout switches stay the same, so Kiro's own MCP
page, agents that list servers by name and this app's switches keep working.

on       一键切到 Hub 模式。第一次：all-mcp.json = 现在的 mcp.json（加 "hub" 块；要用会话自己浏览器 / 工作目录的服务器
         标 "hub": false），mcp.json = 生成的。之前还原过（all-mcp.json 还在）：直连期间对 mcp.json 的改动先收回
         all-mcp.json，再生成。然后启动 Hub、打开开机自启；Hub 起不来就把 mcp.json 改回直连。
sync     Hub 模式下别处对 mcp.json 的改动（Kiro 的 MCP 页、KiroCrew 加的服务器）收回 all-mcp.json，再生成 mcp.json。
off      一键还原原来模式：先收回别处的改动，mcp.json 改回直连写法，停 Hub、关开机自启。purge 时 all-mcp.json 一起删
         （完全回到没用 Hub 之前）；不 purge 就留着，随时一键切回。init / restore 是 on / off 的旧名字。

Modes: direct（没有 all-mcp.json）· hub（mcp.json 指向 Hub）· kept（直连，但 all-mcp.json 还留着）。

Every file change goes through the Writer: diff first, backup, undo in 修改记录.
"""

from __future__ import annotations

import copy
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .masking import MASK
from .model import Issue, Item
from .textio import ParseError, dump_json, json_style, load_json, norm, read_text, sha
from .writer import Change

DEFAULT_PORT = 18790
HUB_DEFAULTS = {"port": DEFAULT_PORT, "lazy": True, "idleMinutes": 20}
META_KEYS = ("disabled", "autoApprove", "disabledTools", "timeout")  # switches Kiro's own pages write to mcp.json
NOT_IN_URL_ENTRY = ("command", "args", "env", "cwd", "type", "hub", "url")
def _hub_script() -> Path:
    """hub.py next to this package; in the packaged exe a stable copy under ~/.kiro/mcp-hub/bin, because the
    onefile temp folder disappears when the app exits while the hub (and its autostart entry) must keep it."""
    bundled = Path(__file__).resolve().parent / "hubproc" / "hub.py"
    if not getattr(sys, "frozen", False):
        return bundled
    stable = Path.home() / ".kiro" / "mcp-hub" / "bin" / "hub.py"
    try:
        if not stable.is_file() or stable.read_bytes() != bundled.read_bytes():
            stable.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(bundled, stable)
        return stable
    except OSError:
        return bundled


HUB_SCRIPT = _hub_script()
STATE = "mcphub-state.json"
_URL = re.compile(r"^http://127\.0\.0\.1:(\d+)/mcp/([^/?#]+)/?$")
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # loopback: never through HTTP(S)_PROXY
_PY_CACHE: dict[str, str | None] = {}


# ---------------------------------------------------------------------- files


def files(home: Path) -> tuple[Path, Path, Path]:
    s = home / ".kiro" / "settings"
    return s / "mcp.json", s / "all-mcp.json", home / ".kiro" / "mcp-hub"


def _load(path: Path) -> tuple[str | None, Any]:
    if not path.is_file():
        return None, None
    text = read_text(path)
    return text, load_json(text) if text.strip() else {}


def mode(home: Path) -> str:
    """direct: no all-mcp.json · hub: mcp.json points at the hub · kept: direct again, all-mcp.json kept for later."""
    mcp_f, all_f, _ = files(home)
    if not all_f.is_file():
        return "direct"
    try:
        _, data = _load(mcp_f)
    except ParseError:
        return "hub"
    servers = ((data or {}).get("mcpServers") or {}) if isinstance(data, dict) else {}
    return "hub" if any(hub_entry_name(e) for e in servers.values()) else "kept"


def active(home: Path) -> bool:
    return mode(home) == "hub"


def is_global_mcp(path: str, home: Path) -> bool:
    return norm(path).lower() == norm(files(home)[0]).lower()


def is_all_mcp(path: str, home: Path) -> bool:
    return norm(path).lower() == norm(files(home)[1]).lower()


# ---------------------------------------------------------------------- the rules


def served(spec: Any) -> bool:
    """Same rule as hub.py: a stdio server not marked "hub": false."""
    if not isinstance(spec, dict) or spec.get("hub") is False:
        return False
    if spec.get("url") or str(spec.get("type") or "").lower() in ("http", "sse", "streamable-http", "streamablehttp"):
        return False
    return bool(spec.get("command"))


def hub_only(spec: Any) -> bool:
    """A server the hub runs for another client only (AWS Quick's copy with its own env): never written to mcp.json."""
    return isinstance(spec, dict) and isinstance(spec.get("hub"), dict) and spec["hub"].get("export") is False


def direct_reason(name: str, spec: Any) -> str | None:
    """Why a server should stay one-per-session: it drives the session's own browser, or works in its folder."""
    if not isinstance(spec, dict) or not spec.get("command"):
        return None
    args = [str(a) for a in spec.get("args") or []]
    line = (" ".join([str(spec.get("command"))] + args) + " " + name).lower()
    if re.search(r"playwright|puppeteer|chrome-devtools|browser", line):
        return "每个会话要有自己的浏览器"
    if any(a in (".", "./", ".\\", "${workspaceFolder}") for a in args):
        return "参数里有「.」：要以每个会话自己的工作目录为准"
    return None


def port_of(all_data: Any) -> int:
    try:
        return int(((all_data or {}).get("hub") or {}).get("port") or DEFAULT_PORT)
    except (TypeError, ValueError, AttributeError):
        return DEFAULT_PORT


def hub_url(port: int, name: str) -> str:
    return "http://127.0.0.1:%d/mcp/%s" % (port, quote(name, safe=""))


def hub_entry_name(entry: Any) -> str | None:
    """The server name a generated mcp.json entry points at, or None when it is not a hub url."""
    if not isinstance(entry, dict) or not isinstance(entry.get("url"), str):
        return None
    m = _URL.match(entry["url"])
    if not m:
        return None
    from urllib.parse import unquote

    return unquote(m.group(2))


def generate(all_data: dict[str, Any]) -> dict[str, Any]:
    """mcp.json from all-mcp.json."""
    port = port_of(all_data)
    out: dict[str, Any] = {}
    for k, v in all_data.items():
        if k == "hub":
            continue
        if k != "mcpServers":
            out[k] = copy.deepcopy(v)
            continue
        servers: dict[str, Any] = {}
        for name, spec in (v or {}).items():
            if hub_only(spec):
                continue
            if not isinstance(spec, dict):
                servers[name] = copy.deepcopy(spec)
            elif served(spec):
                e: dict[str, Any] = {"url": hub_url(port, name)}
                e.update({kk: copy.deepcopy(vv) for kk, vv in spec.items() if kk not in NOT_IN_URL_ENTRY})
                servers[name] = e
            else:
                servers[name] = {kk: copy.deepcopy(vv) for kk, vv in spec.items() if kk != "hub"}
        out["mcpServers"] = servers
    if "mcpServers" not in out:
        out["mcpServers"] = {}
    return out


def direct(all_data: dict[str, Any]) -> dict[str, Any]:
    """mcp.json without the hub: every server as written in all-mcp.json, minus the hub keys."""
    out = {k: copy.deepcopy(v) for k, v in all_data.items() if k != "hub"}
    out["mcpServers"] = {n: ({k: copy.deepcopy(v) for k, v in s.items() if k != "hub"} if isinstance(s, dict) else s)
                         for n, s in (all_data.get("mcpServers") or {}).items() if not hub_only(s)}
    return out


def pull(all_data: dict[str, Any], mcp_data: dict[str, Any], generated_before: list[str] | None) -> tuple[dict[str, Any], list[str]]:
    """Take into all-mcp.json what was changed in mcp.json by someone else. Returns (new all-mcp.json, notes)."""
    new = copy.deepcopy(all_data)
    src = new.setdefault("mcpServers", {})
    seen = (mcp_data or {}).get("mcpServers") or {}
    notes: list[str] = []
    for name, e in seen.items():
        if not isinstance(e, dict):
            continue
        s = src.get(name)
        if s is None:
            if hub_entry_name(e) is not None:
                notes.append("mcp.json 里的「%s」指向 Hub，但 all-mcp.json 里没有它：生成时去掉" % name)
            else:
                src[name] = copy.deepcopy(e)
                notes.append("「%s」是直接加在 mcp.json 里的：已收进 all-mcp.json" % name)
            continue
        if not isinstance(s, dict):
            continue
        if hub_entry_name(e) is None and (e.get("command") or e.get("url")):
            # someone wrote a full entry into mcp.json: that is the newest version of the server
            keep_hub = s.get("hub")
            body = {k: copy.deepcopy(v) for k, v in e.items()}
            if keep_hub is not None:
                body["hub"] = keep_hub
            if {k: v for k, v in body.items() if k != "hub"} != {k: v for k, v in s.items() if k != "hub"}:
                src[name] = body
                notes.append("「%s」在 mcp.json 里被直接改过：已按 mcp.json 更新 all-mcp.json" % name)
            continue
        for k in META_KEYS:
            if k in e and s.get(k) != e[k]:
                s[k] = copy.deepcopy(e[k])
                notes.append("「%s」的 %s 在 mcp.json 里改成了 %s：已收进 all-mcp.json" % (name, k, json.dumps(e[k], ensure_ascii=False)))
            elif k not in e and k in s:
                s.pop(k)
                notes.append("「%s」的 %s 在 mcp.json 里被去掉了：all-mcp.json 也去掉" % (name, k))
    for name in [n for n in list(src) if n not in seen and not hub_only(src[n])]:
        if generated_before is not None and name in generated_before:
            src.pop(name)
            notes.append("「%s」在 mcp.json 里被删掉了：all-mcp.json 也删掉（diff 里能看到，写入后可撤销）" % name)
        elif generated_before is not None:
            notes.append("「%s」是 all-mcp.json 里新加的：生成到 mcp.json" % name)
    return new, notes


# ---------------------------------------------------------------------- state (which names the last mcp.json had)


def _state(data_dir: Path) -> dict[str, Any]:
    f = data_dir / STATE
    try:
        d = json.loads(read_text(f)) if f.is_file() else {}
    except ValueError:
        d = {}
    return d if isinstance(d, dict) else {}


def remember(data_dir: Path, mcp_data: dict[str, Any]) -> None:
    from .writer import atomic_write

    names = sorted((mcp_data.get("mcpServers") or {}).keys())
    atomic_write(data_dir / STATE, json.dumps({"generated": names, "at": time.strftime("%Y-%m-%d %H:%M:%S")},
                                              ensure_ascii=False, indent=2) + "\n")


# ---------------------------------------------------------------------- plans (lists of Change for the Writer)


def _flag_direct(servers: dict[str, Any], names: list[str], notes: list[str]) -> None:
    for name in names:
        spec = servers.get(name)
        why = direct_reason(name, spec)
        if why and isinstance(spec, dict) and "hub" not in spec:
            spec["hub"] = False
            notes.append("「%s」不走 Hub，还是每个会话一份：%s（想改就把它的 \"hub\": false 删掉）" % (name, why))


def plan(action: str, home: Path, data_dir: Path, purge: bool = False) -> tuple[list[Change], list[str], str]:
    """(changes, notes, label) for on / sync / off. init / restore are the old names of on / off."""
    action = {"init": "on", "restore": "off"}.get(action, action)
    mcp_f, all_f, _ = files(home)
    try:
        mcp_text, mcp_data = _load(mcp_f)
        all_text, all_data = _load(all_f)
    except ParseError as exc:
        raise ValueError("读不了 MCP 配置：%s" % exc) from None
    m = mode(home)
    style = json_style(all_text or mcp_text or "")
    mcp_style = json_style(mcp_text or all_text or "")
    mcp_expect = sha(mcp_text) if mcp_text is not None else None
    mcp_op = "edit" if mcp_text is not None else "create"
    if not isinstance(mcp_data, dict):
        mcp_data = {"mcpServers": {}}
    if action == "on" and m == "direct":
        notes: list[str] = []
        new_all: dict[str, Any] = {"hub": dict(HUB_DEFAULTS)}
        new_all.update(copy.deepcopy(mcp_data))
        new_all.setdefault("mcpServers", {})
        _flag_direct(new_all["mcpServers"], list(new_all["mcpServers"]), notes)
        n = sum(1 for s in new_all["mcpServers"].values() if served(s))
        notes.insert(0, "%d 个服务器改由 Hub 统一运行（端口 %d），名字、工具名、开关都不变；原来的 mcp.json 内容原样放进 all-mcp.json"
                     % (n, port_of(new_all)))
        return ([Change(str(all_f), dump_json(new_all, style), None, "create"),
                 Change(str(mcp_f), dump_json(generate(new_all), style), mcp_expect, mcp_op)],
                notes, "一键切到 Hub 模式：mcp.json → all-mcp.json")
    if action not in ("on", "sync", "off"):
        raise ValueError("不认识的操作：%s" % action)
    if all_text is None:
        raise ValueError("还没切到过 Hub 模式（没有 all-mcp.json）")
    if not isinstance(all_data, dict):
        raise ValueError("all-mcp.json 不是 JSON 对象")
    if action == "on" and m == "hub":
        action = "sync"
    before = _state(data_dir).get("generated")
    if action == "on":  # kept: what changed in mcp.json while it was direct goes into all-mcp.json first
        new_all, notes = pull(all_data, mcp_data, before) if mcp_text is not None else (copy.deepcopy(all_data), [])
        old_names = set((all_data.get("mcpServers") or {}).keys())
        _flag_direct(new_all["mcpServers"], [x for x in new_all["mcpServers"] if x not in old_names], notes)
        notes.insert(0, "切回 Hub 模式：直连期间对 mcp.json 的改动先收进 all-mcp.json（下面列出），再生成走 Hub 的 mcp.json")
        changes = []
        if new_all != all_data:
            changes.append(Change(str(all_f), dump_json(new_all, json_style(all_text)), sha(all_text)))
        changes.append(Change(str(mcp_f), dump_json(generate(new_all), mcp_style), mcp_expect, mcp_op))
        return changes, notes, "一键切回 Hub 模式"
    if action == "sync":
        if m != "hub":
            raise ValueError("现在是直连模式：用「一键切到 Hub 模式」")
        new_all, notes = pull(all_data, mcp_data, before) if mcp_text is not None else (copy.deepcopy(all_data), [])
        changes = []
        if new_all != all_data:
            changes.append(Change(str(all_f), dump_json(new_all, json_style(all_text)), sha(all_text)))
        gen = dump_json(generate(new_all), mcp_style)
        if mcp_text is None or load_json(gen) != mcp_data:
            changes.append(Change(str(mcp_f), gen, mcp_expect, mcp_op))
        return changes, notes, "同步 all-mcp.json → mcp.json"
    # off
    notes = []
    new_all = all_data
    changes = []
    if m == "hub":
        new_all, notes = pull(all_data, mcp_data, before)  # switches made in Kiro's own MCP page are kept
        gen = dump_json(direct(new_all), mcp_style)
        if load_json(gen) != mcp_data:
            changes.append(Change(str(mcp_f), gen, mcp_expect, mcp_op))
    if purge:
        changes.append(Change(str(all_f), None, sha(all_text), "delete"))
        notes.append("删除 all-mcp.json：完全回到没用 Hub 之前，以后直接维护 mcp.json（删掉的文件有备份，「修改记录」里可撤销）")
    elif new_all != all_data:
        changes.append(Change(str(all_f), dump_json(new_all, json_style(all_text)), sha(all_text)))
    notes.insert(0, "mcp.json 改回原来的写法：每个会话自己启动服务器；停掉 Hub、关掉开机自启"
                 + ("" if purge else "。all-mcp.json 留着，随时可以一键切回 Hub"))
    return changes, notes, "一键还原原来模式" + ("（删除 all-mcp.json）" if purge else "")


def create_changes(home: Path, target: str) -> tuple[list[Change], list[str], str, str]:
    """A missing file made from the other one. (changes, notes, label, mode after).
    mcp: all-mcp.json there -> Hub-mode mcp.json generated from it; neither there -> an empty mcp.json.
    all: all-mcp.json from today's mcp.json, without switching (stays the original mode, ready for Hub)."""
    mcp_f, all_f, _ = files(home)
    mcp_text, mcp_data = _load(mcp_f)
    all_text, all_data = _load(all_f)
    if target == "mcp":
        if mcp_text is not None:
            raise ValueError("mcp.json 已经有了")
        if isinstance(all_data, dict):
            gen = generate(all_data)
            n = sum(1 for s in (all_data.get("mcpServers") or {}).values() if served(s))
            return ([Change(str(mcp_f), dump_json(gen, json_style(all_text or "")), None, "create")],
                    ["按 all-mcp.json 生成 mcp.json（Hub 写法，%d 个走 Hub），然后启动 Hub" % n],
                    "生成 mcp.json（按 all-mcp.json）", "hub")
        return ([Change(str(mcp_f), dump_json({"mcpServers": {}}), None, "create")],
                ["新建一个空的 mcp.json，之后用「添加 MCP」往里加服务器"], "新建 mcp.json", "direct")
    if target == "all":
        if all_text is not None:
            raise ValueError("all-mcp.json 已经有了")
        notes: list[str] = []
        new_all: dict[str, Any] = {"hub": dict(HUB_DEFAULTS)}
        new_all.update(copy.deepcopy(mcp_data) if isinstance(mcp_data, dict) else {})
        new_all.setdefault("mcpServers", {})
        _flag_direct(new_all["mcpServers"], list(new_all["mcpServers"]), notes)
        notes.insert(0, "按现在的 mcp.json 生成 all-mcp.json（%d 个服务器），先不切换：还是原来模式，mcp.json 不动；"
                        "想用 Hub 时再切过去" % len(new_all["mcpServers"]))
        return ([Change(str(all_f), dump_json(new_all, json_style(mcp_text or "")), None, "create")], notes,
                "生成 all-mcp.json（按 mcp.json，不切换）", "kept")
    raise ValueError("不认识的文件：%s" % target)


def server_changes(home: Path, name: str, field: str, value: bool) -> tuple[list[Change], list[str], str]:
    """One server from the MCP page: field "enabled" (both modes) or "hub" (走 Hub / 直连, Hub mode only)."""
    mcp_f, all_f, _ = files(home)
    m = mode(home)
    mcp_text, mcp_data = _load(mcp_f)
    all_text, all_data = _load(all_f)
    if field == "enabled":
        label = ("启用 " if value else "停用 ") + name
        if m == "hub":
            try:
                return toggle_changes(home, name, bool(value)), ["Hub 模式：开关写进 all-mcp.json，mcp.json 跟着重新生成"], label
            except KeyError:
                raise ValueError("all-mcp.json 里没有「%s」" % name) from None
        srv = ((mcp_data or {}).get("mcpServers") or {}).get(name) if isinstance(mcp_data, dict) else None
        if not isinstance(srv, dict):
            raise ValueError("mcp.json 里没有「%s」" % name)
        if value:
            srv.pop("disabled", None)
        else:
            srv["disabled"] = True
        return [Change(str(mcp_f), dump_json(mcp_data, json_style(mcp_text)), sha(mcp_text))], ["原来模式：直接改 mcp.json"], label
    if field != "hub":
        raise ValueError("不认识的字段：%s" % field)
    if m != "hub":
        raise ValueError("现在是原来模式：先切到 Hub 模式，再选哪些服务器走 Hub")
    srv = ((all_data or {}).get("mcpServers") or {}).get(name)
    if not isinstance(srv, dict):
        raise ValueError("all-mcp.json 里没有「%s」" % name)
    notes: list[str] = []
    if value:
        if srv.get("url") or not srv.get("command"):
            raise ValueError("「%s」是 url 服务器，客户端直接连，不能走 Hub" % name)
        if srv.get("hub") is False:
            srv.pop("hub")
        why = direct_reason(name, srv)
        notes.append("「%s」改成走 Hub：所有会话共用一份进程" % name + ("。注意：%s，走 Hub 后会共用同一份" % why if why else ""))
    else:
        srv["hub"] = False
        notes.append("「%s」改成直连：all-mcp.json 里写上 \"hub\": false，每个会话各自启动一份" % name)
    notes.append("mcp.json 跟着重新生成；已经开着的会话要新开或重启才换过去")
    changes = [Change(str(all_f), dump_json(all_data, json_style(all_text)), sha(all_text)),
               Change(str(mcp_f), dump_json(generate(all_data), json_style(mcp_text or all_text)),
                      sha(mcp_text) if mcp_text is not None else None, "edit" if mcp_text is not None else "create")]
    return changes, notes, "%s 改成%s" % (name, "走 Hub" if value else "直连")


def toggle_changes(home: Path, name: str, enabled: bool) -> list[Change]:
    """In Hub mode a server is switched in all-mcp.json, and mcp.json is generated again in the same change."""
    mcp_f, all_f, _ = files(home)
    all_text, all_data = _load(all_f)
    mcp_text, _ = _load(mcp_f)
    srv = (all_data.get("mcpServers") or {}).get(name)
    if not isinstance(srv, dict):
        raise KeyError(name)
    if enabled:
        srv.pop("disabled", None)
    else:
        srv["disabled"] = True
    return [Change(str(all_f), dump_json(all_data, json_style(all_text)), sha(all_text)),
            Change(str(mcp_f), dump_json(generate(all_data), json_style(mcp_text or all_text)), sha(mcp_text) if mcp_text is not None else None)]


def regenerated(home: Path, all_text_new: str) -> Change | None:
    """Saving all-mcp.json by hand: mcp.json follows in the same change."""
    mcp_f, _, _ = files(home)
    data = load_json(all_text_new)
    if not isinstance(data, dict) or not isinstance(data.get("mcpServers"), dict):
        raise ParseError("all-mcp.json 要有 \"mcpServers\" 对象")
    mcp_text, mcp_data = _load(mcp_f)
    gen = generate(data)
    if mcp_data == gen:
        return None
    return Change(str(mcp_f), dump_json(gen, json_style(mcp_text or all_text_new)), sha(mcp_text) if mcp_text is not None else None)


# ---------------------------------------------------------------------- the two files, backups


SNAP_DIR = "mcp-snapshots"
AUTO_KEEP = 30
_SID = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{4}$")


def _count(data: Any) -> tuple[int, int]:
    s = data.get("mcpServers") if isinstance(data, dict) else None
    s = s if isinstance(s, dict) else {}
    return len(s), sum(1 for e in s.values() if hub_entry_name(e))


def file_info(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"path": str(path), "exists": False}
    text = read_text(path)
    problem = None
    try:
        data = load_json(text) if text.strip() else {}
    except ParseError as exc:
        data, problem = None, str(exc)
    n, via = _count(data)
    return {"path": str(path), "exists": True, "size": path.stat().st_size, "servers": n, "via_hub": via,
            "mtime": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(path.stat().st_mtime)),
            "problem": problem, "sha": sha(text)}


def files_view(home: Path) -> dict[str, Any]:
    mcp_f, all_f, _ = files(home)
    return {"mcp": file_info(mcp_f), "all": file_info(all_f)}


def snapshot(home: Path, data_dir: Path, label: str = "", auto: bool = False) -> dict[str, Any]:
    """mcp.json and all-mcp.json as they are now (a missing file is recorded as missing), plus the mode."""
    from .writer import atomic_write

    mcp_f, all_f, _ = files(home)
    sid = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
    d = data_dir / SNAP_DIR / sid
    d.mkdir(parents=True, exist_ok=True)
    meta: dict[str, Any] = {"id": sid, "at": time.strftime("%Y-%m-%d %H:%M:%S"), "auto": auto, "mode": mode(home),
                            "label": (label or "").strip()[:120] or ("自动备份" if auto else "手动备份"), "files": {}}
    for key, f in (("mcp", mcp_f), ("all", all_f)):
        info = file_info(f)
        if info["exists"]:
            shutil.copy2(f, d / f.name)
        meta["files"][key] = {k: info.get(k) for k in ("exists", "servers", "via_hub", "size", "sha")}
    atomic_write(d / "meta.json", json.dumps(meta, ensure_ascii=False, indent=2) + "\n")
    _prune(data_dir)
    return meta


def list_snapshots(data_dir: Path) -> list[dict[str, Any]]:
    root = data_dir / SNAP_DIR
    rows = []
    if root.is_dir():
        for d in root.iterdir():
            f = d / "meta.json"
            if d.is_dir() and _SID.match(d.name) and f.is_file():
                try:
                    rows.append(json.loads(read_text(f)))
                except ValueError:
                    continue
    return sorted(rows, key=lambda r: r.get("id", ""), reverse=True)


def _prune(data_dir: Path) -> None:
    autos = [r for r in list_snapshots(data_dir) if r.get("auto")]
    for r in autos[AUTO_KEEP:]:
        shutil.rmtree(data_dir / SNAP_DIR / r["id"], ignore_errors=True)


def _snap(data_dir: Path, sid: str) -> dict[str, Any]:
    if not _SID.match(sid or ""):
        raise ValueError("备份编号不对：%s" % sid)
    meta = next((r for r in list_snapshots(data_dir) if r.get("id") == sid), None)
    if meta is None:
        raise ValueError("找不到这个备份：%s" % sid)
    return meta


def delete_snapshot(data_dir: Path, sid: str) -> None:
    _snap(data_dir, sid)
    shutil.rmtree(data_dir / SNAP_DIR / sid, ignore_errors=True)


def snapshot_changes(home: Path, data_dir: Path, sid: str) -> tuple[list[Change], list[str], str, dict[str, Any]]:
    """Put both files back as the backup has them: a file the backup did not have is deleted (that is how a backup
    taken in the original mode brings the original mode back)."""
    meta = _snap(data_dir, sid)
    d = data_dir / SNAP_DIR / sid
    changes: list[Change] = []
    for key, f in zip(("mcp", "all"), files(home)[:2]):
        cur = read_text(f) if f.is_file() else None
        expect = sha(cur) if cur is not None else None
        if (meta.get("files") or {}).get(key, {}).get("exists"):
            new = read_text(d / f.name)
            if new != cur:
                changes.append(Change(str(f), new, expect, "edit" if cur is not None else "create"))
        elif cur is not None:
            changes.append(Change(str(f), None, expect, "delete"))
    what = {"hub": "Hub 模式", "kept": "原来模式（all-mcp.json 保留）", "direct": "原来模式"}.get(meta.get("mode"), "")
    notes = ["恢复成 %s 时的两个文件（%s）；恢复前会先自动备份一次现在的样子" % (meta.get("at"), what)]
    if meta.get("mode") == "hub":
        notes.append("恢复后是 Hub 模式：会启动 Hub")
    else:
        notes.append("恢复后是原来模式：会停掉 Hub")
    return changes, notes, "恢复备份：%s（%s）" % (meta.get("label"), meta.get("at")), meta


# ---------------------------------------------------------------------- add servers from a pasted / dropped JSON


def _is_spec(d: Any) -> bool:
    return isinstance(d, dict) and (isinstance(d.get("command"), str) or isinstance(d.get("url"), str))


def parse_servers(text: str) -> dict[str, Any]:
    """{"mcpServers": {...}} · {"servers": {...}} (VS Code) · {"名字": {...}} · {"name": ..., "command": ...} ·
    or just the  "名字": {...}  part without the outer braces."""
    s = (text or "").strip()
    if not s:
        raise ValueError("没有内容：粘贴一段 JSON，或者选一个 .json 文件")
    if MASK in s:
        raise ValueError("内容里有「%s」：那是打码后的样子，要贴真实的值" % MASK)
    try:
        data = load_json(s)
    except ParseError as first:
        try:
            data = load_json("{" + s.rstrip().rstrip(",") + "}")
        except ParseError:
            raise ValueError(str(first)) from None
    if not isinstance(data, dict):
        raise ValueError("要是一个 JSON 对象")
    if isinstance(data.get("mcpServers"), dict):
        data = data["mcpServers"]
    elif isinstance(data.get("servers"), dict):
        data = data["servers"]
    elif _is_spec(data):
        name = data.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("单个服务器要写 \"name\"，或者写成 {\"名字\": {...}}")
        data = {name.strip(): {k: v for k, v in data.items() if k != "name"}}
    out: dict[str, Any] = {}
    for name, spec in data.items():
        if not _is_spec(spec):
            raise ValueError("「%s」不像 MCP 服务器配置：要有 command 或 url" % name)
        n = str(name).strip()
        if not n or "/" in n:
            raise ValueError("服务器名不对：「%s」" % name)
        out[n] = spec
    if not out:
        raise ValueError("里面没有服务器")
    return out


def add_changes(home: Path, text: str, overwrite: bool = False) -> tuple[list[Change], list[str], str]:
    new = parse_servers(text)
    mcp_f, all_f, _ = files(home)
    m = mode(home)
    target = all_f if m == "hub" else mcp_f
    t_text, t_data = _load(target)
    if t_data is None:
        t_data = {"mcpServers": {}}
    if not isinstance(t_data, dict):
        raise ValueError("%s 不是 JSON 对象" % target.name)
    servers = t_data.setdefault("mcpServers", {})
    clash = [n for n in new if n in servers]
    if clash and not overwrite:
        raise ValueError("这些名字已经有了：%s。勾上「覆盖同名的服务器」再试，或者换个名字" % "、".join(clash))
    notes: list[str] = []
    for name, spec in new.items():
        spec = copy.deepcopy(spec)
        old = servers.get(name)
        if m == "hub" and isinstance(old, dict) and "hub" in old and "hub" not in spec:
            spec["hub"] = old["hub"]
        servers[name] = spec
        notes.append(("覆盖「%s」" if old is not None else "新加「%s」") % name)
    style = json_style(t_text) if t_text else None
    if m == "hub":
        _flag_direct(servers, list(new), notes)
        notes.insert(0, "Hub 模式：写进 all-mcp.json，mcp.json 一起重新生成；Hub 几秒内自动接上新服务器")
        mcp_text, _ = _load(mcp_f)
        changes = [Change(str(all_f), dump_json(t_data, style), sha(t_text) if t_text is not None else None,
                          "edit" if t_text is not None else "create"),
                   Change(str(mcp_f), dump_json(generate(t_data), json_style(mcp_text) if mcp_text else style),
                          sha(mcp_text) if mcp_text is not None else None, "edit" if mcp_text is not None else "create")]
    else:
        notes.insert(0, "原来模式：直接写进 mcp.json" + ("（all-mcp.json 还留着，切回 Hub 时会自动收进去）" if m == "kept" else ""))
        changes = [Change(str(mcp_f), dump_json(t_data, style), sha(t_text) if t_text is not None else None,
                          "edit" if t_text is not None else "create")]
    return changes, notes, "添加 MCP：" + "、".join(new)


# ---------------------------------------------------------------------- the hub process


def _http(port: int, path: str, method: str = "GET", timeout: float = 2.0) -> Any:
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), data=b"" if method == "POST" else None, method=method)
    with _OPENER.open(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def hub_status(port: int) -> dict[str, Any] | None:
    try:
        return _http(port, "/status", timeout=2.0)
    except (urllib.error.URLError, OSError, ValueError):
        return None


def find_python(prefer: str | None = None) -> str | None:
    """A Python that has the mcp SDK (the hub's only dependency besides what mcp itself pulls in)."""
    key = prefer or ""
    if key in _PY_CACHE:
        return _PY_CACHE[key]
    cands: list[str] = []
    for c in (prefer, os.environ.get("KSM_HUB_PYTHON"), shutil.which("python"), shutil.which("python3")):
        if c:
            cands.append(c)
    if os.name == "nt":
        cands += sorted(glob.glob(r"C:\Python3*\python.exe"), reverse=True)
        cands += sorted(glob.glob(os.path.expandvars(r"%LOCALAPPDATA%\Programs\Python\Python3*\python.exe")), reverse=True)
    else:
        cands += ["/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"]
    cands.append(sys.executable)
    found = None
    for c in dict.fromkeys(cands):
        if not c or not Path(c).is_file() or "kirocrew-backend" in c.replace("\\", "/").lower():
            continue
        try:
            r = subprocess.run([c, "-c", "import mcp, uvicorn, starlette"], capture_output=True, timeout=20,
                               creationflags=_NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            continue
        if r.returncode == 0:
            found = c
            break
    _PY_CACHE[key] = found
    return found


_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def _windowless(py: str) -> str:
    if os.name == "nt":
        w = Path(py).with_name("pythonw.exe")
        if w.is_file():
            return str(w)
    return py


def start(home: Path, prefer_python: str | None = None, wait: float = 25.0) -> dict[str, Any]:
    _, all_f, hub_dir = files(home)
    _, all_data = _load(all_f)
    port = port_of(all_data)
    st = hub_status(port)
    if st:
        return {"ok": True, "already": True, "status": st}
    py = find_python(prefer_python)
    if not py:
        return {"ok": False, "error": "找不到装了 mcp 包的 Python：pip install mcp，或在设置里填 Hub 用的 Python"}
    hub_dir.mkdir(parents=True, exist_ok=True)
    cmd = [_windowless(py), str(HUB_SCRIPT), "--config", str(all_f), "--port", str(port)]
    kw: dict[str, Any] = {"cwd": str(home), "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                          "stderr": subprocess.DEVNULL, "close_fds": True}
    if os.name == "nt":
        # Started through WMI the hub is nobody's child: not in KiroCrew's (or Quick's) job object, so it is not
        # killed when the app that asked for it exits, and it gets the user's normal environment.
        if not _wmi_start(cmd, str(home)):
            base = 0x00000200 | 0x00000008 | _NO_WINDOW  # CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS | CREATE_NO_WINDOW
            try:
                subprocess.Popen(cmd, creationflags=base | 0x01000000, **kw)  # CREATE_BREAKAWAY_FROM_JOB
            except OSError:
                subprocess.Popen(cmd, creationflags=base, **kw)
    else:
        subprocess.Popen(cmd, start_new_session=True, **kw)
    t0 = time.time()
    while time.time() - t0 < wait:
        time.sleep(0.5)
        st = hub_status(port)
        if st:
            return {"ok": True, "status": st}
    return {"ok": False, "error": "Hub %d 秒内没起来：看日志 %s" % (wait, hub_dir / "logs" / "hub.log")}


def _wmi_start(cmd: list[str], cwd: str) -> bool:
    q = lambda s: "'" + s.replace("'", "''") + "'"  # noqa: E731 - PowerShell single-quoted string
    ps = ("$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{CommandLine=%s; CurrentDirectory=%s};"
          " $r.ReturnValue" % (q(subprocess.list2cmdline(cmd)), q(cwd)))
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True,
                           timeout=40, creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0 and r.stdout.strip().splitlines()[-1:] == [b"0"]


def admin(home: Path, action: str, name: str | None = None, port: int | None = None) -> dict[str, Any]:
    port = port or current_port(home)
    path = "/admin/%s" % action + ("/" + quote(name, safe="") if name else "")
    try:
        return _http(port, path, "POST", timeout=120.0)
    except urllib.error.HTTPError as exc:
        try:
            return {"ok": False, **json.loads(exc.read().decode("utf-8"))}
        except ValueError:
            return {"ok": False, "error": "HTTP %d" % exc.code}
    except (urllib.error.URLError, OSError) as exc:
        return {"ok": False, "error": "连不上 Hub（端口 %d）：%s" % (port, getattr(exc, "reason", exc))}


def current_port(home: Path) -> int:
    try:
        _, all_data = _load(files(home)[1])
    except ParseError:
        all_data = None
    return port_of(all_data)


def stop(home: Path, port: int | None = None) -> dict[str, Any]:
    port = port or current_port(home)
    if hub_status(port) is None:
        return {"ok": True, "already": True}
    r = admin(home, "shutdown", port=port)
    if r.get("ok"):
        for _ in range(40):
            if hub_status(port) is None:
                break
            time.sleep(0.5)
    return r


# ---------------------------------------------------------------------- autostart (at logon, outside KiroCrew)


def _autostart_file(home: Path) -> Path | None:
    if os.name == "nt":
        appdata = os.environ.get("APPDATA") or str(home / "AppData" / "Roaming")
        return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "kiro-mcp-hub.vbs"
    if sys.platform == "darwin":
        return home / "Library" / "LaunchAgents" / "dev.kiro.mcp-hub.plist"
    return home / ".config" / "autostart" / "kiro-mcp-hub.desktop"


def autostart(home: Path, on: bool | None, prefer_python: str | None = None) -> dict[str, Any]:
    f = _autostart_file(home)
    if f is None:
        return {"ok": False, "error": "这个系统不支持"}
    if on is None:
        return {"ok": True, "on": f.is_file(), "file": str(f)}
    if not on:
        if f.is_file():
            f.unlink()
        return {"ok": True, "on": False, "file": str(f)}
    py = find_python(prefer_python)
    if not py:
        return {"ok": False, "error": "找不到装了 mcp 包的 Python"}
    _, all_f, _ = files(home)
    f.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        q = lambda s: '""%s""' % s  # noqa: E731 - VBScript quoting
        line = "%s %s --config %s" % (q(_windowless(py)), q(HUB_SCRIPT), q(all_f))
        f.write_text('CreateObject("WScript.Shell").Run "%s", 0, False\r\n' % line, encoding="utf-8")
    elif sys.platform == "darwin":
        args = "".join("<string>%s</string>" % a for a in (py, str(HUB_SCRIPT), "--config", str(all_f)))
        f.write_text('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
                     '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n<plist version="1.0"><dict><key>Label</key>'
                     '<string>dev.kiro.mcp-hub</string><key>ProgramArguments</key><array>%s</array><key>RunAtLoad</key>'
                     '<true/></dict></plist>\n' % args, encoding="utf-8")
    else:
        f.write_text("[Desktop Entry]\nType=Application\nName=Kiro MCP Hub\nExec=%s %s --config %s\nX-GNOME-Autostart-enabled=true\n"
                     % (py, HUB_SCRIPT, all_f), encoding="utf-8")
    return {"ok": True, "on": True, "file": str(f)}


# ---------------------------------------------------------------------- process memory


def processes() -> list[dict[str, Any]]:
    """Every process: pid, ppid, name, ws (bytes), priv (bytes), cmd."""
    if os.name == "nt":
        ps = ("$ErrorActionPreference='SilentlyContinue';[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
              "Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,Name,WorkingSetSize,"
              "PrivatePageCount,CommandLine | ConvertTo-Json -Compress")
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True,
                           timeout=40, creationflags=_NO_WINDOW)
        try:
            rows = json.loads(r.stdout.decode("utf-8", errors="replace") or "[]")
        except ValueError:
            return []
        return [{"pid": int(x.get("ProcessId") or 0), "ppid": int(x.get("ParentProcessId") or 0), "name": x.get("Name") or "",
                 "ws": int(x.get("WorkingSetSize") or 0), "priv": int(x.get("PrivatePageCount") or 0),
                 "cmd": x.get("CommandLine") or ""} for x in (rows if isinstance(rows, list) else [rows])]
    r = subprocess.run(["ps", "-axo", "pid=,ppid=,rss=,comm=,args="], capture_output=True, timeout=20)
    out = []
    for line in r.stdout.decode("utf-8", errors="replace").splitlines():
        parts = line.split(None, 4)
        if len(parts) >= 4:
            out.append({"pid": int(parts[0]), "ppid": int(parts[1]), "ws": int(parts[2]) * 1024, "priv": int(parts[2]) * 1024,
                        "name": os.path.basename(parts[3]), "cmd": parts[4] if len(parts) > 4 else parts[3]})
    return out


def _signatures(all_data: Any) -> list[tuple[str, list[str]]]:
    """For each server, strings that show up in its processes' command lines (script path or package name)."""
    out = []
    for name, spec in ((all_data or {}).get("mcpServers") or {}).items():
        if not isinstance(spec, dict) or not spec.get("command"):
            continue
        sig = []
        for a in [str(x) for x in spec.get("args") or []]:
            if a.startswith("-") or a in (".", "/c", "/C", "tool", "run") or len(a) < 4:
                continue
            a = a.replace("\\", "/").lower()
            if re.search(r"\.(py|js|mjs|cjs|ts)$", a) or "/" in a or "@" in a or "mcp" in a:
                sig.append(re.sub(r"@latest$", "", a))
        if sig:
            out.append((name, sig))
    return out


def memory(home: Path) -> dict[str, Any]:
    """MCP processes on this machine grouped by who started them (each KiroCrew session, the hub, Kiro IDE, Quick...)."""
    procs = processes()
    by = {p["pid"]: p for p in procs}
    _, all_f, _ = files(home)
    try:
        _, all_data = _load(all_f)
        if all_data is None:
            _, all_data = _load(files(home)[0])
    except ParseError:
        all_data = None
    sigs = _signatures(all_data)
    hub_pid = None
    for p in procs:
        low = p["cmd"].replace("\\", "/").lower()
        if "hub.py" in low and any(m in low for m in ("mcphub", "mcp-hub", "hubproc")):
            hub_pid = p["pid"]
            break

    def server_of(cmd: str) -> str | None:
        c = cmd.replace("\\", "/").lower()
        m = re.search(r"kas_env_shim .*--server (\S+)", c)
        if m:
            return m.group(1) + "（转发壳）"
        # the servers whose script / package shows in the command line; the longest match wins, and servers that
        # run the same package (mysql dev + test, loki prod + test) are named together
        best, names = 0, []
        for name, sig in sigs:
            n = max((len(s) for s in sig if s in c), default=0)
            if n > best:
                best, names = n, [name]
            elif n and n == best:
                names.append(name)
        if names:
            return " / ".join(names)
        if re.search(r"kiro_crew (mcp-\w+)", c):
            return "KiroCrew 内置 " + re.search(r"kiro_crew (mcp-\w+)", c).group(1)
        m = re.search(r"(@[\w.-]+/)?[\w.-]*mcp[\w.-]*", c)
        return m.group(0) if m and "mcphub" not in m.group(0) else None

    def group_of(p: dict[str, Any]) -> str:
        cur, seen = p, set()
        while cur and cur["pid"] not in seen:
            seen.add(cur["pid"])
            c = cur["cmd"].lower()
            if cur["pid"] == hub_pid:
                return "MCP Hub（共享）"
            if "acp-server.js" in c:
                return "KiroCrew 会话 #%d" % cur["pid"]
            n = cur["name"].lower()
            if "quickwork-agent" in n or "amazon quick" in n:
                return "Amazon Quick"
            if n.startswith("kiro") and "kirocrew" not in n:
                return "Kiro IDE / CLI"
            if n.startswith("kirocrew"):
                return "KiroCrew"
            cur = by.get(cur["ppid"])
        return "其他"

    groups: dict[str, dict[str, Any]] = {}
    servers: dict[str, dict[str, Any]] = {}
    for p in procs:
        if p["pid"] == hub_pid:
            label = "mcp-hub 本身"
        else:
            label = server_of(p["cmd"])
        if not label or (p["pid"] != hub_pid and "acp-server.js" in p["cmd"]):
            continue
        g = group_of(p)
        gg = groups.setdefault(g, {"group": g, "procs": 0, "ws_mb": 0.0, "priv_mb": 0.0})
        gg["procs"] += 1
        gg["ws_mb"] += p["ws"] / 1048576
        gg["priv_mb"] += p["priv"] / 1048576
        ss = servers.setdefault(label, {"server": label, "procs": 0, "ws_mb": 0.0, "priv_mb": 0.0, "groups": set()})
        ss["procs"] += 1
        ss["ws_mb"] += p["ws"] / 1048576
        ss["priv_mb"] += p["priv"] / 1048576
        ss["groups"].add(g)
    rows_g = sorted(groups.values(), key=lambda x: -x["priv_mb"])
    rows_s = sorted(servers.values(), key=lambda x: -x["priv_mb"])
    for r in rows_g + rows_s:
        r["ws_mb"] = round(r["ws_mb"], 1)
        r["priv_mb"] = round(r["priv_mb"], 1)
    for r in rows_s:
        r["copies"] = len(r["groups"])
        r["groups"] = sorted(r["groups"])
    return {"at": time.strftime("%H:%M:%S"), "groups": rows_g, "servers": rows_s,
            "total": {"procs": sum(g["procs"] for g in rows_g), "ws_mb": round(sum(g["ws_mb"] for g in rows_g), 1),
                      "priv_mb": round(sum(g["priv_mb"] for g in rows_g), 1)}}


# ---------------------------------------------------------------------- what the page shows


def view(home: Path, data_dir: Path, prefer_python: str | None = None) -> dict[str, Any]:
    mcp_f, all_f, hub_dir = files(home)
    m = mode(home)
    out: dict[str, Any] = {"files": {"mcp": str(mcp_f), "all": str(all_f), "hub_dir": str(hub_dir)},
                           "script": str(HUB_SCRIPT), "mode": m, "active": m == "hub", "has_all": all_f.is_file(),
                           "problems": []}
    out["file_info"] = files_view(home)
    try:
        _mt, mcp_data = _load(mcp_f)
        _at, all_data = _load(all_f)
    except ParseError as exc:
        out["problems"].append(str(exc))
        return out
    port = port_of(all_data)
    st = hub_status(port)
    out.update({"port": port, "hub": st, "autostart": autostart(home, None).get("on")})
    src = (((all_data if m == "hub" else mcp_data) or {}).get("mcpServers") or {})
    all_src = ((all_data or {}).get("mcpServers") or {}) if isinstance(all_data, dict) else {}
    live = {s["name"]: s for s in (st or {}).get("servers") or []}
    gen = ((mcp_data or {}).get("mcpServers") or {}) if isinstance(mcp_data, dict) else {}
    rows = []
    for name, spec in src.items():
        if not isinstance(spec, dict):
            continue
        e = gen.get(name)
        via_hub = m == "hub" and served(spec)
        why = None
        if hub_only(spec):
            why = "Hub 里给 %s 单独开的一份，不写进 mcp.json" % ("AWS Quick" if spec["hub"].get("client") == "quick" else "其他客户端")
        elif m == "hub" and not via_hub:
            why = "写了 \"hub\": false" if spec.get("hub") is False else ("url 服务器，客户端直接连" if spec.get("url") else None)
        suggest = None
        if m != "hub":
            a = all_src.get(name)
            suggest = "all-mcp.json 里写了 \"hub\": false" if isinstance(a, dict) and a.get("hub") is False else direct_reason(name, spec)
        row = {"name": name, "served": via_hub, "disabled": bool(spec.get("disabled")),
               "transport": "http" if spec.get("url") else "stdio", "direct_reason": why, "suggest_direct": suggest,
               "command": " ".join([str(spec.get("command") or spec.get("url") or "")] + [str(x) for x in spec.get("args") or []])[:200],
               "in_mcp": e is not None, "points_to_hub": hub_entry_name(e) == name or hub_only(spec), "hub_only": hub_only(spec)}
        lv = live.get(name)
        if lv and via_hub:
            row.update({k: lv.get(k) for k in ("state", "tools", "calls", "errors", "starts", "last_used", "last_error", "lazy",
                                                "idleMinutes", "log", "requests", "from_cache", "last_request")})
        rows.append(row)
    out["servers"] = rows
    if m == "hub":
        try:
            changes, notes, _ = plan("sync", home, data_dir)
            out["drift"] = bool(changes)
            out["drift_notes"] = notes
        except ValueError as exc:
            out["problems"].append(str(exc))
    from . import clients

    out["clients"] = clients.view(home, all_data if m == "hub" else (all_data or mcp_data), m == "hub")
    out["python"] = find_python(prefer_python)
    return out


def issues(home: Path, data_dir: Path) -> list[Issue]:
    mcp_f, all_f, hub_dir = files(home)
    if mode(home) != "hub":
        return []
    out: list[Issue] = []
    try:
        _, all_data = _load(all_f)
        _, mcp_data = _load(mcp_f)
    except ParseError as exc:
        return [Issue("hub-config", "error", "all-mcp.json 读不了：%s" % exc, str(all_f), project="global")]
    port = port_of(all_data)
    uses_hub = any(hub_entry_name(e) for e in ((mcp_data or {}).get("mcpServers") or {}).values())
    if uses_hub and hub_status(port) is None:
        out.append(Issue("hub-down", "error", "MCP Hub 没在运行（端口 %d）：mcp.json 里走 Hub 的服务器现在都连不上。到「MCP Hub」页启动它" % port,
                         str(hub_dir / "logs" / "hub.log"), project="global", fix="hub-start"))
    try:
        changes, _notes, _ = plan("sync", home, data_dir)
    except ValueError:
        changes = []
    if changes:
        out.append(Issue("hub-drift", "warn", "mcp.json 和 all-mcp.json 对不上（可能在 Kiro 的 MCP 页面里改过）：到「MCP Hub」页点「同步」",
                         str(mcp_f), project="global", fix="hub-sync"))
    return out


def annotate(items: list[Item], home: Path) -> None:
    """Hub mode: say on the mcp.json items where the server really runs and where it is configured."""
    if not active(home):
        return
    for it in items:
        if it.kind == "mcp" and is_global_mcp(it.path, home):
            if hub_entry_name(it.raw.get(it.name) if isinstance(it.raw, dict) else None):
                it.notes.append("经 MCP Hub 运行（所有会话共用一个进程）；源配置在 all-mcp.json，开关会同时写两个文件")
            else:
                it.notes.append("不走 Hub（每个会话一份）；源配置在 all-mcp.json")
