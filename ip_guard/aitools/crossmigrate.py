"""Move rules, skills, MCP servers, hooks and agents from other AI coding tools into Kiro.

Sources (file locations follow each tool's docs and the cc-switch user manual, github.com/farion1231/cc-switch):

  Claude Code         ~/.claude, ~/.claude.json            project: CLAUDE.md, .claude/, .mcp.json
  OpenAI Codex        ~/.codex ($CODEX_HOME), ~/.agents    project: AGENTS.override.md, .codex/, .agents/skills
  Google Antigravity  ~/.gemini/config, ~/.gemini/*.md     project: GEMINI.md, .agents/ (.agent/, _agents/, _agent/)
  GitHub Copilot CLI  ~/.copilot ($COPILOT_HOME)           project: .github/ (instructions, agents, skills, hooks, mcp.json)
  DeepSeek Harness    ~/.dsh ($DSH_HOME), cordis.patch.yml project: .dsh/
  goose               ~/.config/goose (Windows %APPDATA%\\Block\\goose\\config)   project: .goosehints
  MiMo Code           ~/.config/mimocode (OpenCode-based)  project: .mimocode/
  OpenCode            ~/.config/opencode                   project: opencode.json(c), .opencode/
  Pi                  ~/.pi/agent ($PI_CODING_AGENT_DIR)   project: .pi/
  自定义目录           AGENTS.md, rules/, skills/, mcp.json, settings.json, config.toml, agents/

Nothing is written here: `plan` lists what can be moved, `changes_for` turns the picked candidates into
`Change`s that go through the same diff -> backup -> undo path as every other write of Kiro 配置管理.
Source files are only read, never changed.  The project's own AGENTS.md is read by Kiro directly and is
not copied.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from . import mcphub
from .adapters.codex import codex_home
from .constants import KIRO_TRIGGERS
from .textio import ParseError, dump_json, front_matter, json_style, load_json, load_toml, read_text, sha
from .writer import Change

KINDS = ("steering", "skill", "mcp", "hook", "agent")
KIND_LABEL = {"steering": "规则 / Steering", "skill": "Skill", "mcp": "MCP 服务器", "hook": "Hook", "agent": "Agent"}
ALL_SOURCES = "all"

SOURCES: dict[str, dict[str, Any]] = {
    "claude": {"label": "Claude Code", "global": "~/.claude、~/.claude.json", "project": "CLAUDE.md、.claude/、.mcp.json"},
    "codex": {"label": "OpenAI Codex", "global": "~/.codex、~/.agents/skills", "project": "AGENTS.override.md、.codex/、.agents/skills"},
    "antigravity": {"label": "Google Antigravity", "global": "~/.gemini/config、~/.gemini/AGENTS.md / GEMINI.md",
                    "project": "GEMINI.md、.agents/"},
    "copilot": {"label": "GitHub Copilot CLI", "global": "~/.copilot", "project": ".github/"},
    "dsh": {"label": "DeepSeek Harness", "global": "~/.dsh（cordis.patch.yml、AGENTS.md、skills）", "project": ".dsh/"},
    "goose": {"label": "goose", "global": "~/.config/goose（Windows：%APPDATA%\\Block\\goose\\config）",
              "project": ".goosehints"},
    "mimo": {"label": "MiMo Code", "global": "~/.config/mimocode", "project": ".mimocode/"},
    "opencode": {"label": "OpenCode", "global": "~/.config/opencode", "project": "opencode.json、.opencode/"},
    "pi": {"label": "Pi", "global": "~/.pi/agent", "project": ".pi/"},
    "custom": {"label": "自定义目录", "global": "", "project": ""},
}
# Every source that reads the project-root AGENTS.md (Kiro reads it too, so it is never copied)
_READS_AGENTS_MD = {"codex", "antigravity", "copilot", "dsh", "goose", "mimo", "opencode", "pi"}

_TEXT_SUFFIXES = (".json", ".md", ".toml", ".hook", ".yaml", ".yml")  # what the writer may write (and undo)
_MAX_SKILL_FILES = 200
_MAX_FILE_BYTES = 2 * 1024 * 1024
_MCP_META = ("disabled", "autoApprove", "disabledTools", "timeout")
_EVENT_ALIASES = {
    "userpromptsubmitted": "UserPromptSubmit", "agentstop": "Stop", "precompaction": "PreCompact",
    "sessionstarted": "SessionStart", "sessionended": "SessionEnd",
}
_EVENT_MAP = {t.lower(): t for t in KIRO_TRIGGERS if t[:1].isupper()}
_EVENT_MAP.update(_EVENT_ALIASES)


class CrossMigrateError(Exception):
    pass


_LANG = "auto"


def set_language(language: str | None) -> None:
    """Language of the notes, file comments and errors this module produces (the UI language)."""
    global _LANG
    _LANG = language or "auto"


def _t(text: str) -> str:
    from ..i18n import translate

    return translate(_LANG, text)


@dataclass
class Candidate:
    """One thing that can be moved into Kiro."""

    kind: str
    name: str
    source: str            # the file (or folder) it comes from
    target: str            # where it goes in Kiro
    exists: bool = False   # the target already has a file / server / hook file of that name
    notes: list[str] = field(default_factory=list)
    text: str | None = None                                  # steering / agent: the new file
    files: list[tuple[str, str]] = field(default_factory=list)  # skill: (target, text) managed files
    copies: list[tuple[str, str]] = field(default_factory=list)  # skill: (source, target) other files, copied as-is
    server: dict[str, Any] | None = None                     # mcp: the Kiro spec
    hooks: list[dict[str, Any]] = field(default_factory=list)  # hook: Kiro v1 entries
    tool: str = ""                                           # the source key
    info_only: bool = False                                  # shown for information, nothing to migrate
    same: bool | None = None                                 # exists: True when Kiro already has identical content
    id: str = ""

    def __post_init__(self) -> None:
        if not self.id:
            raw = "%s|%s|%s|%s" % (self.kind, self.source, self.name, self.target)
            self.id = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]

    def row(self) -> dict[str, Any]:
        return {"id": self.id, "kind": self.kind, "kind_label": KIND_LABEL.get(self.kind, self.kind), "name": self.name,
                "source": self.source, "target": self.target, "exists": self.exists, "notes": list(self.notes),
                "tool": self.tool, "tool_label": SOURCES.get(self.tool, {}).get("label", self.tool),
                "info_only": self.info_only, "same": self.same}


# ------------------------------------------------------------------ reading helpers


def _slug(text: str) -> str:
    s = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff._-]+", "-", text.strip()).strip("-.").lower()
    return s or "item"


def _read(path: Path) -> str | None:
    try:
        if not path.is_file() or path.stat().st_size > _MAX_FILE_BYTES:
            return None
        return read_text(path)
    except (OSError, UnicodeDecodeError):
        return None


def strip_jsonc(text: str) -> str:
    """JSON with comments and trailing commas (opencode.jsonc, Copilot settings) -> plain JSON."""
    out: list[str] = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True
            out.append(c)
            i += 1
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
        else:
            out.append(c)
            i += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))


def _json(path: Path) -> Any:
    text = _read(path)
    if text is None or not text.strip():
        return None
    try:
        return load_json(text)
    except ParseError:
        try:
            return json.loads(strip_jsonc(text))
        except ValueError:
            return None


def _toml(path: Path) -> dict[str, Any]:
    text = _read(path)
    if not text:
        return {}
    try:
        return load_toml(text) or {}
    except ParseError:
        return {}


def load_yaml(text: str) -> Any:
    """YAML that may carry custom tags (cordis `!!js` expressions): tags are read as plain values."""
    try:
        import yaml
    except ImportError as exc:  # pragma: no cover - PyYAML ships with the app
        raise CrossMigrateError(_t("读取 YAML 需要 PyYAML：pip install PyYAML")) from exc

    class _Loader(yaml.SafeLoader):
        pass

    def _any_tag(loader: Any, _suffix: str, node: Any) -> Any:
        if isinstance(node, yaml.ScalarNode):
            return loader.construct_scalar(node)
        if isinstance(node, yaml.SequenceNode):
            return loader.construct_sequence(node, deep=True)
        return loader.construct_mapping(node, deep=True)

    _Loader.add_multi_constructor("!", _any_tag)
    _Loader.add_multi_constructor("tag:yaml.org,2002:js", _any_tag)
    try:
        return yaml.load(text, Loader=_Loader)  # noqa: S506 - SafeLoader subclass
    except yaml.YAMLError as exc:
        raise CrossMigrateError(_t("YAML 格式错误：%s") % str(exc).splitlines()[0]) from None


def _yaml(path: Path) -> Any:
    text = _read(path)
    if not text or not text.strip():
        return None
    try:
        return load_yaml(text)
    except CrossMigrateError:
        return None


def _md_files(base: Path, recursive: bool = True, suffix: str = ".md") -> list[Path]:
    if not base.is_dir():
        return []
    found = base.rglob("*" + suffix) if recursive else base.glob("*" + suffix)
    return sorted(p for p in found if p.is_file())


def _first_dir(*paths: Path) -> Path:
    for p in paths:
        if p.is_dir():
            return p
    return paths[0]


def _quote_yaml(value: str) -> str:
    return json.dumps(str(value), ensure_ascii=False)


def _expand(path: str, home: Path) -> Path:
    if path.startswith("~"):
        return home / path[1:].lstrip("/\\")
    return Path(path)


def _env_dir(name: str, home: Path) -> Path | None:
    """$NAME, honoured only for the real home folder (tests pass a fake one)."""
    value = os.environ.get(name)
    if value and Path(home) == Path.home():
        return Path(value).expanduser()
    return None


def kiro_base(owner_root: Path | None, home: Path) -> Path:
    return (owner_root / ".kiro") if owner_root is not None else (home / ".kiro")


def tool_home(source: str, home: Path) -> Path | None:
    """The tool's user-level configuration folder."""
    if source == "claude":
        return home / ".claude"
    if source == "codex":
        return codex_home(home)
    if source == "antigravity":
        return home / ".gemini" / "config"
    if source == "copilot":
        return _env_dir("COPILOT_HOME", home) or home / ".copilot"
    if source == "dsh":
        return _env_dir("DSH_HOME", home) or home / ".dsh"
    if source == "goose":
        xdg = _env_dir("XDG_CONFIG_HOME", home)
        appdata = _env_dir("APPDATA", home) or home / "AppData" / "Roaming"
        cands = [(xdg / "goose") if xdg else home / ".config" / "goose"]
        if os.name == "nt":
            cands.insert(0, appdata / "Block" / "goose" / "config")
        return _first_dir(*cands)
    if source == "mimo":
        return _first_dir(home / ".config" / "mimocode", home / ".mimocode")
    if source == "opencode":
        appdata = _env_dir("APPDATA", home) or home / "AppData" / "Roaming"
        return _first_dir(home / ".config" / "opencode", appdata / "opencode")
    if source == "pi":
        return _env_dir("PI_CODING_AGENT_DIR", home) or home / ".pi" / "agent"
    return None


