"""The gateway side: one Service per app name, built from the ctx KiroCrew passes in."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .constants import APP_NAME
from .service import Service

_REGISTRY: dict[str, Service] = {}


def get_or_build(ctx: Any) -> Service:
    name = getattr(ctx, "name", APP_NAME) or APP_NAME
    svc = _REGISTRY.get(name)
    if svc is None:
        data_dir = Path(getattr(ctx, "data_dir", None) or Path.home() / ".kiro" / "crew" / "apps" / APP_NAME / "data")
        svc = Service(data_dir)
        _REGISTRY[name] = svc
    return svc


def discard(name: str = APP_NAME) -> Service | None:
    return _REGISTRY.pop(name, None)
