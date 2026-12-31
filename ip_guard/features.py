"""Build switches. Frozen apps use only the file embedded by PyInstaller."""

from __future__ import annotations

from configparser import ConfigParser
from pathlib import Path

from .resources import resource_path


def read_model_trace(path: Path) -> bool:
    config = ConfigParser(interpolation=None)
    with path.open(encoding="utf-8-sig") as stream:
        config.read_file(stream)
    return config.getboolean("features", "model_trace")


MODEL_TRACE = read_model_trace(resource_path("build_feat.cfg"))