def _project_agents_dirs(root: Path) -> list[Path]:
    """Antigravity's workspace folder and its accepted spellings."""
    return [root / n for n in (".agents", ".agent", "_agents", "_agent") if (root / n).is_dir()]


def source_dir(source: str, owner_root: Path | None, home: Path, folder: str | None = None) -> Path | None:
    """The tool's own folder for this scope (an explicit folder wins)."""
    if folder:
        return _expand(folder, home)
    if source not in SOURCES:
        raise CrossMigrateError(_t("不认识的来源：%s") % source)
    if owner_root is None:
        return tool_home(source, home)
    return {
        "claude": owner_root / ".claude", "codex": owner_root / ".codex", "antigravity": owner_root / ".agents",
        "copilot": owner_root / ".github", "dsh": owner_root / ".dsh", "goose": owner_root,
        "mimo": owner_root / ".mimocode", "opencode": owner_root / ".opencode", "pi": owner_root / ".pi",
    }.get(source)


def detect(owner_root: Path | None, home: Path) -> dict[str, bool]:
    """Which sources have something in this scope (cheap: folders and marker files only)."""
    out: dict[str, bool] = {}
    for key in SOURCES:
        if key == "custom":
            continue
        if owner_root is None:
            base = tool_home(key, home)
            hit = bool(base and base.is_dir())
            if key == "claude":
                hit = hit or (home / ".claude.json").is_file()
            if key == "antigravity":
                hit = hit or any((home / ".gemini" / n).is_file() for n in ("AGENTS.md", "GEMINI.md"))
        else:
            r = owner_root
            markers = {
                "claude": [r / ".claude", r / "CLAUDE.md", r / "CLAUDE.local.md", r / ".mcp.json"],
                "codex": [r / ".codex", r / "AGENTS.override.md", r / ".agents" / "skills"],
                "antigravity": [r / "GEMINI.md", *_project_agents_dirs(r)],
                "copilot": [r / ".github" / "copilot-instructions.md", r / ".github" / "instructions", r / ".github" / "agents",
                            r / ".github" / "skills", r / ".github" / "hooks", r / ".github" / "mcp.json", r / ".copilot"],
                "dsh": [r / ".dsh"],
                "goose": [r / ".goosehints"],
                "mimo": [r / ".mimocode", r / "mimocode.json"],
                "opencode": [r / ".opencode", r / "opencode.json", r / "opencode.jsonc"],
                "pi": [r / ".pi"],
            }[key]
            hit = any(m.exists() for m in markers)
        out[key] = hit
    return out


