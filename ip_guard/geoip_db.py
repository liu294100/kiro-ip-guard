"""Local MaxMind-format (mmdb) country database with automatic updates.

The default data source is Loyalsoldier/geoip ``Country-without-asn.mmdb``
(GeoLite2-compatible schema, rebuilt every Thursday). Any GeoLite2/GeoIP2
Country compatible mmdb file, such as the ``Country.mmdb`` used by Clash or
mihomo, can be used through a custom path.
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

import maxminddb

LOG = logging.getLogger("kiro_ip_guard")

LOCAL_GEOIP_FILENAME = "Country-without-asn.mmdb"
LOCAL_GEOIP_URLS = (
    "https://raw.githubusercontent.com/Loyalsoldier/geoip/release/Country-without-asn.mmdb",
    "https://cdn.jsdelivr.net/gh/Loyalsoldier/geoip@release/Country-without-asn.mmdb",
)
# Default refresh interval for the managed copy (see GeoUpdateSchedule).
LOCAL_GEOIP_MAX_AGE_SECONDS = 2 * 24 * 3600
# After a failed download, wait before trying again so a 1-second check loop
# does not hammer the mirrors while offline.
LOCAL_GEOIP_RETRY_SECONDS = 3600
LOCAL_GEOIP_DOWNLOAD_TIMEOUT = 120
_VALIDATION_IP = "8.8.8.8"

GEOIP_UPDATE_MODES = ("interval", "weekly", "monthly")
DEFAULT_GEOIP_UPDATE_INTERVAL_HOURS = 48
DEFAULT_GEOIP_UPDATE_TIME = "04:00"
# 1 = Monday ... 7 = Sunday (ISO weekday).
DEFAULT_GEOIP_UPDATE_WEEKDAY = 5
# 1..4 = first..fourth occurrence of the weekday in the month, 5 = last.
DEFAULT_GEOIP_UPDATE_WEEK_OF_MONTH = 1


def parse_update_time(value: str) -> tuple[int, int]:
    text = str(value or "").strip().replace("：", ":")
    hour_text, sep, minute_text = text.partition(":")
    if not sep or not hour_text.strip().isdigit() or not minute_text.strip().isdigit():
        raise ValueError(f"更新时间必须是 HH:MM 格式: {value}")
    hour, minute = int(hour_text), int(minute_text)
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"更新时间必须是 HH:MM 格式: {value}")
    return hour, minute


@dataclass(frozen=True)
class GeoUpdateSchedule:
    """When the managed GeoIP file is refreshed.

    - ``interval``: when the file is older than ``interval_hours``.
    - ``weekly``: every ``weekday`` (1 = Monday ... 7 = Sunday) at ``time``.
    - ``monthly``: the ``week_of_month``-th ``weekday`` of each month at
      ``time`` (``week_of_month`` 5 means the last one).

    Scheduled modes use local time. A refresh is due when the file was written
    before the most recent scheduled moment, so a run missed while the
    computer was off happens on the next check.
    """

    mode: str = "interval"
    interval_hours: int = DEFAULT_GEOIP_UPDATE_INTERVAL_HOURS
    time: str = DEFAULT_GEOIP_UPDATE_TIME
    weekday: int = DEFAULT_GEOIP_UPDATE_WEEKDAY
    week_of_month: int = DEFAULT_GEOIP_UPDATE_WEEK_OF_MONTH
    _clock: tuple[int, int] = field(default=(4, 0), init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        mode = str(self.mode or "interval").strip().lower()
        if mode not in GEOIP_UPDATE_MODES:
            raise ValueError(f"geoip_update_mode 必须是 interval、weekly 或 monthly，当前值: {self.mode}")
        interval = int(self.interval_hours)
        if not 1 <= interval <= 24 * 365:
            raise ValueError("GeoIP 更新间隔必须在 1～8760 小时之间")
        weekday = int(self.weekday)
        if not 1 <= weekday <= 7:
            raise ValueError("GeoIP 更新星期必须在 1（周一）～7（周日）之间")
        week = int(self.week_of_month)
        if not 1 <= week <= 5:
            raise ValueError("GeoIP 更新周次必须在 1～5 之间（5 表示最后一周）")
        hour, minute = parse_update_time(self.time)
        object.__setattr__(self, "mode", mode)
        object.__setattr__(self, "interval_hours", interval)
        object.__setattr__(self, "weekday", weekday)
        object.__setattr__(self, "week_of_month", week)
        object.__setattr__(self, "time", f"{hour:02d}:{minute:02d}")
        object.__setattr__(self, "_clock", (hour, minute))

    def last_due(self, now: datetime) -> datetime | None:
        """Most recent scheduled moment at or before ``now`` (None for interval mode)."""
        if self.mode == "weekly":
            hour, minute = self._clock
            candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            candidate -= timedelta(days=(now.isoweekday() - self.weekday) % 7)
            if candidate > now:
                candidate -= timedelta(days=7)
            return candidate
        if self.mode == "monthly":
            year, month = now.year, now.month
            for _ in range(3):
                candidate = self._monthly_moment(year, month)
                if candidate <= now:
                    return candidate
                year, month = (year - 1, 12) if month == 1 else (year, month - 1)
        return None

    def next_due(self, now: datetime, file_time: datetime | None = None) -> datetime:
        """Next refresh moment after ``now`` (or after ``file_time`` for interval mode)."""
        if self.mode == "interval":
            base = file_time or now
            return base + timedelta(hours=self.interval_hours)
        if self.mode == "weekly":
            return self.last_due(now) + timedelta(days=7)  # type: ignore[operator]
        year, month = now.year, now.month
        for _ in range(3):
            candidate = self._monthly_moment(year, month)
            if candidate > now:
                return candidate
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        return candidate

    def is_due(self, file_mtime: float | None, now_epoch: float | None = None) -> bool:
        if file_mtime is None:
            return True
        now_epoch = time.time() if now_epoch is None else now_epoch
        if self.mode == "interval":
            return now_epoch - file_mtime >= self.interval_hours * 3600
        moment = self.last_due(datetime.fromtimestamp(now_epoch))
        return moment is not None and file_mtime < moment.timestamp()

    def _monthly_moment(self, year: int, month: int) -> datetime:
        hour, minute = self._clock
        first = datetime(year, month, 1, hour, minute)
        offset = (self.weekday - first.isoweekday()) % 7
        day = first + timedelta(days=offset)
        if self.week_of_month < 5:
            return day + timedelta(weeks=self.week_of_month - 1)
        while (day + timedelta(weeks=1)).month == month:
            day += timedelta(weeks=1)
        return day

    def describe(self, language_text: Callable[..., str] | None = None) -> str:
        text = language_text or (lambda message, **params: message.format(**params))
        names = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
        weekday = text(names[self.weekday - 1])
        if self.mode == "weekly":
            return text("每周 {weekday} {time}", weekday=weekday, time=self.time)
        if self.mode == "monthly":
            week = text("最后一个") if self.week_of_month == 5 else text("第 {n} 个", n=self.week_of_month)
            return text("每月 {week} {weekday} {time}", week=week, weekday=weekday, time=self.time)
        if self.interval_hours % 24 == 0:
            return text("每 {days} 天", days=self.interval_hours // 24)
        return text("每 {hours} 小时", hours=self.interval_hours)


DEFAULT_GEO_UPDATE_SCHEDULE = GeoUpdateSchedule()


@dataclass(frozen=True)
class LocalGeoStatus:
    path: Path
    managed: bool
    available: bool
    build_epoch: int = 0
    updating: bool = False
    last_error: str = ""


def _country_from_record(record: object) -> tuple[str, str] | None:
    """Return (ISO code, English name) or None for non-country records."""
    if not isinstance(record, dict):
        return None
    country = record.get("country") or record.get("registered_country")
    code = ""
    name = ""
    if isinstance(country, dict):
        code = str(country.get("iso_code") or "")
        names = country.get("names")
        if isinstance(names, dict):
            name = str(names.get("en") or "")
    elif "country_code" in record:  # ip-location-db style flat records
        code = str(record.get("country_code") or "")
    code = code.strip().upper()
    # Special categories such as PRIVATE are not countries; let the caller
    # fall back to the online providers instead of guessing.
    if len(code) != 2 or not code.isalpha():
        return None
    return code, name


def _open_reader(path: Path) -> maxminddb.Reader:
    # MODE_MEMORY reads the whole file and closes it, so a later atomic
    # replace works on Windows while the old reader is still in use.
    return maxminddb.open_database(str(path), maxminddb.MODE_MEMORY)


def validate_database(path: Path) -> None:
    """Raise if the file is not a readable country-level mmdb."""
    reader = _open_reader(path)
    try:
        database_type = str(reader.metadata().database_type)
        if "country" not in database_type.lower():
            raise ValueError(f"不是国家/地区类型的 mmdb: {database_type}")
        if _country_from_record(reader.get(_VALIDATION_IP)) is None:
            raise ValueError(f"mmdb 无法解析 {_VALIDATION_IP} 的国家/地区")
    finally:
        reader.close()


class LocalGeoDatabase:
    def __init__(
        self,
        data_dir: Path,
        urls: tuple[str, ...] = LOCAL_GEOIP_URLS,
        proxies_provider: Optional[Callable[[], dict[str, str]]] = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.urls = urls
        self.proxies_provider = proxies_provider or (lambda: {})
        self._lock = threading.RLock()
        self._update_lock = threading.Lock()
        self._reader: maxminddb.Reader | None = None
        self._reader_key: tuple[str, int, int] | None = None
        self._failed_key: tuple[str, int, int] | None = None
        self._updating = False
        self._next_attempt = 0.0
        self._last_error = ""

    @property
    def managed_path(self) -> Path:
        return self.data_dir / LOCAL_GEOIP_FILENAME

    def resolve_path(self, custom_path: str = "") -> Path:
        custom = str(custom_path or "").strip()
        return Path(os.path.expandvars(os.path.expanduser(custom))) if custom else self.managed_path

    def lookup(
        self,
        ip: str,
        custom_path: str = "",
        schedule: GeoUpdateSchedule = DEFAULT_GEO_UPDATE_SCHEDULE,
    ) -> tuple[str, str, Path] | None:
        """Look up a country locally. Returns None when no usable record exists."""
        path = self.resolve_path(custom_path)
        managed = not str(custom_path or "").strip()
        if managed:
            self._schedule_update_if_needed(path, schedule)
        reader = self._get_reader(path)
        if reader is None:
            return None
        try:
            with self._lock:
                record = reader.get(ip)
        except (ValueError, maxminddb.InvalidDatabaseError) as exc:
            LOG.warning("本地 GeoIP 查询失败 %s: %s", ip, exc)
            return None
        country = _country_from_record(record)
        if country is None:
            return None
        return country[0], country[1], path

    def status(self, custom_path: str = "") -> LocalGeoStatus:
        path = self.resolve_path(custom_path)
        reader = self._get_reader(path)
        build_epoch = 0
        if reader is not None:
            with self._lock:
                build_epoch = int(reader.metadata().build_epoch)
        return LocalGeoStatus(
            path=path,
            managed=not str(custom_path or "").strip(),
            available=reader is not None,
            build_epoch=build_epoch,
            updating=self._updating,
            last_error=self._last_error,
        )

    def update(self) -> Path:
        """Download, verify, and atomically install the managed database."""
        with self._update_lock:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            destination = self.managed_path
            temporary = destination.with_name(destination.name + ".download")
            errors: list[str] = []
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler(self.proxies_provider())
            )
            for url in self.urls:
                try:
                    self._download(opener, url, temporary)
                    validate_database(temporary)
                    os.replace(temporary, destination)
                    self._last_error = ""
                    LOG.info("本地 GeoIP 数据库已更新: %s (来源 %s)", destination, url)
                    return destination
                except Exception as exc:  # Try the next mirror.
                    errors.append(f"{url}: {exc}")
                    LOG.warning("本地 GeoIP 数据库下载失败 %s: %s", url, exc)
                finally:
                    temporary.unlink(missing_ok=True)
            self._last_error = "; ".join(errors)
            raise RuntimeError("本地 GeoIP 数据库下载失败: " + self._last_error)

    @staticmethod
    def _download(opener: urllib.request.OpenerDirector, url: str, target: Path) -> None:
        headers = {"User-Agent": "KiroIPGuard", "Cache-Control": "no-cache"}
        digest = hashlib.sha256()
        request = urllib.request.Request(url, headers=headers)
        with opener.open(request, timeout=LOCAL_GEOIP_DOWNLOAD_TIMEOUT) as response, target.open("wb") as file:
            while chunk := response.read(256 * 1024):
                digest.update(chunk)
                file.write(chunk)
        expected = ""
        try:
            checksum_request = urllib.request.Request(url + ".sha256sum", headers=headers)
            with opener.open(checksum_request, timeout=30) as response:
                expected = response.read(4096).decode("ascii", errors="replace").split()[0].lower()
        except Exception as exc:
            # The mmdb structure is still validated before installation.
            LOG.warning("无法获取 GeoIP 校验文件 %s.sha256sum: %s", url, exc)
        if expected and expected != digest.hexdigest():
            raise ValueError("SHA-256 校验失败")

    def _schedule_update_if_needed(
        self, path: Path, schedule: GeoUpdateSchedule = DEFAULT_GEO_UPDATE_SCHEDULE
    ) -> None:
        try:
            mtime: float | None = path.stat().st_mtime
        except OSError:
            mtime = None
        if not schedule.is_due(mtime):
            return
        now = time.monotonic()
        with self._lock:
            if self._updating or now < self._next_attempt:
                return
            self._updating = True
            self._next_attempt = now + LOCAL_GEOIP_RETRY_SECONDS

        def worker() -> None:
            try:
                self.update()
            except Exception:
                pass  # Already logged; the caller keeps using the old file or the online API.
            finally:
                self._updating = False

        threading.Thread(target=worker, name="geoip-db-update", daemon=True).start()

    def _get_reader(self, path: Path) -> maxminddb.Reader | None:
        try:
            stat = path.stat()
        except OSError:
            return None
        key = (str(path), stat.st_mtime_ns, stat.st_size)
        with self._lock:
            if self._reader is not None and self._reader_key == key:
                return self._reader
            if self._failed_key == key:
                return None
            try:
                reader = _open_reader(path)
            except (OSError, ValueError, maxminddb.InvalidDatabaseError) as exc:
                # Remember the broken file so the 1-second loop logs it once.
                self._failed_key = key
                LOG.warning("无法打开本地 GeoIP 数据库 %s: %s", path, exc)
                return None
            if self._reader is not None:
                self._reader.close()
            self._reader = reader
            self._reader_key = key
            return reader
