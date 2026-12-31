"""`doctor`: what in the config will not work, or should change. Read only; the fixes go through the writer."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
from pathlib import Path
from typing import Iterable

from .constants import KIRO_INCLUSION, KIRO_TRIGGERS
from .model import Issue, Item

_SCRIPT_RE = re.compile(r"\.(py|sh|js|mjs|cjs|ts|ps1|cmd|bat|rb)$", re.I)


def check(items: list[Item], *, root: Path | None, project: str | None = None, windows: bool | None = None) -> list[Issue]:
    windows = (os.name == "nt") if windows is None else windows
    out: list[Issue] = []
    seen_names: dict[tuple[str, str], str] = {}
    secret_files: dict[str, tuple[Item, list[str]]] = {}
    for it in items:
        add = lambda code, level, msg, fix=None, _it=it: out.append(  # noqa: E731
            Issue(code, level, msg, _it.path, _it.id, project, fix))
        if it.problem:
            add("unreadable", "error", "%s：%s" % (Path(it.path).name, it.problem))
            continue
        if it.kind == "hook":
            _hook(it, add, root, windows, seen_names)
        elif it.kind == "steering" and "kiro" in it.tools:
            _steering(it, add)
        elif it.kind == "skill":
            if not it.detail.get("description"):
                add("skill_no_description", "warn", "skill「%s」的 SKILL.md 没有 description：agent 不知道什么时候该用它" % it.name)
            if not it.detail.get("name"):
                add("skill_no_name", "info", "skill「%s」的 SKILL.md 没写 name（会用文件夹名）" % it.name)
        if it.secrets:
            secret_files.setdefault(it.path, (it, []))[1].extend(x for x in it.secrets if x not in secret_files[it.path][1])
    for path, (it, where) in secret_files.items():  # one line per file, however many servers hold secrets
        name, shown = Path(path).name, "、".join(where[:4]) + (" 等 %d 处" % len(where) if len(where) > 4 else "")
        if it.scope == "project" and _git_tracked(Path(path), root):
            out.append(Issue("secret_in_git", "error", "%s 里有明文密钥（%s），而且这个文件会被 git 提交：改成环境变量引用，比如 ${GITLAB_TOKEN}"
                             % (name, shown), path, it.id, project))
        elif it.scope == "project":
            out.append(Issue("secret_plain", "warn", "%s 里有明文密钥（%s）：已被 git 忽略，但建议改成环境变量引用" % (name, shown),
                             path, it.id, project))
        else:
            out.append(Issue("secret_plain_global", "info", "%s 里有明文密钥（%s）：只在你本机，但改成环境变量更安全" % (name, shown),
                             path, it.id, project))
    return _dedupe(out)


def _hook(it: Item, add, root: Path | None, windows: bool, seen: dict[tuple[str, str], str]) -> None:  # noqa: ANN001
    d = it.detail
    if it.legacy:
        if d.get("trigger"):
            add("legacy_hook", "warn", "「%s」还是 IDE 0.x 的 .kiro.hook 旧格式，Kiro CLI 不读它：可以一键迁移成 v1" % it.name, "migrate")
        else:
            add("legacy_hook_manual", "warn", "「%s」是旧格式，触发方式 %s 在 v1 没有对应写法：要手动处理" % (it.name, d.get("legacy_trigger")))
        return
    if "kiro" in it.tools:
        if d.get("version") not in ("v1", None) and it.key == "0":
            add("hook_version", "warn", "%s 的 version 是 %r，现在只有 \"v1\"" % (d.get("file"), d.get("version")))
        if d.get("version") is None and it.key == "0":
            add("hook_no_version", "warn", "%s 缺少 \"version\": \"v1\"" % d.get("file"))
        trig = d.get("trigger")
        if not trig:
            add("hook_no_trigger", "error", "「%s」没有 trigger" % it.name)
        elif trig not in KIRO_TRIGGERS:
            add("hook_unknown_trigger", "warn", "「%s」的 trigger「%s」不在 Kiro 已知的触发器里（注意大小写，v1 用 PascalCase）" % (it.name, trig))
        if d.get("action") not in ("command", "agent"):
            add("hook_bad_action", "error", "「%s」的 action.type 应该是 command 或 agent" % it.name)
        if d.get("action") == "command" and not d.get("command"):
            add("hook_no_command", "error", "「%s」没写要跑的命令" % it.name)
        if d.get("action") == "agent" and not d.get("prompt"):
            add("hook_no_prompt", "error", "「%s」没写要给 agent 的提示" % it.name)
        k = (it.scope, it.name)
        if k in seen and seen[k] != it.path:
            add("hook_dup_name", "info", "有两个 hook 都叫「%s」（%s 和 %s）" % (it.name, Path(seen[k]).name, Path(it.path).name))
        seen.setdefault(k, it.path)
        commands = [str(d.get("command") or "")] if d.get("action") == "command" else []
    else:
        commands = [str(h.get("command") or "") for h in d.get("handlers") or [] if h.get("type", "command") == "command"]
    for cmd in commands:
        _command(it, cmd, add, root, windows)


def _command(it: Item, cmd: str, add, root: Path | None, windows: bool) -> None:  # noqa: ANN001
    if not cmd:
        return
    try:  # Windows paths keep their backslashes: not POSIX quoting there
        parts = [x.strip("\"'") for x in shlex.split(cmd, posix=not windows)]
    except ValueError:
        parts = cmd.split()
    if windows and parts and parts[0] == "python3":
        add("python3_on_windows", "warn", "「%s」用 python3 启动：Windows 上一般只有 python（或 py -3），这个 hook 会跑不起来" % it.name)
    if windows and parts and parts[0] in ("bash", "sh") and not _which(parts[0]):
        add("no_shell_on_windows", "warn", "「%s」要用 %s，这台 Windows 上没找到" % (it.name, parts[0]))
    base = root if (root is not None and it.scope == "project") else None
    for p in parts[1:] if len(parts) > 1 else parts:
        if "$" in p or "{{" in p or not _SCRIPT_RE.search(p):
            continue
        q = Path(os.path.expanduser(p))
        if not q.is_absolute():
            if base is None:
                continue
            q = base / p
        if not q.exists():
            add("hook_script_missing", "error", "「%s」要跑的脚本不存在：%s" % (it.name, p))


def _steering(it: Item, add) -> None:  # noqa: ANN001
    inc = str(it.detail.get("inclusion") or "always")
    if inc.startswith("always"):
        return
    if inc not in KIRO_INCLUSION:
        add("steering_bad_inclusion", "warn", "steering「%s」的 inclusion「%s」不认识，可用：always / fileMatch / manual / auto" % (it.name, inc))
    if inc == "fileMatch" and not it.detail.get("fileMatchPattern"):
        add("steering_no_pattern", "error", "steering「%s」是 fileMatch，但没写 fileMatchPattern：它永远不会被带上" % it.name)
    if inc == "auto" and not it.detail.get("description"):
        add("steering_auto_no_desc", "warn", "steering「%s」是 auto，要写 description，Kiro 才知道什么时候用" % it.name)


_TRACK_CACHE: dict[str, bool] = {}


def _git_tracked(path: Path, root: Path | None) -> bool:
    """True when git would commit the file: in a repo and not ignored. False when it cannot tell."""
    if root is None or not (root / ".git").exists():
        return False
    key = str(path)
    if key in _TRACK_CACHE:
        return _TRACK_CACHE[key]
    try:
        r = subprocess.run(["git", "-C", str(root), "check-ignore", "-q", str(path)], capture_output=True, timeout=5,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        tracked = r.returncode == 1  # 0 ignored, 1 not ignored, 128 error
    except (OSError, subprocess.SubprocessError):
        tracked = False
    _TRACK_CACHE[key] = tracked
    return tracked


def _which(name: str) -> bool:
    from shutil import which
    return which(name) is not None


def _dedupe(issues: Iterable[Issue]) -> list[Issue]:
    seen = set()
    out = []
    for i in issues:
        k = (i.code, i.path, i.message)
        if k not in seen:
            seen.add(k)
            out.append(i)
    order = {"error": 0, "warn": 1, "info": 2}
    return sorted(out, key=lambda i: (order.get(i.level, 3), i.path))