# ------------------------------------------------------------------ converters


def _patterns(value: Any) -> list[str]:
    if isinstance(value, list):
        items = [str(v).strip() for v in value]
    elif value:
        items = [x.strip() for x in str(value).split(",")]
    else:
        items = []
    return [p for p in items if p]


def rule_mode(fm: dict[str, Any]) -> tuple[str, list[str], list[str]]:
    """(Kiro inclusion, fileMatch patterns, notes) from a rule's front matter.

    Claude `paths` / `globs`, Copilot `applyTo`, Antigravity `trigger` (always_on, model_decision, glob, manual)
    and Kiro's own `inclusion` are understood.
    """
    notes: list[str] = []
    trig = str(fm.get("trigger") or fm.get("inclusion") or "").strip()
    pats = _patterns(fm.get("fileMatchPattern") or fm.get("globs") or fm.get("paths") or fm.get("applyTo"))
    if pats and all(p in ("**", "**/*", "*", "**/**") for p in pats):
        pats = []
    if trig == "manual":
        return "manual", [], notes
    if trig in ("model_decision", "auto"):
        if fm.get("description"):
            return "auto", [], notes
        notes.append(_t("原规则按模型判断加载，但没有 description：已改成始终加载"))
        return "always", [], notes
    if pats:
        notes.append(_t("原规则只对 %s 生效：已设成 fileMatch") % ", ".join(pats))
        return "fileMatch", pats, notes
    return "always", [], notes


def steering_text(body: str, *, label: str, src: Path, paths: Any = None, inclusion: str | None = None,
                  description: str | None = None, name: str | None = None) -> str:
    patterns = _patterns(paths)
    mode = inclusion or ("fileMatch" if patterns else "always")
    head = ["---", "inclusion: %s" % mode]
    if mode == "fileMatch" and patterns:
        head.append("fileMatchPattern: %s" % _quote_yaml(patterns[0] if len(patterns) == 1 else "{%s}" % ",".join(patterns)))
    if mode == "auto":
        head.append("name: %s" % _quote_yaml(name or src.stem))
        head.append("description: %s" % _quote_yaml(description or ""))
    head.append("---")
    origin = _t("<!-- 从 %s 迁移：%s -->") % (label, src.as_posix())
    return "\n".join(head) + "\n\n" + origin + "\n\n" + body.strip() + "\n"


def _env_refs(value: str) -> str:
    """OpenCode {env:NAME} -> ${NAME}."""
    return re.sub(r"\{env:([A-Za-z_][A-Za-z0-9_]*)\}", r"${\1}", value)


def mcp_spec(spec: Any) -> tuple[dict[str, Any] | None, list[str]]:
    """A Claude / Codex / Copilot / Antigravity / generic MCP server entry as a Kiro mcp.json entry."""
    notes: list[str] = []
    if not isinstance(spec, dict):
        return None, [_t("不是一个服务器对象")]
    out: dict[str, Any] = {}
    url = spec.get("url") or spec.get("serverUrl") or spec.get("httpUrl") or spec.get("uri")
    if url:
        out["url"] = str(url)
        headers = spec.get("headers") or spec.get("http_headers")
        if isinstance(headers, dict) and headers:
            out["headers"] = {str(k): str(v) for k, v in headers.items()}
        token_env = spec.get("bearer_token_env_var")
        if token_env:
            out.setdefault("headers", {})["Authorization"] = "Bearer ${%s}" % token_env
            notes.append(_t("Codex 的 bearer_token_env_var 换成了 Authorization 头：${%s}，请确认 Kiro 能读到这个环境变量") % token_env)
        if str(spec.get("type") or spec.get("transport") or "").lower() == "sse":
            notes.append(_t("原配置是 SSE 传输：Kiro 按 HTTP 连接这个地址，连不上时请换成服务器的 Streamable HTTP 地址"))
    elif spec.get("command"):
        out["command"] = str(spec["command"])
        args = spec.get("args")
        if isinstance(args, list) and args:
            out["args"] = [str(a) for a in args]
        env = spec.get("env")
        if isinstance(env, dict) and env:
            out["env"] = {str(k): str(v) for k, v in env.items()}
        if spec.get("cwd"):
            out["cwd"] = str(spec["cwd"])
    else:
        return None, [_t("既没有 command 也没有 url")]
    for key in _MCP_META:
        if key in spec:
            out[key] = spec[key]
    if spec.get("enabled") is False:
        out["disabled"] = True
    if any(k in spec for k in ("startup_timeout_sec", "tool_timeout_sec", "startup_timeout_ms")):
        notes.append(_t("Codex 的超时设置没有搬过来，需要的话在 Kiro 里设 timeout"))
    blob = json.dumps(out, ensure_ascii=False)
    if "${" in blob or "$" in blob.replace("${", ""):
        notes.append(_t("里面有环境变量引用：请确认 Kiro 启动时能读到这些环境变量"))
    return out, notes


def opencode_mcp(spec: Any) -> tuple[dict[str, Any] | None, list[str]]:
    """OpenCode / MiMo Code `mcp` entry ({type: local, command: [...], environment} or {type: remote, url})."""
    if not isinstance(spec, dict):
        return None, [_t("不是一个服务器对象")]
    generic: dict[str, Any] = {}
    command = spec.get("command")
    if isinstance(command, list) and command:
        generic["command"] = _env_refs(str(command[0]))
        if len(command) > 1:
            generic["args"] = [_env_refs(str(a)) for a in command[1:]]
    elif isinstance(command, str) and command:
        generic["command"] = command
        if isinstance(spec.get("args"), list):
            generic["args"] = spec["args"]
    if spec.get("url"):
        generic["url"] = _env_refs(str(spec["url"]))
        if isinstance(spec.get("headers"), dict):
            generic["headers"] = {k: _env_refs(str(v)) for k, v in spec["headers"].items()}
    env = spec.get("environment") or spec.get("env")
    if isinstance(env, dict):
        generic["env"] = {k: _env_refs(str(v)) for k, v in env.items()}
    if spec.get("cwd"):
        generic["cwd"] = spec["cwd"]
    if spec.get("enabled") is False or spec.get("disabled") is True:
        generic["disabled"] = True
    out, notes = mcp_spec(generic)
    if isinstance(spec.get("oauth"), dict) or spec.get("oauth") is True:
        notes.append(_t("原服务器用 OAuth 登录：迁移后需要在 Kiro 里重新登录"))
    return out, notes


