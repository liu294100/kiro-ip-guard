"""Load the bundled bank offline; install only newer, compatible data, never code."""

from __future__ import annotations

import json
import math
import random
import ssl
import tempfile
import time
import urllib.request
from datetime import datetime
from pathlib import Path

import certifi

from . import fingerprint

BANK_URL = "https://xqy2006.github.io/ModelTrace/data/unified_bank.json"
BUNDLED = Path(__file__).with_name("unified_bank.json")
MAX_BYTES = 16 * 1024 * 1024


def _version(bank: dict) -> datetime:
    stamp = datetime.fromisoformat(bank["built_at"].replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("Missing bank time zone")
    return stamp


def _read(path: Path) -> bytes:
    with path.open("rb") as stream:
        return stream.read(MAX_BYTES + 1)


def _parse(data: bytes) -> dict:
    if len(data) > MAX_BYTES:
        raise ValueError("Fingerprint bank too large")
    bank = json.loads(data)
    _version(bank)
    portable = bank["v6_portable"]
    ids = [m["id"] for m in bank["models"]]
    if not (
        bank["schema"] == "absolute-dominance-v6-bank"
        and portable["schema"] == "absolute_dominance_v6.portable.1"
        and 2 <= len(ids) == len(set(ids)) == portable["M"] <= 256
        and sorted(ids) == sorted(portable["present_sources"])
        and all(isinstance(m["display_name"], str) and len(m["counts"]) == 355 for m in bank["models"])
    ):
        raise ValueError("Incompatible ModelTrace bank")
    return bank


def analyze(bank: dict, challenges: list[dict], answers: list[str]) -> dict:
    if len(challenges) != 3 or len(answers) != 3:
        raise ValueError("Expected three responses")
    outputs = []
    for i, (question, text) in enumerate(zip(challenges, answers)):
        expected = question["expected_count"]
        try:
            count = len(fingerprint.parse_numbers(text)) if len(text) <= 32_768 else 0
        except ValueError:
            count = 0
        if not max(80, math.ceil(expected * 0.55)) <= count <= 1024:
            raise InvalidAnswer(i)
        outputs.append({"text": text, "expected_count": expected})
    result = fingerprint.analyze_global_outputs(outputs, bank)
    probabilities = [entry["probability"] for entry in result["results"]] + [result["unknown_probability"]]
    if not all(0 <= p <= 1 for p in probabilities) or not math.isclose(sum(probabilities), 1):
        raise ValueError("Invalid ModelTrace probabilities")
    return result


class InvalidAnswer(ValueError):
    """Zero-based tab index; the text itself is never logged or sent."""


def _check_inference(bank: dict) -> None:
    # Decoding alone does not catch incompatible tensor shapes. Exercise the same
    # three-response path as the GUI before replacing a working bank.
    rng = random.Random(66)
    sample = [" ".join(str(rng.randint(1, 355)) for _ in range(320)) for _ in range(3)]
    analyze(bank, [{"expected_count": 320}] * 3, sample)


def load(directory: Path) -> dict:
    bundled = _parse(_read(BUNDLED))
    try:
        cached = _parse(_read(directory / BUNDLED.name))
        if _version(cached) > _version(bundled):
            _check_inference(cached)
            return cached
    except Exception:  # Missing, truncated or incompatible after an application upgrade.
        pass
    return bundled


def update_due(directory: Path) -> bool:
    try:
        age = time.time() - (directory / "last-check").stat().st_mtime
        return not 0 <= age < 86_400
    except OSError:
        return True


def update(directory: Path, current: dict) -> dict:
    request = urllib.request.Request(BANK_URL, headers={"Cache-Control": "no-cache"})
    with urllib.request.urlopen(request, timeout=12, context=ssl.create_default_context(cafile=certifi.where())) as response:
        if response.geturl() != BANK_URL:
            raise ValueError("Unexpected fingerprint bank redirect")
        data = response.read(MAX_BYTES + 1)
    candidate = _parse(data)
    directory.mkdir(parents=True, exist_ok=True)
    if _version(candidate) > _version(current):
        _check_inference(candidate)
        with tempfile.TemporaryDirectory(dir=directory) as work:
            temp = Path(work) / BUNDLED.name
            temp.write_bytes(data)
            temp.replace(directory / BUNDLED.name)
        current = candidate
    (directory / "last-check").touch()
    return current
