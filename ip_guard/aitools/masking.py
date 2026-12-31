"""Telling a secret from a setting, and hiding it everywhere the page shows text."""

from __future__ import annotations

import re
from typing import Any

SECRET_KEY_RE = re.compile(
    r"(?i)(token|secret|passw(or)?d|passwd|pwd|api[_-]?key|apikey|access[_-]?key|private[_-]?key|credential|auth|cookie|session[_-]?key"
    r"|(^|[_.-])pass$)"  # MYSQL_PASS, db.pass
)
# well-known token shapes, whatever the key is called
TOKEN_RE = re.compile(
    r"(glpat-[\w-]{10,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[\w]{20,}|sk-[A-Za-z0-9_-]{16,}|xox[abpr]-[\w-]{10,}"
    r"|AKIA[0-9A-Z]{16}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{6,})"
)
# a value that points at the environment instead of holding the secret
INDIRECT_RE = re.compile(r"^\s*(\$\{[^}]+\}|\$[A-Za-z_]\w*|\{env:[^}]+\}|%[A-Za-z_]\w*%|<[^>]+>|\*+|x{4,}|your[-_ ].*|changeme)\s*$", re.I)

MASK = "●●●●"


def is_indirect(value: str) -> bool:
    return bool(INDIRECT_RE.match(value)) or value.strip() == ""


def looks_secret(key: str, value: Any) -> bool:
    """A literal value stored under a secret-sounding key, or one that has a known token's shape."""
    if not isinstance(value, str):
        return False
    if is_indirect(value):
        return False
    if TOKEN_RE.search(value):
        return True
    return bool(SECRET_KEY_RE.search(key or "")) and len(value) >= 6


def mask_value(value: str) -> str:
    if not isinstance(value, str) or is_indirect(value):
        return value
    return MASK + (value[-4:] if len(value) >= 16 else "")


def mask_obj(obj: Any, key: str = "") -> Any:
    """A copy of a JSON value with every secret replaced by its mask."""
    if isinstance(obj, dict):
        return {k: mask_obj(v, str(k)) for k, v in obj.items()}
    if isinstance(obj, list):
        out = []
        prev = ""
        for v in obj:  # ["--token", "abc"]: the value after a secret-sounding flag
            if isinstance(v, str) and prev and SECRET_KEY_RE.search(prev) and prev.startswith("-"):
                out.append(mask_value(v))
            else:
                out.append(mask_obj(v, key))
            prev = v if isinstance(v, str) else ""
        return out
    if isinstance(obj, str):
        if looks_secret(key, obj):
            return mask_value(obj)
        return mask_text(obj)
    return obj


def find_secrets(obj: Any, key: str = "", where: str = "") -> list[str]:
    """Where in a JSON value a literal secret sits (`env.GITLAB_TOKEN`)."""
    found: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            found += find_secrets(v, str(k), "%s.%s" % (where, k) if where else str(k))
    elif isinstance(obj, list):
        prev = ""
        for i, v in enumerate(obj):
            w = "%s[%d]" % (where, i)
            if isinstance(v, str) and prev.startswith("-") and SECRET_KEY_RE.search(prev) and not is_indirect(v):
                found.append(w)
            else:
                found += find_secrets(v, key, w)
            prev = v if isinstance(v, str) else ""
    elif isinstance(obj, str):
        if looks_secret(key, obj) or (TOKEN_RE.search(obj) and not is_indirect(obj)):
            found.append(where or key)
    return found


# a quoted value is hidden up to its closing quote (a password may hold , } ] or spaces); a bare one up to , } ] or space
_KV_RE = re.compile(
    r"""(?P<k>["']?[\w.-]*(?:token|secret|passw(?:or)?d|passwd|pwd|api[_-]?key|apikey|access[_-]?key|private[_-]?key|credential|auth|cookie|[_.-]pass(?![a-z]))[\w.-]*["']?\s*[:=]\s*["']?)"""
    r"""(?P<v>(?<=")[^"\r\n]{6,}(?=")|(?<=')[^'\r\n]{6,}(?=')|[^"'\s,}\]]{6,})""",
    re.I,
)
_URL_Q_RE = re.compile(r"(?i)([?&](?:token|key|secret|password|access_token)=)([^&\s\"']+)")
_BEARER_RE = re.compile(r"(?i)((?:bearer|basic)\s+)([A-Za-z0-9._~+/=-]{8,})")
_FLAG_RE = re.compile(
    r"(?i)(--?[\w-]*(?:token|secret|passw(?:or)?d|passwd|pwd|api[_-]?key|apikey|access[_-]?key|credential)[\w-]*(?:\s+|=))(?P<v>[^\s\"']{4,})"
)


def mask_text(text: str) -> str:
    """Hide secrets inside free text: a diff, a raw file, a command line."""
    if not text:
        return text

    def kv(m: re.Match[str]) -> str:
        v = m.group("v")
        if is_indirect(v) or MASK in v or v.lower() in ("bearer", "basic"):
            return m.group(0)
        return m.group("k") + mask_value(v)

    text = _BEARER_RE.sub(lambda m: m.group(1) + MASK, text)
    text = _FLAG_RE.sub(lambda m: m.group(1) + (m.group("v") if is_indirect(m.group("v")) else MASK), text)
    text = _KV_RE.sub(kv, text)
    text = _URL_Q_RE.sub(lambda m: m.group(1) + MASK, text)
    text = TOKEN_RE.sub(lambda m: mask_value(m.group(0)), text)
    return text


def has_secret_text(text: str) -> bool:
    return mask_text(text) != text