def goose_mcp(name: str, ext: Any) -> tuple[dict[str, Any] | None, list[str]]:
    """goose `extensions` entry: stdio (cmd, args, envs), sse (uri), streamable_http (uri)."""
    if not isinstance(ext, dict):
        return None, [_t("不是一个扩展对象")]
    kind = str(ext.get("type") or "stdio").lower()
    if kind in ("builtin", "platform", "frontend", "inline_python"):
        return None, [_t("%s 是 goose 内置扩展（%s），Kiro 没有对应的 MCP 服务器") % (name, kind)]
    generic: dict[str, Any] = {}
    notes: list[str] = []
    if kind == "stdio":
        generic["command"] = ext.get("cmd") or ext.get("command")
        if isinstance(ext.get("args"), list):
            generic["args"] = ext["args"]
    else:
        generic["url"] = ext.get("uri") or ext.get("url")
        generic["type"] = kind
        if isinstance(ext.get("headers"), dict):
            generic["headers"] = ext["headers"]
    envs = ext.get("envs") or ext.get("env")
    if isinstance(envs, dict) and envs:
        generic["env"] = envs
    keys = ext.get("env_keys")
    if isinstance(keys, list) and keys:
        generic.setdefault("env", {}).update({str(k): "${%s}" % k for k in keys})
        notes.append(_t("goose 把 %s 存在系统钥匙串里：已写成 ${VAR} 引用，请在环境变量里设置") % "、".join(map(str, keys)))
    if ext.get("enabled") is False:
        generic["disabled"] = True
    out, more = mcp_spec(generic)
    return out, notes + more


def dsh_mcp(patch: Any) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """MCP servers in a DeepSeek Harness cordis.patch.yml: entries of @deepseek-ai/dsh-mcp-client (and the
    community OAuth client), each with config.serverName, transport, command / args / env or url / headers."""
    servers: dict[str, dict[str, Any]] = {}
    notes: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, list):
            for x in node:
                walk(x)
            return
        if not isinstance(node, dict):
            return
        plugin = str(node.get("name") or "")
        cfg = node.get("config")
        if "mcp-client" in plugin and isinstance(cfg, dict) and cfg.get("serverName"):
            name = str(cfg["serverName"])
            generic: dict[str, Any] = {}
            transport = str(cfg.get("transport") or ("stdio" if cfg.get("command") else "streamable-http")).lower()
            if transport == "stdio":
                generic["command"] = cfg.get("command")
                if isinstance(cfg.get("args"), list):
                    generic["args"] = cfg["args"]
                if isinstance(cfg.get("env"), dict):
                    generic["env"] = cfg["env"]
                if cfg.get("cwd"):
                    generic["cwd"] = cfg["cwd"]
            else:
                generic["url"] = cfg.get("url")
                if isinstance(cfg.get("headers"), dict):
                    generic["headers"] = cfg["headers"]
            if node.get("disabled") is True:
                generic["enabled"] = False
            servers.setdefault(name, generic)
            if "oauth" in plugin:
                notes.append(_t("%s 用 OAuth 登录（dsh-oauth-mcp-client）：迁移后需要在 Kiro 里重新登录") % name)
        for v in node.values():
            if isinstance(v, (list, dict)):
                walk(v)

    walk(patch)
    return servers, notes


def _handler_command(h: dict[str, Any], notes: list[str]) -> str | None:
    if h.get("command"):
        return str(h["command"])
    ps, sh = h.get("powershell"), h.get("bash") or h.get("sh")
    if ps and sh:
        notes.append(_t("原 hook 有 bash 和 powershell 两套命令：只保留了当前系统用的那一套"))
    if os.name == "nt" and ps:
        return 'powershell -NoProfile -ExecutionPolicy Bypass -Command "%s"' % str(ps).replace('"', '\\"')
    if sh:
        return str(sh)
    if ps:
        return 'pwsh -NoProfile -Command "%s"' % str(ps).replace('"', '\\"')
    return None


