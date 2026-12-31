"""Readers shared by the three tools: Markdown files with front matter, skill folders, event-keyed hook files, MCP servers."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

from .. import masking
from ..model import Item
from ..textio import ParseError, first_line, front_matter, load_json, read_text


def files(base: Path, pattern: str) -> list[Path]:
    if not base.is_dir():
        return []
    try:
        return sorted(p for p in base.glob(pattern) if p.is_file())
    except OSError:
        return []


def broken(kind: str, tools: list[str], scope: str, path: Path, problem: str) -> Item:
    return Item(kind=kind, tools=tools, scope=scope, name=path.name, path=str(path), key="file",
                summary="读不了：" + problem, enabled=None, problem=problem)


def read_json_file(path: Path) -> tuple[Any, str | None]:
    try:
        return load_json(read_text(path)), None
    except ParseError as exc:
        return None, str(exc)
    except OSError as exc:
        return None, "打不开：%s" % exc.strerror


def md_item(kind: str, tools: list[str], scope: str, path: Path, name: str, *, base: Path | None = None) -> Item:
    """A steering / rules / agent Markdown file: its front matter is the detail, its first line the summary."""
    try:
        text = read_text(path)
    except OSError as exc:
        return broken(kind, tools, scope, path, "打不开：%s" % exc.strerror)
    fm, body, problem = front_matter(text)
    detail: dict[str, Any] = {k: masking.mask_obj(v, str(k)) for k, v in fm.items()}
    detail["chars"] = len(text)
    if base is not None:
        try:
            detail["rel"] = str(path.relative_to(base)).replace("\\", "/")
        except ValueError:
            pass
    summary = str(fm.get("description") or first_line(body) or "")
    it = Item(kind=kind, tools=tools, scope=scope, name=name, path=str(path), summary=summary[:160], detail=detail)
    if problem:
        it.problem = problem
    return it


def skill_items(base: Path, tools: list[str], scope: str) -> list[Item]:
    """<base>/<name>/SKILL.md, one item per skill folder."""
    out: list[Item] = []
    if not base.is_dir():
        return out
    for d in sorted(p for p in base.iterdir() if p.is_dir()):
        f = d / "SKILL.md"
        if not f.is_file():
            continue
        it = md_item("skill", tools, scope, f, d.name)
        fm_name = it.detail.get("name")
        it.detail["folder"] = d.name
        it.detail["files"] = sum(1 for _ in _walk_limited(d, 200))
        if fm_name and str(fm_name) != d.name:
            it.notes.append("front matter 的 name（%s）和文件夹名不一样" % fm_name)
        out.append(it)
    return out


def _walk_limited(d: Path, limit: int) -> Iterable[Path]:
    n = 0
    for p in d.rglob("*"):
        if p.is_file():
            n += 1
            yield p
            if n >= limit:
                return


def event_hook_items(data: Any, path: Path, tools: list[str], scope: str, *, toggle: str | None = "park",
                     editable: bool = True) -> list[Item]:
    """Claude Code settings / Codex hooks.json shape: {"hooks": {Event: [{matcher, hooks: [{type, command}]}]}}.

    One item per matcher group: that is what is switched off (taken out) and put back as a whole.
    """
    out: list[Item] = []
    hooks = data.get("hooks") if isinstance(data, dict) else None
    if not isinstance(hooks, dict):
        return out
    for event, groups in hooks.items():
        if not isinstance(groups, list):
            out.append(Item(kind="hook", tools=tools, scope=scope, name=str(event), path=str(path), key="%s#bad" % event,
                            summary="格式不对：%s 下面应该是数组" % event, enabled=None, problem="hooks.%s 不是数组" % event))
            continue
        for gi, group in enumerate(groups):
            if not isinstance(group, dict):
                continue
            matcher = str(group.get("matcher") or "")
            handlers = [h for h in group.get("hooks") or [] if isinstance(h, dict)]
            cmds = [masking.mask_text(str(h.get("command") or h.get("tool") or h.get("prompt") or "")) for h in handlers]
            detail = {
                "trigger": event,
                "matcher": matcher,
                "handlers": [
                    {k: (masking.mask_text(v) if isinstance(v, str) else masking.mask_obj(v, k)) for k, v in h.items()}
                    for h in handlers
                ],
            }
            out.append(Item(
                kind="hook", tools=tools, scope=scope, name="%s%s" % (event, (" · " + matcher) if matcher else ""),
                path=str(path), key="%s#%d" % (event, gi), summary=" ; ".join(c for c in cmds if c)[:160],
                enabled=True, toggle=toggle, editable=editable, detail=detail,
                secrets=masking.find_secrets(group), raw={str(event): [masking.mask_obj(group)]},
            ))
    return out


def mcp_items(servers: Any, path: Path, tools: list[str], scope: str, *, toggle: str | None, editable: bool,
              disabled_key: str | None = "disabled", enabled_key: str | None = None, key_prefix: str = "") -> list[Item]:
    out: list[Item] = []
    if not isinstance(servers, dict):
        return out
    for name, srv in servers.items():
        if not isinstance(srv, dict):
            continue
        enabled = True
        if disabled_key and srv.get(disabled_key) is True:
            enabled = False
        if enabled_key and srv.get(enabled_key) is False:
            enabled = False
        kind = "http" if (srv.get("url") or srv.get("type") in ("http", "sse")) else "stdio"
        target = srv.get("url") or " ".join([str(srv.get("command") or "")] + [str(a) for a in srv.get("args") or []])
        detail = {k: masking.mask_obj(v, str(k)) for k, v in srv.items()}
        detail["transport"] = kind
        out.append(Item(
            kind="mcp", tools=tools, scope=scope, name=str(name), path=str(path), key=key_prefix + str(name),
            summary=masking.mask_text(str(target)).strip()[:160], enabled=enabled, toggle=toggle, editable=editable,
            detail=detail, secrets=masking.find_secrets(srv), raw={str(name): masking.mask_obj(srv)},
        ))
    return out
