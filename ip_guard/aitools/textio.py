"""Reading the native files: text, JSON (keeping its indent), TOML, Markdown front matter."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

try:  # the gateway's Python has it; the front matter parser below is the fallback
    import yaml as _yaml
except Exception:  # noqa: BLE001
    _yaml = None

try:
    import tomllib as _toml
except Exception:  # noqa: BLE001  (Python < 3.11)
    _toml = None

MAX_BYTES = 2 * 1024 * 1024


class ParseError(Exception):
    """A native file that does not parse: where and why, in words."""


def read_text(path: Path) -> str:
    data = path.read_bytes()[:MAX_BYTES]
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    return data.decode("utf-8", errors="replace")


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def load_json(text: str) -> Any:
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ParseError("JSON 格式错误：第 %d 行第 %d 列，%s" % (exc.lineno, exc.colno, exc.msg)) from None


def json_style(text: str) -> dict[str, Any]:
    """How the file was written, so a rewrite changes only what it must."""
    indent: int | str = 2
    m = re.search(r"\n([ \t]+)\S", text)
    if m:
        ws = m.group(1)
        indent = "\t" if ws.startswith("\t") else len(ws)
    return {"indent": indent, "newline": "\r\n" if "\r\n" in text else "\n", "final": text.endswith(("\n", "\r\n"))}


def dump_json(data: Any, style: dict[str, Any] | None = None) -> str:
    style = style or {"indent": 2, "newline": "\n", "final": True}
    out = json.dumps(data, ensure_ascii=False, indent=style["indent"])
    if style["newline"] != "\n":
        out = out.replace("\n", style["newline"])
    if style["final"]:
        out += style["newline"]
    return out


def load_toml(text: str) -> dict[str, Any]:
    if _toml is None:
        raise ParseError("这个 Python 读不了 TOML（需要 3.11 或更新）")
    try:
        return _toml.loads(text)
    except Exception as exc:  # noqa: BLE001
        raise ParseError("TOML 格式错误：%s" % exc) from None


_FM_RE = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.S)


def front_matter(text: str) -> tuple[dict[str, Any], str, str | None]:
    """(fields, body, problem). problem is None when there is no front matter or it parses."""
    m = _FM_RE.match(text)
    if not m:
        return {}, text, None
    raw, body = m.group(1), text[m.end():]
    if _yaml is not None:
        try:
            data = _yaml.safe_load(raw) or {}
        except Exception as exc:  # noqa: BLE001
            return {}, body, "front matter 不是合法的 YAML：%s" % str(exc).splitlines()[0]
        if not isinstance(data, dict):
            return {}, body, "front matter 不是键值对"
        return data, body, None
    return _simple_yaml(raw), body, None


def _simple_yaml(raw: str) -> dict[str, Any]:
    """key: value lines, lists in [a, b] form, `|` blocks. Enough when PyYAML is missing."""
    out: dict[str, Any] = {}
    key = None
    block: list[str] = []
    for line in raw.splitlines():
        if key and (line.startswith((" ", "\t")) or not line.strip()):
            block.append(line.strip())
            continue
        if key:
            out[key] = "\n".join(block).strip()
            key, block = None, []
        m = re.match(r"^([A-Za-z_][\w-]*)\s*:\s*(.*)$", line)
        if not m:
            continue
        k, v = m.group(1), m.group(2).strip()
        if v in ("|", ">", "|-", ">-"):
            key = k
            continue
        if v.startswith("[") and v.endswith("]"):
            out[k] = [x.strip().strip("'\"") for x in v[1:-1].split(",") if x.strip()]
        elif v.lower() in ("true", "false"):
            out[k] = v.lower() == "true"
        else:
            out[k] = v.strip("'\"")
    if key:
        out[key] = "\n".join(block).strip()
    return out


def first_line(text: str, limit: int = 120) -> str:
    for line in text.splitlines():
        s = line.strip().lstrip("#").strip()
        if s:
            return s[:limit]
    return ""


def norm(path: str | Path) -> str:
    """A path as a key: forward slashes, lower case on Windows drives."""
    s = str(path).replace("\\", "/").rstrip("/")
    if re.match(r"^[A-Za-z]:", s):
        s = s[0].lower() + s[1:]
    return s