def hook_entries(data: Any, *, prefix: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Claude-style {"hooks": {Event: [{matcher, hooks: [{type, command|prompt, timeout}]}]}} and
    Copilot-style {"version": 1, "hooks": {preToolUse: [{type: command, bash, powershell, timeoutSec}]}}
    -> Kiro v1 entries."""
    notes: list[str] = []
    out: list[dict[str, Any]] = []
    hooks = data.get("hooks") if isinstance(data, dict) else None
    if not isinstance(hooks, dict):
        return out, notes
    for event, groups in hooks.items():
        trigger = _EVENT_MAP.get(str(event).lower())
        if trigger is None:
            notes.append(_t("%s 在 Kiro 里没有对应的触发时机，没迁移") % event)
            continue
        for gi, group in enumerate(groups if isinstance(groups, list) else []):
            if not isinstance(group, dict):
                continue
            matcher = str(group.get("matcher") or "").strip()
            handlers = group.get("hooks") if isinstance(group.get("hooks"), list) else [group]
            for hi, handler in enumerate(handlers):
                if not isinstance(handler, dict):
                    continue
                kind = str(handler.get("type") or "command")
                entry: dict[str, Any] = {"name": "%s-%s-%d-%d" % (prefix, _slug(trigger), gi + 1, hi + 1), "trigger": trigger}
                if matcher and matcher != "*":
                    entry["matcher"] = matcher
                if kind == "command":
                    cmd = _handler_command(handler, notes)
                    if not cmd:
                        notes.append(_t("%s 里有一个 hook 没有命令，没迁移") % event)
                        continue
                    entry["action"] = {"type": "command", "command": cmd}
                elif kind in ("prompt", "agent") and handler.get("prompt"):
                    entry["action"] = {"type": "agent", "prompt": str(handler["prompt"])}
                else:
                    notes.append(_t("%s 里有一个 %s 类型的 hook 没法转换") % (event, kind))
                    continue
                timeout = handler.get("timeout") or handler.get("timeoutSec")
                if timeout:
                    entry["timeout"] = timeout
                out.append(entry)
    if out:
        cmds = " ".join(str(e.get("action", {}).get("command") or "") for e in out)
        if re.search(r"CLAUDE_|CODEX_|COPILOT_|GEMINI_", cmds):
            notes.append(_t("命令里用到了原工具的环境变量（CLAUDE_* / CODEX_* / COPILOT_* 等）：Kiro 不会设置它们，请改成相对路径"))
        if any("matcher" in e for e in out):
            notes.append(_t("matcher 里的工具名（如 Bash、Edit、Write）请按 Kiro 的工具名核对"))
    return out, notes


# ------------------------------------------------------------------ discovery per tool

# A rule source: (file, short name, how it is included in the original tool, extra notes)
RuleSrc = tuple[Path, str, list[str]]


def _rules_for(source: str, base: Path | None, owner_root: Path | None, home: Path) -> list[RuleSrc]:
    out: list[RuleSrc] = []

    def add(path: Path, name: str, *notes: str) -> None:
        if path.is_file() and all(path != p for p, _n, _x in out):
            out.append((path, name, list(notes)))

    def add_dir(d: Path, prefix: str, *, recursive: bool = True, suffix: str = ".md") -> None:
        for f in _md_files(d, recursive, suffix):
            rel = f.relative_to(d).as_posix()
            stem = rel[: -len(suffix)] if rel.endswith(suffix) else rel
            add(f, "%s-%s" % (prefix, "-".join(_slug(x) for x in stem.split("/"))))

    if source == "claude":
        if owner_root is None:
            add(home / ".claude" / "CLAUDE.md", "claude-global")
            add_dir(home / ".claude" / "rules", "claude-rules")
        else:
            add(owner_root / "CLAUDE.md", "claude-project")
            add(owner_root / ".claude" / "CLAUDE.md", "claude-dot-claude")
            add(owner_root / "CLAUDE.local.md", "claude-local")
            add_dir(owner_root / ".claude" / "rules", "claude-rules")
    elif source == "codex":
        if owner_root is None and base is not None:
            add(base / "AGENTS.md", "codex-global")
            add(base / "AGENTS.override.md", "codex-global-override")
        elif owner_root is not None:
            add(owner_root / "AGENTS.override.md", "codex-override")
            if base is not None:
                add(base / "AGENTS.md", "codex-dot-codex")
    elif source == "antigravity":
        if owner_root is None:
            add(home / ".gemini" / "config" / "AGENTS.md", "antigravity-global")
            add(home / ".gemini" / "config" / "GEMINI.md", "antigravity-global-gemini")
            add(home / ".gemini" / "AGENTS.md", "antigravity-gemini-agents")
            add(home / ".gemini" / "GEMINI.md", "antigravity-gemini-md", _t("~/.gemini/GEMINI.md 也是 Gemini CLI 的全局提示词"))
            add_dir(home / ".gemini" / "config" / "rules", "antigravity-rules", recursive=False)
        else:
            add(owner_root / "GEMINI.md", "antigravity-gemini-md")
            for d in _project_agents_dirs(owner_root):
                add(d / "AGENTS.md", "antigravity-%s-agents" % _slug(d.name))
                add(d / "GEMINI.md", "antigravity-%s-gemini" % _slug(d.name))
                add_dir(d / "rules", "antigravity-rules", recursive=False)
    elif source == "copilot":
        if owner_root is None and base is not None:
            add(base / "copilot-instructions.md", "copilot-global")
            add_dir(base / "instructions", "copilot-instructions", suffix=".instructions.md")
        elif owner_root is not None:
            add(owner_root / ".github" / "copilot-instructions.md", "copilot-instructions")
            add_dir(owner_root / ".github" / "instructions", "copilot-instructions", suffix=".instructions.md")
    elif source == "goose":
        if owner_root is None and base is not None:
            add(base / ".goosehints", "goose-global-hints")
        elif owner_root is not None:
            add(owner_root / ".goosehints", "goose-hints")
    elif source in ("dsh", "mimo", "opencode"):
        prefix = {"dsh": "dsh", "mimo": "mimo", "opencode": "opencode"}[source]
        if base is not None and owner_root is None:
            add(base / "AGENTS.md", "%s-global" % prefix)
        elif base is not None:
            add(base / "AGENTS.md", "%s-dot-folder" % prefix)
    elif source == "pi":
        if base is not None:
            scope = "global" if owner_root is None else "project"
            if owner_root is None:
                add(base / "AGENTS.md", "pi-global")
            add(base / "SYSTEM.md", "pi-%s-system" % scope, _t("Pi 的 SYSTEM.md 会替换内置系统提示词；在 Kiro 里只是一条始终加载的规则"))
            add(base / "APPEND_SYSTEM.md", "pi-%s-append-system" % scope)
    elif source == "custom" and base is not None:
        for name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md", "SYSTEM.md", "INSTRUCTIONS.md", "RULES.md", ".goosehints"):
            add(base / name, "%s-%s" % (_slug(base.name), _slug(Path(name).stem or name)))
        for sub in ("rules", "steering", "instructions"):
            add_dir(base / sub, "%s-%s" % (_slug(base.name), sub))
    return out


def _prompt_templates(source: str, base: Path | None) -> list[Path]:
    """Pi prompt templates (/name commands) -> manual steering (#name in Kiro chat)."""
    if source == "pi" and base is not None:
        return _md_files(base / "prompts", recursive=False)
    if source == "custom" and base is not None:
        return _md_files(base / "prompts", recursive=False)
    return []


def _skill_roots(source: str, base: Path | None, owner_root: Path | None, home: Path) -> list[Path]:
    if source == "claude":
        return [home / ".claude" / "skills"] if owner_root is None else [owner_root / ".claude" / "skills"]
    if source == "codex":
        return [codex_home(home) / "skills", home / ".agents" / "skills"] if owner_root is None else [
            owner_root / ".agents" / "skills", owner_root / ".codex" / "skills"]
    if source == "antigravity":
        if owner_root is None:
            g = home / ".gemini"
            return [g / "config" / "skills", g / "antigravity-cli" / "skills", g / "skills"]
        return [d / "skills" for d in _project_agents_dirs(owner_root) if d.name != ".agents"] + \
            ([owner_root / ".agents" / "skills"] if not (owner_root / ".codex").exists() else [])
    if base is None:
        return []
    if source in ("mimo", "opencode"):
        return [base / "skills", base / "skill"]
    return [base / "skills"]


def _skill_dirs(source: str, base: Path | None, owner_root: Path | None, home: Path) -> list[Path]:
    out: list[Path] = []
    for r in _skill_roots(source, base, owner_root, home):
        if not r.is_dir():
            continue
        for d in sorted(x for x in r.iterdir() if x.is_dir() and not x.name.startswith(".")):
            if (d / "SKILL.md").is_file():
                out.append(d)
                continue
            versions = sorted(v for v in d.iterdir() if v.is_dir() and (v / "SKILL.md").is_file())  # skills/<pkg>/<ver>/
            if versions:
                out.append(versions[-1])
    return out


def _mcp_sources(source: str, base: Path | None, owner_root: Path | None, home: Path
                 ) -> list[tuple[str, dict[str, tuple[dict[str, Any] | None, list[str]]], list[str]]]:
    """(where, {name: (Kiro spec or None, notes)}, notes about the file)."""
    out: list[tuple[str, dict[str, tuple[dict[str, Any] | None, list[str]]], list[str]]] = []

    def generic(where: Path, servers: Any, conv=mcp_spec) -> None:  # noqa: ANN001
        if isinstance(servers, dict) and servers:
            out.append((str(where), {str(k): conv(v) for k, v in servers.items()}, []))

    def json_servers(f: Path) -> None:
        data = _json(f)
        if isinstance(data, dict):
            generic(f, data.get("mcpServers") or data.get("servers") or data.get("mcp_servers"))

    def opencode_file(f: Path) -> None:
        data = _json(f)
        mcp = data.get("mcp") if isinstance(data, dict) else None
        if isinstance(mcp, dict) and isinstance(mcp.get("servers"), dict):  # OpenCode 2 format
            mcp = mcp["servers"]
        generic(f, mcp, opencode_mcp)

    if source == "claude":
        cj = _json(home / ".claude.json")
        if owner_root is None:
            if isinstance(cj, dict):
                generic(home / ".claude.json", cj.get("mcpServers"))
        else:
            json_servers(owner_root / ".mcp.json")
            projects = cj.get("projects") if isinstance(cj, dict) else None
            if isinstance(projects, dict):
                want = os.path.normcase(os.path.normpath(str(owner_root)))
                for key, val in projects.items():
                    if os.path.normcase(os.path.normpath(str(key))) == want and isinstance(val, dict) \
                            and isinstance(val.get("mcpServers"), dict) and val["mcpServers"]:
                        out.append((_t("%s（本项目的 local 服务器）") % (home / ".claude.json"),
                                    {str(k): mcp_spec(v) for k, v in val["mcpServers"].items()}, []))
    elif source == "codex":
        cfg = (codex_home(home) if owner_root is None else owner_root / ".codex") / "config.toml"
        generic(cfg, _toml(cfg).get("mcp_servers"))
    elif source == "antigravity":
        if owner_root is None:
            json_servers(home / ".gemini" / "config" / "mcp_config.json")
        else:
            for d in _project_agents_dirs(owner_root):
                json_servers(d / "mcp_config.json")
    elif source == "copilot":
        if owner_root is None and base is not None:
            json_servers(base / "mcp-config.json")
        elif owner_root is not None:
            json_servers(owner_root / ".github" / "mcp.json")
            json_servers(owner_root / ".copilot" / "mcp-config.json")
    elif source == "dsh" and base is not None:
        files = [base / "cordis.patch.yml"] + sorted((base / "profiles").glob("*/cordis.patch.yml"))
        for f in files:
            patch = _yaml(f)
            if patch is None:
                continue
            servers, notes = dsh_mcp(patch)
            if servers:
                out.append((str(f), {k: mcp_spec(v) for k, v in servers.items()}, notes))
    elif source == "goose" and base is not None and owner_root is None:
        cfg = _yaml(base / "config.yaml")
        ext = cfg.get("extensions") if isinstance(cfg, dict) else None
        if isinstance(ext, dict) and ext:
            out.append((str(base / "config.yaml"), {str(k): goose_mcp(str(k), v) for k, v in ext.items()}, []))
    elif source in ("mimo", "opencode"):
        stem = "mimocode" if source == "mimo" else "opencode"
        files: list[Path] = []
        if owner_root is None and base is not None:
            files = [base / ("%s.json" % stem), base / ("%s.jsonc" % stem), base / "config.json"]
        elif owner_root is not None:
            files = [owner_root / ("%s.json" % stem), owner_root / ("%s.jsonc" % stem)]
            if base is not None:
                files += [base / ("%s.json" % stem), base / ("%s.jsonc" % stem)]
        for f in files:
            opencode_file(f)
    elif source == "pi" and base is not None:
        json_servers(base / "mcp.json")
    elif source == "custom" and base is not None:
        for name in ("mcp.json", "settings.json", "config.json", ".mcp.json", "mcp_config.json", "mcp-config.json"):
            json_servers(base / name)
        cfg = _toml(base / "config.toml")
        generic(base / "config.toml", cfg.get("mcp_servers") or cfg.get("mcpServers"))
        for name in ("opencode.json", "opencode.jsonc", "mimocode.json"):
            opencode_file(base / name)
        y = _yaml(base / "config.yaml")
        if isinstance(y, dict) and isinstance(y.get("extensions"), dict):
            out.append((str(base / "config.yaml"), {str(k): goose_mcp(str(k), v) for k, v in y["extensions"].items()}, []))
        p = _yaml(base / "cordis.patch.yml")
        if p is not None:
            servers, notes = dsh_mcp(p)
            if servers:
                out.append((str(base / "cordis.patch.yml"), {k: mcp_spec(v) for k, v in servers.items()}, notes))
    return out


def _hook_sources(source: str, base: Path | None, owner_root: Path | None, home: Path) -> list[tuple[Path, Any]]:
    files: list[Path] = []
    if source == "claude":
        files = [home / ".claude" / "settings.json"] if owner_root is None else [
            owner_root / ".claude" / "settings.json", owner_root / ".claude" / "settings.local.json"]
    elif source == "codex":
        files = [(codex_home(home) if owner_root is None else owner_root / ".codex") / "hooks.json"]
    elif source == "antigravity":
        files = [home / ".gemini" / "config" / "hooks.json"] if owner_root is None else [
            d / "hooks.json" for d in _project_agents_dirs(owner_root)]
    elif source == "copilot":
        if owner_root is None and base is not None:
            files = [base / "settings.json"] + sorted((base / "hooks").glob("*.json"))
        elif owner_root is not None:
            files = sorted((owner_root / ".github" / "hooks").glob("*.json")) + [
                owner_root / ".github" / "copilot" / "settings.json"]
    elif source == "custom" and base is not None:
        files = [base / "hooks.json", base / "settings.json"] + sorted((base / "hooks").glob("*.json"))
    out: list[tuple[Path, Any]] = []
    for f in files:
        data = _json(f)
        if isinstance(data, dict) and isinstance(data.get("hooks"), dict) and data["hooks"]:
            out.append((f, data))
    return out


def _agent_files(source: str, base: Path | None, owner_root: Path | None, home: Path) -> list[Path]:
    dirs: list[Path] = []
    if source == "claude":
        dirs = [home / ".claude" / "agents"] if owner_root is None else [owner_root / ".claude" / "agents"]
    elif source == "antigravity":
        dirs = [home / ".gemini" / "config" / "agents"] if owner_root is None else [
            d / "agents" for d in _project_agents_dirs(owner_root)]
    elif source == "copilot":
        dirs = [base / "agents"] if owner_root is None and base is not None else (
            [owner_root / ".github" / "agents"] if owner_root is not None else [])
    elif source in ("mimo", "opencode") and base is not None:
        dirs = [base / "agent", base / "agents"]
    elif source == "custom" and base is not None:
        dirs = [base / "agents"]
    files: list[Path] = []
    for d in dirs:
        files += _md_files(d, recursive=False)
        if source == "antigravity" and d.is_dir():
            files += sorted(p / "agent.md" for p in d.iterdir() if (p / "agent.md").is_file())
    return files


def _existing_mcp(kiro: Path, owner_root: Path | None, home: Path) -> dict[str, Any]:
    f = kiro / "settings" / "mcp.json"
    if owner_root is None and mcphub.active(home):
        f = mcphub.files(home)[1]  # hub mode: all-mcp.json is the list you maintain
    data = _json(f)
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    return servers if isinstance(servers, dict) else {}


def _mcp_name(name: str) -> str:
    return re.sub(r"[^0-9A-Za-z_.-]+", "-", name).strip("-") or "server"


# ------------------------------------------------------------------ plan


def plan(source: str, owner_root: Path | None, home: Path, kinds: Iterable[str] = KINDS,
         folder: str | None = None) -> list[Candidate]:
    """Everything of `source` (in this project, or global when owner_root is None) that can go into Kiro.
    source "all" scans every tool that has something in this scope."""
    kinds = set(kinds)
    if source == ALL_SOURCES:
        found = detect(owner_root, home)
        out: list[Candidate] = []
        seen: set[tuple[str, str]] = set()
        for key, hit in found.items():
            if not hit:
                continue
            for c in plan(key, owner_root, home, kinds):
                mark = (c.kind, c.name if c.kind == "mcp" else c.target)
                if c.info_only:
                    mark = ("info", c.source)
                if mark in seen:
                    continue
                seen.add(mark)
                out.append(c)
        return out

    info = SOURCES.get(source)
    if info is None:
        raise CrossMigrateError(_t("不认识的来源：%s") % source)
    if source == "custom" and not folder:
        raise CrossMigrateError(_t("请先选择要导入的目录"))
    label = info["label"]
    base = source_dir(source, owner_root, home, folder)
    if folder and (base is None or not base.is_dir()):
        raise CrossMigrateError(_t("目录不存在：%s") % folder)
    kiro = kiro_base(owner_root, home)
    prefix = _slug(source if source != "custom" else (base.name if base else "custom"))
    out = []

    def cand(*args: Any, **kw: Any) -> Candidate:
        c = Candidate(*args, **kw)
        c.tool = source
        out.append(c)
        return c

    if "steering" in kinds:
        for f, short, extra in _rules_for(source, base, owner_root, home):
            text = _read(f)
            if text is None or not text.strip():
                continue
            fm, body, _problem = front_matter(text)
            fm = fm if isinstance(fm, dict) else {}
            mode, pats, notes = rule_mode(fm)
            notes = extra + notes
            if re.search(r"(?m)^@\S", body):
                notes.append(_t("原文用 @文件 引用了其他文件：Kiro 不会展开，需要的话把内容并进来，或改成 #[[file:路径]]"))
            target = kiro / "steering" / ("%s.md" % _slug(short))
            cand("steering", short, str(f), str(target), exists=target.exists(), notes=notes,
                 text=steering_text(body, label=label, src=f, paths=pats, inclusion=mode,
                                    description=str(fm.get("description") or "") or None, name=short))
        for f in _prompt_templates(source, base):
            text = _read(f)
            if not text:
                continue
            fm, body, _problem = front_matter(text)
            short = "%s-prompt-%s" % (prefix, _slug(f.stem))
            target = kiro / "steering" / ("%s.md" % short)
            cand("steering", short, str(f), str(target), exists=target.exists(),
                 notes=[_t("原来是 /%s 提示词模板：在 Kiro 里是手动规则，聊天时用 #%s 引用；$1、$@ 这类参数不会被替换") % (f.stem, short)],
                 text=steering_text(body, label=label, src=f, inclusion="manual"))
        if owner_root is not None and source in _READS_AGENTS_MD and (owner_root / "AGENTS.md").is_file():
            cand("steering", "AGENTS.md", str(owner_root / "AGENTS.md"), _t("（Kiro 已直接读取）"), exists=True, info_only=True,
                 notes=[_t("Kiro 会自动读取项目根目录的 AGENTS.md，不需要迁移")])

    if "skill" in kinds:
        for d in _skill_dirs(source, base, owner_root, home):
            skill_name = d.parent.name if (d.parent / d.name / "SKILL.md").is_file() and re.match(r"^v?\d", d.name) else d.name
            target_dir = kiro / "skills" / skill_name
            c = cand("skill", skill_name, str(d), str(target_dir), exists=target_dir.exists())
            count = 0
            for f in sorted(d.rglob("*")):
                if not f.is_file() or any(part in ("__pycache__", ".git", "node_modules") for part in f.parts):
                    continue
                count += 1
                if count > _MAX_SKILL_FILES:
                    c.notes.append(_t("文件超过 %d 个，后面的没有带上") % _MAX_SKILL_FILES)
                    break
                dest = target_dir / f.relative_to(d)
                text = _read(f) if f.suffix.lower() in _TEXT_SUFFIXES else None
                if text is not None:
                    c.files.append((str(dest), text))
                else:
                    c.copies.append((str(f), str(dest)))
            if c.copies:
                c.notes.append(_t("另有 %d 个脚本 / 资源文件按原样复制（不在撤销范围内）") % len(c.copies))

    have: dict[str, Any] = {}
    if "mcp" in kinds:
        have = _existing_mcp(kiro, owner_root, home)
        target = str(mcphub.files(home)[1] if owner_root is None and mcphub.active(home) else kiro / "settings" / "mcp.json")
        seen_names: set[str] = set()
        for where, servers, file_notes in _mcp_sources(source, base, owner_root, home):
            for raw_name, (server, notes) in servers.items():
                name = _mcp_name(raw_name)
                if name in seen_names:
                    continue
                seen_names.add(name)
                notes = list(notes) + [n for n in file_notes if n.startswith(raw_name)]
                if name != raw_name:
                    notes.append(_t("服务器名「%s」含 Kiro 不接受的字符，改成了「%s」") % (raw_name, name))
                if server is None:
                    cand("mcp", name, where, target, exists=True, info_only=True, notes=[_t("没法转换：") + "；".join(notes)])
                    continue
                cand("mcp", name, where, target, exists=name in have, notes=notes, server=server)

    if "hook" in kinds:
        for f, data in _hook_sources(source, base, owner_root, home):
            entries, notes = hook_entries(data, prefix=prefix)
            if not entries:
                if notes:
                    cand("hook", f.name, str(f), "—", exists=True, info_only=True, notes=notes)
                continue
            target = kiro / "hooks" / ("%s-%s.json" % (prefix, _slug(f.stem)))
            cand("hook", _t("%s（%d 个）") % (f.name, len(entries)), str(f), str(target),
                 exists=target.exists(), notes=notes, hooks=entries)

    if "agent" in kinds:
        for f in _agent_files(source, base, owner_root, home):
            text = _read(f)
            if text is None:
                continue
            fm, body, _problem = front_matter(text)
            fm = fm if isinstance(fm, dict) else {}
            stem = f.parent.name if f.name == "agent.md" else re.sub(r"\.agent$", "", f.stem)
            name = str(fm.get("name") or stem)
            target = kiro / "agents" / ("%s.md" % _slug(name))
            notes = []
            dropped = [k for k in ("tools", "model", "color", "permissionMode", "mode", "temperature", "target",
                                   "disable-model-invocation", "user-invocable", "permission") if k in fm]
            if dropped:
                notes.append(_t("%s 字段没有搬过来：Kiro 的 agent 用自己的工具和模型设置") % "、".join(dropped))
            if str(fm.get("mode") or "") == "subagent":
                notes.append(_t("原来是子代理（mode: subagent）"))
            head = ["---", "name: %s" % _quote_yaml(name)]
            if fm.get("description"):
                head.append("description: %s" % _quote_yaml(str(fm["description"])))
            head.append("---")
            new = "\n".join(head) + _t("\n\n<!-- 从 %s 迁移：%s -->\n\n%s\n") % (label, f.as_posix(), body.strip())
            cand("agent", name, str(f), str(target), exists=target.exists(), notes=notes, text=new)
    for c in out:
        if c.exists and not c.info_only:
            c.same = is_same(c, have)
    return out


def _same_text(path: str, text: str) -> bool:
    p = Path(path)
    try:
        return p.is_file() and read_text(p).replace("\r\n", "\n") == text.replace("\r\n", "\n")
    except OSError:
        return False


def _same_bytes(a: str, b: str) -> bool:
    try:
        pa, pb = Path(a), Path(b)
        return pb.is_file() and pa.stat().st_size == pb.stat().st_size and pa.read_bytes() == pb.read_bytes()
    except OSError:
        return False


def is_same(c: Candidate, existing_mcp: dict[str, Any]) -> bool:
    """True when writing this candidate would not change what Kiro already has."""
    if c.kind in ("steering", "agent") and c.text is not None:
        return _same_text(c.target, c.text)
    if c.kind == "skill":
        return all(_same_text(p, t) for p, t in c.files) and all(_same_bytes(s, d) for s, d in c.copies)
    if c.kind == "mcp" and c.server is not None:
        have = existing_mcp.get(c.name)
        return isinstance(have, dict) and all(have.get(k) == v for k, v in c.server.items())
    if c.kind == "hook" and c.hooks:
        return _same_text(c.target, dump_json({"version": "v1", "hooks": c.hooks}, {"indent": 2, "newline": "\n", "final": True}))
    return False


# ------------------------------------------------------------------ changes


def changes_for(cands: list[Candidate], owner_root: Path | None, home: Path, *, overwrite: bool = False
                ) -> tuple[list[Change], list[tuple[str, str]], list[str]]:
    """(changes for the writer, files to copy after it wrote, notes)."""
    changes: list[Change] = []
    copies: list[tuple[str, str]] = []
    notes: list[str] = []
    servers: dict[str, Any] = {}
    planned: set[str] = set()

    def put(path: str, text: str) -> None:
        if path in planned:
            return
        planned.add(path)
        p = Path(path)
        if p.exists():
            old = read_text(p)
            if old == text:
                return
            changes.append(Change(path, text, sha(old), "edit"))
        else:
            changes.append(Change(path, text, None, "create"))

    for c in cands:
        if c.info_only:
            continue
        if c.exists and c.same:
            notes.append(_t("跳过「%s」：和 Kiro 里现有的内容一样") % c.name)
            continue
        if c.exists and not overwrite:
            notes.append(_t("跳过「%s」：Kiro 里已经有同名的（勾选“覆盖同名”可替换）") % c.name)
            continue
        if c.kind in ("steering", "agent") and c.text is not None:
            put(c.target, c.text)
        elif c.kind == "skill":
            for path, text in c.files:
                put(path, text)
            copies += c.copies
        elif c.kind == "mcp" and c.server is not None:
            servers[c.name] = c.server
        elif c.kind == "hook" and c.hooks:
            put(c.target, dump_json({"version": "v1", "hooks": c.hooks}, {"indent": 2, "newline": "\n", "final": True}))
        notes += [_t("%s：%s") % (c.name, n) for n in c.notes]

    if servers:
        if owner_root is None:
            # global: hub-aware (all-mcp.json + regenerated mcp.json in hub mode, mcp.json otherwise)
            mc, mnotes, _label = mcphub.add_changes(home, json.dumps({"mcpServers": servers}, ensure_ascii=False), overwrite)
            changes += mc
            notes += mnotes
        else:
            f = kiro_base(owner_root, home) / "settings" / "mcp.json"
            text = read_text(f) if f.is_file() else ""
            data = load_json(text) if text.strip() else {}
            if not isinstance(data, dict):
                raise CrossMigrateError(_t("%s 不是 JSON 对象") % f)
            data.setdefault("mcpServers", {}).update(servers)
            style = json_style(text) if text else {"indent": 2, "newline": "\n", "final": True}
            changes.append(Change(str(f), dump_json(data, style), sha(text) if f.is_file() else None,
                                  "edit" if f.is_file() else "create"))
    return changes, copies, notes


def copy_files(copies: list[tuple[str, str]]) -> int:
    done = 0
    for src, dst in copies:
        try:
            Path(dst).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            done += 1
        except OSError:
            continue
    return done
