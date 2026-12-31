from __future__ import annotations

import ipaddress
import json
import logging
import os
import platform
import socket
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Callable, Iterable, Optional
from urllib.parse import urlparse

import psutil

from .geoip_db import (
    DEFAULT_GEOIP_UPDATE_INTERVAL_HOURS,
    DEFAULT_GEOIP_UPDATE_TIME,
    DEFAULT_GEOIP_UPDATE_WEEK_OF_MONTH,
    DEFAULT_GEOIP_UPDATE_WEEKDAY,
    GEOIP_UPDATE_MODES,  # noqa: F401  re-exported for the settings window
    GeoUpdateSchedule,
    LocalGeoDatabase,
)
from .i18n import SUPPORTED_LANGUAGES, effective_language, translate
from .stun import (
    format_host_port,
    normalize_stun_server,
    parse_socks_proxy,
    parse_stun_server,
    probe_socks5_udp,
    stun_binding,
)

LOG = logging.getLogger("kiro_ip_guard")

DEFAULT_PROVIDERS = (
    # Cloudflare trace by domain name, not the 1.1.1.1 literal: 1.1.1.1 is blocked or taken over by
    # local devices on many networks, and proxy rules match domains, as for the Claude route checks.
    # The JSON APIs after it add a second opinion on the region.
    "https://www.cloudflare.com/cdn-cgi/trace",
    "https://cloudflare.com/cdn-cgi/trace",
    "https://ipinfo.io/json",
    "https://ip.api.skk.moe/v1/ipinfo-simple",
    "https://ipwho.is/",
    "https://ipapi.co/json/",
)
# Defaults of v1.8.x and earlier: a config that still has exactly this list gets the new defaults.
LEGACY_DEFAULT_PROVIDERS = (
    "https://ip.api.skk.moe/v1/ipinfo-simple",
    "https://ipwho.is/",
    "https://ipapi.co/json/",
)

CLAUDE_ROUTE_PROVIDERS = (
    "https://claude.ai/cdn-cgi/trace",
    "https://api.anthropic.com/cdn-cgi/trace",
)

DEFAULT_GEO_PROVIDERS = (
    "https://ip.net.coffee/api/geoip/{ip}",
)

DEFAULT_STUN_SERVERS = ("stun.cloudflare.com:3478",)
# How STUN takes part in the policy decision:
#   off       queried only on the Results page, for diagnosis
#   fallback  default: when every HTTPS provider fails, the STUN egress + GeoIP decides instead of "unknown"
#   always    queried on every check; a non-compliant STUN egress also terminates Kiro
STUN_MODES = ("off", "fallback", "always")

CONFIG_VERSION = 3
# Process names guarded before config_version 3. A saved list that still equals
# this default is upgraded to DEFAULT_PROCESS_NAMES on load.
LEGACY_DEFAULT_PROCESS_NAMES = ("kiro", "kiro.exe", "kiro-cli", "kiro-cli.exe")
# Matching rules (case-insensitive):
# - plain entry: exact process name or executable file name;
# - entry containing "/", "*" or "?": glob on the full executable path with
#   "/" separators, so bundled helpers (Electron "... Helper" processes, the
#   KiroCrew backend's python.exe, Claude Code's versioned binaries) are
#   matched without touching unrelated programs of the same name;
# - "cmdline:<glob>": glob on the command line of node / bun processes only,
#   for npm installs of Claude Code that run as node.exe.
DEFAULT_PROCESS_NAMES = (
    # Kiro IDE (Windows Kiro.exe; macOS Kiro.app incl. "Kiro Helper ...")
    "kiro",
    "kiro.exe",
    "*/kiro.app/contents/*",
    # Kiro CLI (Windows %LOCALAPPDATA%\Kiro-Cli: kiro-cli.exe, chat-cli-*.exe,
    # bundled node/bun/sandbox; macOS ~/.local/bin kiro-cli, kiro-cli-chat,
    # kiro-cli-term, or Kiro CLI.app)
    "kiro-cli",
    "kiro-cli.exe",
    "kiro-cli-chat",
    "kiro-cli-chat.exe",
    "kiro-cli-term",
    "kiro-cli-term.exe",
    "*/appdata/local/kiro-cli/*",
    "*/kiro cli.app/contents/*",
    "*/.local/share/kiro-cli/*",
    # KiroCrew desktop app and its bundled backend services
    # (Windows C:\Program Files\KiroCrew; macOS KiroCrew.app)
    "kirocrew",
    "kirocrew.exe",
    "kirocrew-backend",
    "kirocrew-backend.exe",
    "*/program files/kirocrew/*",
    "*/appdata/local/programs/kirocrew/*",
    "*/kirocrew.app/contents/*",
    # Claude Code CLI: native installer (~/.local/bin/claude[.exe] with the
    # real binaries in ~/.local/share/claude/versions/), older ~/.claude/local
    # and ~/.claude/bin installs, the copy bundled by Claude Desktop, and npm
    # installs running under node.
    "claude",
    "claude.exe",
    "claude-code",
    "claude-code.exe",
    "*/.local/bin/claude",
    "*/.local/bin/claude.exe",
    "*/.local/share/claude/*",
    "*/.claude/bin/*",
    "*/.claude/local/*",
    "*/application support/claude/claude-code/*",
    "*/appdata/roaming/claude/claude-code/*",
    "cmdline:*@anthropic-ai/claude-code*",
    # Claude Desktop (Windows Squirrel %LOCALAPPDATA%\AnthropicClaude or MSIX
    # WindowsApps\Claude_*; macOS Claude.app incl. "Claude Helper ...")
    "*/appdata/local/anthropicclaude/*",
    "*/windowsapps/claude_*/*",
    "*/claude.app/contents/*",
)
CMDLINE_PREFIX = "cmdline:"
_CMDLINE_HOSTS = {"node", "node.exe", "bun", "bun.exe"}

_REPEAT_LOG_SECONDS = 10 * 60

POLICY_MODES = {"allowlist", "blocklist", "combined"}
NETWORK_MODES = {"auto", "direct", "system_proxy"}
# local: look up the region in a local mmdb first and call the online GeoIP
# providers only when the file is missing or has no country record.
# api: online GeoIP providers only (previous behavior).
GEO_LOOKUP_MODES = {"local", "api"}
DEFAULT_CLASH_PROCESS_NAMES = (
    "clash",
    "clash.exe",
    "clash-win64.exe",
    "clash-meta.exe",
    "clash-verge.exe",
    "clash-verge-rev.exe",
    "clash-verge-service.exe",
    "clash-nyanpasu.exe",
    "mihomo",
    "mihomo.exe",
    "mihomo-party.exe",
    "v2ray.exe",
    "v2rayn.exe",
    "xray.exe",
    "sing-box.exe",
    "shadowsocks.exe",
    "shadowsocks-win.exe",
    "shadowsocksr.exe",
    "hiddify.exe",
    "hiddify-next.exe",
    "nekoray.exe",
    "nekobox.exe",
    "qv2ray.exe",
    "trojan.exe",
    "trojan-go.exe",
    "wireguard.exe",
    "warp-svc.exe",
    "cloudflare warp.exe",
    "tailscale.exe",
    "tailscaled.exe",
)
DEFAULT_CLASH_PROXY_PORTS = (
    1080,
    2080,
    7890,
    7891,
    7892,
    7893,
    7897,
    8080,
    10808,
    10809,
    20170,
)
CLASH_TUN_KEYWORDS = (
    "clash",
    "mihomo",
    "wintun",
    "utun",
    "meta",
    "sing-box",
    "hiddify",
    "nekoray",
    "nekobox",
    "v2ray",
    "xray",
    "wireguard",
    "tailscale",
    "cloudflare warp",
)


@dataclass
class GuardConfig:
    config_version: int = CONFIG_VERSION
    enabled: bool = True
    policy_mode: str = "combined"
    ip_query_network_mode: str = "auto"
    geo_lookup_mode: str = "local"
    geoip_db_path: str = ""
    # Refresh of the managed GeoIP file: "interval" (every N hours, default 48),
    # "weekly" (weekday 1-7 at HH:MM) or "monthly" (Nth weekday at HH:MM,
    # week_of_month 5 = last). Ignored for a custom geoip_db_path.
    geoip_update_mode: str = "interval"
    geoip_update_interval_hours: int = DEFAULT_GEOIP_UPDATE_INTERVAL_HOURS
    geoip_update_time: str = DEFAULT_GEOIP_UPDATE_TIME
    geoip_update_weekday: int = DEFAULT_GEOIP_UPDATE_WEEKDAY
    geoip_update_week_of_month: int = DEFAULT_GEOIP_UPDATE_WEEK_OF_MONTH
    language: str = "auto"
    check_updates: bool = True
    auto_install_updates: bool = True
    check_interval_seconds: int = 1
    cache_ttl_seconds: int = 600
    request_timeout_seconds: int = 8
    allowed_country_codes: list[str] = field(default_factory=lambda: ["US"])
    blocked_country_codes: list[str] = field(
        default_factory=lambda: ["CN", "CU", "HK", "IR", "KP", "MO", "RU", "SY"]
    )
    blocked_ip_networks: list[str] = field(default_factory=list)
    process_names: list[str] = field(
        default_factory=lambda: list(DEFAULT_PROCESS_NAMES)
    )
    fail_closed: bool = False
    clash_required: bool = True
    clash_process_names: list[str] = field(
        default_factory=lambda: list(DEFAULT_CLASH_PROCESS_NAMES)
    )
    clash_proxy_ports: list[int] = field(default_factory=lambda: list(DEFAULT_CLASH_PROXY_PORTS))
    claude_route_checks_enabled: bool = True
    providers: list[str] = field(default_factory=lambda: list(DEFAULT_PROVIDERS))
    geo_providers: list[str] = field(default_factory=lambda: list(DEFAULT_GEO_PROVIDERS))
    # stun_enabled is the v1.8 switch, kept for old config files: it means stun_mode "always".
    stun_enabled: bool = False
    # "" = derive from stun_enabled (always / fallback); see STUN_MODES.
    stun_mode: str = ""
    stun_servers: list[str] = field(default_factory=lambda: list(DEFAULT_STUN_SERVERS))
    stun_active_servers: list[str] = field(default_factory=lambda: list(DEFAULT_STUN_SERVERS))
    # Optional SOCKS5 endpoint for STUN in proxy mode; blank uses the system proxy port.
    stun_socks_proxy: str = ""

    def geoip_update_schedule(self) -> GeoUpdateSchedule:
        try:
            return GeoUpdateSchedule(
                mode=str(self.geoip_update_mode or "interval"),
                interval_hours=int(self.geoip_update_interval_hours),
                time=str(self.geoip_update_time or DEFAULT_GEOIP_UPDATE_TIME),
                weekday=int(self.geoip_update_weekday),
                week_of_month=int(self.geoip_update_week_of_month),
            )
        except (TypeError, ValueError) as exc:
            raise ValueError(
                translate(self.language, "GeoIP 更新计划无效: {error}", error=exc)
            ) from exc

    def normalized(self) -> "GuardConfig":
        self.config_version = max(CONFIG_VERSION, int(self.config_version))
        self.policy_mode = str(self.policy_mode).strip().lower()
        if self.policy_mode not in POLICY_MODES:
            raise ValueError(
                translate(
                    self.language,
                    "policy_mode 必须是 allowlist、blocklist 或 combined，当前值: {value}",
                    value=self.policy_mode,
                )
            )
        self.ip_query_network_mode = str(self.ip_query_network_mode).strip().lower()
        if self.ip_query_network_mode not in NETWORK_MODES:
            raise ValueError(
                translate(
                    self.language,
                    "ip_query_network_mode 必须是 auto、direct 或 system_proxy，当前值: {value}",
                    value=self.ip_query_network_mode,
                )
            )
        self.language = str(self.language or "auto").strip()
        if self.language == "zh_CN":
            self.language = "zh-CN"
        if self.language not in SUPPORTED_LANGUAGES:
            raise ValueError("language must be auto, zh-CN, or en")
        self.geo_lookup_mode = str(self.geo_lookup_mode or "local").strip().lower()
        if self.geo_lookup_mode not in GEO_LOOKUP_MODES:
            raise ValueError(
                translate(
                    self.language,
                    "geo_lookup_mode 必须是 local 或 api，当前值: {value}",
                    value=self.geo_lookup_mode,
                )
            )
        self.geoip_db_path = str(self.geoip_db_path or "").strip()
        schedule = self.geoip_update_schedule()
        self.geoip_update_mode = schedule.mode
        self.geoip_update_interval_hours = schedule.interval_hours
        self.geoip_update_time = schedule.time
        self.geoip_update_weekday = schedule.weekday
        self.geoip_update_week_of_month = schedule.week_of_month
        self.check_updates = bool(self.check_updates)
        self.auto_install_updates = bool(self.auto_install_updates)
        self.check_interval_seconds = max(1, int(self.check_interval_seconds))
        self.cache_ttl_seconds = max(0, int(self.cache_ttl_seconds))
        self.request_timeout_seconds = max(1, int(self.request_timeout_seconds))
        self.allowed_country_codes = _normalize_codes(self.allowed_country_codes)
        self.blocked_country_codes = _normalize_codes(self.blocked_country_codes)
        self.blocked_ip_networks = [str(value).strip() for value in self.blocked_ip_networks if str(value).strip()]
        self.process_names = [str(value).strip().lower() for value in self.process_names if str(value).strip()]
        self.clash_process_names = sorted(
            {str(value).strip().lower() for value in self.clash_process_names if str(value).strip()}
        )
        if not self.clash_process_names:
            self.clash_process_names = list(DEFAULT_CLASH_PROCESS_NAMES)
        try:
            self.clash_proxy_ports = sorted({int(value) for value in self.clash_proxy_ports})
        except (TypeError, ValueError) as exc:
            raise ValueError(
                translate(self.language, "clash_proxy_ports 必须全部是整数端口")
            ) from exc
        if any(port < 1 or port > 65535 for port in self.clash_proxy_ports):
            raise ValueError(translate(self.language, "clash_proxy_ports 必须位于 1～65535"))
        if not self.clash_proxy_ports:
            self.clash_proxy_ports = list(DEFAULT_CLASH_PROXY_PORTS)
        self.providers = [str(value).strip() for value in self.providers if str(value).strip()]
        self.geo_providers = [str(value).strip() for value in self.geo_providers if str(value).strip()]
        if not self.providers:
            self.providers = list(DEFAULT_PROVIDERS)
        if [p for p in self.providers if p not in CLAUDE_ROUTE_PROVIDERS] == list(LEGACY_DEFAULT_PROVIDERS):
            self.providers = list(DEFAULT_PROVIDERS) + [p for p in self.providers if p in CLAUDE_ROUTE_PROVIDERS]
        if self.claude_route_checks_enabled:
            for provider in CLAUDE_ROUTE_PROVIDERS:
                if provider not in self.providers:
                    self.providers.append(provider)
        else:
            self.providers = [
                provider for provider in self.providers if provider not in CLAUDE_ROUTE_PROVIDERS
            ]
        if not self.providers:
            self.providers = list(DEFAULT_PROVIDERS)
        mode = str(self.stun_mode or "").strip().lower()
        if mode not in STUN_MODES:
            mode = "always" if bool(self.stun_enabled) else "fallback"
        self.stun_mode = mode
        self.stun_enabled = mode == "always"
        try:
            servers = [normalize_stun_server(v) for v in self.stun_servers if str(v).strip()]
            active = [normalize_stun_server(v) for v in self.stun_active_servers if str(v).strip()]
        except ValueError as exc:
            raise ValueError(
                translate(self.language, "STUN 服务器地址无效: {error}", error=exc)
            ) from exc
        self.stun_servers = list(dict.fromkeys(servers)) or list(DEFAULT_STUN_SERVERS)
        self.stun_active_servers = [
            server for server in dict.fromkeys(active) if server in self.stun_servers
        ] or [self.stun_servers[0]]
        self.stun_socks_proxy = str(self.stun_socks_proxy or "").strip()
        if self.stun_socks_proxy:
            try:
                parse_socks_proxy(self.stun_socks_proxy)
            except ValueError as exc:
                raise ValueError(
                    translate(self.language, "SOCKS5 代理地址无效: {error}", error=exc)
                ) from exc
        return self


@dataclass(frozen=True)
class IpInfo:
    ip: str
    country_code: str
    country_name: str = ""
    provider: str = ""
    # Filled when a GeoIP source overrides the region reported by the IP
    # provider, so the results view can show both values side by side.
    source_provider: str = ""
    source_country_code: str = ""
    geo_provider: str = ""


@dataclass(frozen=True)
class PolicyResult:
    compliant: bool
    reason: str


@dataclass(frozen=True)
class ClashStatus:
    active: Optional[bool]
    running_processes: tuple[str, ...] = ()
    proxy_endpoints: tuple[str, ...] = ()
    tun_interfaces: tuple[str, ...] = ()
    reason: str = ""
    listening_endpoints: tuple[str, ...] = ()


@dataclass(frozen=True)
class StunObservation:
    server: str
    # SOCKS5 endpoint the request went through; empty for direct UDP.
    via: str = ""
    info: Optional[IpInfo] = None
    error: str = ""
    # Where the SOCKS5 endpoint came from (manual, system proxy, tool port).
    via_source: str = ""

    @property
    def ok(self) -> bool:
        return self.info is not None and bool(self.info.country_code) and not self.error


@dataclass(frozen=True)
class CheckResult:
    compliant: Optional[bool]
    message: str
    ip_info: Optional[IpInfo] = None
    terminated_pids: tuple[int, ...] = ()
    clash_status: Optional[ClashStatus] = None
    stun_observations: tuple[StunObservation, ...] = ()


def get_system_proxies() -> dict[str, str]:
    """Read OS proxy settings without treating environment variables as enabled on Windows."""
    if platform.system() == "Windows":
        registry_reader = getattr(urllib.request, "getproxies_registry", None)
        if registry_reader is not None:
            return dict(registry_reader())
    return dict(urllib.request.getproxies())


def resolve_ip_query_network_mode(config: GuardConfig, clash_status: ClashStatus) -> str:
    """Resolve auto mode without changing either manual compatibility mode."""
    if config.ip_query_network_mode != "auto":
        return config.ip_query_network_mode
    # A system proxy must use ProxyHandler. TUN/VPN routing is below HTTP and
    # still applies while direct mode explicitly ignores stale HTTP proxy data.
    return "system_proxy" if clash_status.proxy_endpoints else "direct"


def stun_socks_candidates(
    config: GuardConfig,
    clash_status: Optional[ClashStatus] = None,
) -> list[tuple[tuple[str, int], str]]:
    """Candidate SOCKS5 endpoints for STUN, in priority order, with their origin.

    Order: manual value; system proxy (SOCKS entry first, then HTTP, because
    Clash/mihomo mixed ports accept SOCKS5 too); then ports on the configured
    common-port list that detected proxy tools are listening on (for example
    v2rayN 10808 when the system proxy points at its HTTP port 10809).
    """
    language = config.language
    if config.stun_socks_proxy:
        return [(parse_socks_proxy(config.stun_socks_proxy), translate(language, "手动指定"))]
    candidates: list[tuple[tuple[str, int], str]] = []

    def add(host: str, port: int, origin: str) -> None:
        endpoint = (host, port)
        if all(existing != endpoint for existing, _ in candidates):
            candidates.append((endpoint, origin))

    proxies = {key.lower(): value for key, value in get_system_proxies().items()}
    for scheme in ("socks5", "socks", "https", "http", "all"):
        value = str(proxies.get(scheme) or "").strip()
        if not value:
            continue
        parsed = urlparse(value if "://" in value else f"http://{value}")
        try:
            if parsed.hostname and parsed.port:
                add(parsed.hostname, parsed.port, translate(language, "系统代理"))
        except ValueError:
            continue
    if clash_status is not None:
        for endpoint in clash_status.listening_endpoints:
            host, _, port_text = endpoint.rpartition(":")
            if host and port_text.isdigit():
                add(host, int(port_text), translate(language, "代理工具监听端口"))
    return candidates


def _normalize_codes(values: Iterable[str]) -> list[str]:
    return sorted({str(value).strip().upper() for value in values if str(value).strip()})


def default_config_dir() -> Path:
    system = platform.system()
    if system == "Windows":
        root = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        return root / "KiroIPGuard"
    if system == "Darwin":
        return Path.home() / "Library" / "Application Support" / "KiroIPGuard"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "kiro-ip-guard"


def load_config(path: Path) -> GuardConfig:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        config = GuardConfig().normalized()
        save_config(path, config)
        return config
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("配置根节点必须是 JSON 对象")
        # v1.3 and earlier wrote "direct" as the default. Migrate that legacy
        # default once so upgrades immediately gain automatic Clash routing.
        # Files saved by this version carry config_version=2, preserving an
        # explicit manual "direct" choice on subsequent loads.
        legacy_direct = (
            "config_version" not in data
            and data.get("ip_query_network_mode", "direct") == "direct"
        )
        if legacy_direct:
            data["ip_query_network_mode"] = "auto"
        # v1.7 and earlier guarded only Kiro / Kiro CLI. Upgrade a list that is
        # still the old default so KiroCrew and Claude Code are guarded too;
        # a list the user customized is kept as is.
        legacy_processes = False
        try:
            saved_version = int(data.get("config_version", 0))
        except (TypeError, ValueError):
            saved_version = 0
        if saved_version < CONFIG_VERSION:
            saved_names = {str(value).strip().lower() for value in data.get("process_names") or []}
            if not saved_names or saved_names == set(LEGACY_DEFAULT_PROCESS_NAMES):
                data["process_names"] = list(DEFAULT_PROCESS_NAMES)
                legacy_processes = True
        known = GuardConfig.__dataclass_fields__.keys()
        config = GuardConfig(**{key: value for key, value in data.items() if key in known})
        config.normalized()
        if legacy_direct or legacy_processes:
            save_config(path, config)
        return config
    except (OSError, ValueError, TypeError) as exc:
        raise ValueError(f"配置文件无效: {path}: {exc}") from exc


def save_config(path: Path, config: GuardConfig) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(asdict(config.normalized()), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def evaluate_policy(info: IpInfo, config: GuardConfig) -> PolicyResult:
    language = config.language
    try:
        address = ipaddress.ip_address(info.ip)
    except ValueError:
        return PolicyResult(False, translate(language, "IP 地址格式无效: {ip}", ip=info.ip))

    if config.policy_mode in {"blocklist", "combined"}:
        for network_text in config.blocked_ip_networks:
            try:
                network = ipaddress.ip_network(network_text, strict=False)
            except ValueError:
                LOG.warning("忽略无效黑名单网段: %s", network_text)
                continue
            if address in network:
                return PolicyResult(
                    False,
                    translate(language, "IP {ip} 命中黑名单网段 {network}", ip=info.ip, network=network),
                )

    country_code = info.country_code.strip().upper()
    if not country_code:
        return PolicyResult(False, translate(language, "查询结果缺少国家/地区代码"))
    if config.policy_mode in {"blocklist", "combined"} and country_code in config.blocked_country_codes:
        return PolicyResult(
            False,
            translate(language, "国家/地区 {code} 位于黑名单", code=country_code),
        )
    if (
        config.policy_mode in {"allowlist", "combined"}
        and config.allowed_country_codes
        and country_code not in config.allowed_country_codes
    ):
        return PolicyResult(
            False,
            translate(
                language,
                "国家/地区 {code} 不在白名单 {allowed}",
                code=country_code,
                allowed=", ".join(config.allowed_country_codes),
            ),
        )
    return PolicyResult(True, translate(language, "国家/地区 {code} 符合策略", code=country_code))


class GeoLookup:
    def __init__(self, data_dir: Optional[Path] = None) -> None:
        self._cache_lock = threading.RLock()
        self._geo_refresh_lock = threading.Lock()
        self._geo_cache: dict[tuple[object, ...], tuple[float, IpInfo]] = {}
        self._stun_socks_endpoint: Optional[tuple[str, int]] = None
        self.last_failed_providers: list[str] = []
        # Downloads follow the OS proxy when one is set; TUN routes apply either way.
        self.local_db = LocalGeoDatabase(
            data_dir or default_config_dir(),
            proxies_provider=get_system_proxies,
        )

    def clear_cache(self) -> None:
        with self._cache_lock:
            self._geo_cache.clear()

    def lookup(self, config: GuardConfig, force_refresh: bool = False) -> IpInfo:
        return self.lookup_all(config, force_refresh=force_refresh)[0]

    def lookup_all(self, config: GuardConfig, force_refresh: bool = False) -> tuple[IpInfo, ...]:
        # The current public IP is intentionally never cached. Every policy check
        # asks every configured IP provider again so an egress change is detected.
        raw_results = self._query_current_ips(config)
        geo_by_ip = self._geolocate([info.ip for info in raw_results], config, force_refresh)
        return tuple(self._merge_geo(info, geo_by_ip.get(info.ip)) for info in raw_results)

    def lookup_stun(
        self,
        config: GuardConfig,
        force_refresh: bool = False,
        clash_status: Optional[ClashStatus] = None,
    ) -> tuple[StunObservation, ...]:
        """Query every active STUN server and geolocate the mapped addresses.

        The route follows the effective network mode, exactly like the HTTPS
        checks: proxy mode uses a SOCKS5 UDP relay chosen from the system proxy
        and the detected proxy tools' listening ports; direct mode sends plain
        UDP (TUN rules still apply). Mapped addresses are never cached.
        """
        servers = list(config.stun_active_servers)
        via: Optional[tuple[str, int]] = None
        via_source = ""
        if config.ip_query_network_mode == "system_proxy":
            try:
                via, via_source = self._select_stun_socks(config, clash_status)
            except ValueError as exc:
                return tuple(StunObservation(server, error=str(exc)) for server in servers)
        via_text = format_host_port(*via) if via else ""

        def query(server: str) -> StunObservation:
            try:
                host, port = parse_stun_server(server)
                ip = stun_binding(host, port, config.request_timeout_seconds, via)
                if not ipaddress.ip_address(ip).is_global:
                    raise ValueError(translate(config.language, "STUN 返回非公网 IP: {ip}", ip=ip))
            except Exception as exc:
                LOG.debug("STUN 查询失败 %s: %s", server, exc)
                return StunObservation(
                    server, via_text, error=str(exc) or type(exc).__name__, via_source=via_source
                )
            return StunObservation(
                server, via_text, IpInfo(ip, "", provider=f"stun://{server}"), via_source=via_source
            )

        if not servers:
            return ()
        with ThreadPoolExecutor(max_workers=min(len(servers), 8), thread_name_prefix="stun") as executor:
            raw = list(executor.map(query, servers))

        found = [item.info.ip for item in raw if item.info is not None]
        geo_by_ip = self._geolocate(found, config, force_refresh) if found else {}
        observations: list[StunObservation] = []
        for item in raw:
            if item.info is None:
                observations.append(item)
                continue
            geo = geo_by_ip.get(item.info.ip)
            if geo is None:
                observations.append(
                    StunObservation(
                        item.server,
                        item.via,
                        item.info,
                        translate(config.language, "无法确定 IP {ip} 的国家/地区", ip=item.info.ip),
                        via_source=item.via_source,
                    )
                )
                continue
            observations.append(
                StunObservation(
                    item.server,
                    item.via,
                    IpInfo(
                        ip=item.info.ip,
                        country_code=geo.country_code,
                        country_name=geo.country_name,
                        provider=f"{item.info.provider} + {geo.provider}",
                        source_provider=item.info.provider,
                        geo_provider=geo.provider,
                    ),
                    via_source=item.via_source,
                )
            )
        return tuple(observations)

    def _select_stun_socks(
        self,
        config: GuardConfig,
        clash_status: Optional[ClashStatus],
    ) -> tuple[tuple[str, int], str]:
        candidates = stun_socks_candidates(config, clash_status)
        if not candidates:
            raise ValueError(translate(config.language, "未找到可用于 STUN 的代理端点"))
        if config.stun_socks_proxy:
            return candidates[0]  # A manual endpoint is used as-is; errors surface per server.
        # Try the endpoint that worked last time first, so the 1-second loop
        # usually needs a single local probe.
        last = self._stun_socks_endpoint
        for endpoint, origin in sorted(candidates, key=lambda item: item[0] != last):
            if probe_socks5_udp(endpoint):
                self._stun_socks_endpoint = endpoint
                return endpoint, origin
        raise ValueError(
            translate(
                config.language,
                "未找到支持 SOCKS5 UDP 的代理端口（已尝试 {endpoints}）",
                endpoints=", ".join(format_host_port(*endpoint) for endpoint, _ in candidates),
            )
        )

    def _geolocate(
        self,
        ips: Iterable[str],
        config: GuardConfig,
        force_refresh: bool,
    ) -> dict[str, IpInfo | None]:
        unique_ips = list(dict.fromkeys(ips))
        geo_by_ip: dict[str, IpInfo | None] = {}
        if config.geo_lookup_mode == "local":
            # A local lookup takes microseconds, so it needs no cache and
            # never sends the egress IP to a third party.
            for ip in unique_ips:
                geo_by_ip[ip] = self._lookup_local_geo(ip, config)

        pending = [ip for ip in unique_ips if geo_by_ip.get(ip) is None]
        if pending and config.geo_providers:
            workers = max(1, min(len(pending), 8))
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="geo-provider") as executor:
                futures = {
                    executor.submit(self._lookup_geo_for_ip, ip, config, force_refresh): ip
                    for ip in pending
                }
                for future in as_completed(futures):
                    geo_by_ip[futures[future]] = future.result()
        return geo_by_ip

    def _lookup_local_geo(self, ip: str, config: GuardConfig) -> IpInfo | None:
        found = self.local_db.lookup(
            ip, config.geoip_db_path, config.geoip_update_schedule()
        )
        if found is None:
            return None
        code, name, path = found
        return IpInfo(ip=ip, country_code=code, country_name=name, provider=f"local:{path.name}")

    def _query_current_ips(self, config: GuardConfig) -> tuple[IpInfo, ...]:
        errors: list[str] = []
        failed: list[str] = []
        results: dict[int, IpInfo] = {}
        workers = max(1, min(len(config.providers), 8))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="ip-provider") as executor:
            futures = {
                executor.submit(
                    self._lookup_provider,
                    provider,
                    config.request_timeout_seconds,
                    "",
                    config.ip_query_network_mode,
                ): (index, provider)
                for index, provider in enumerate(config.providers)
            }
            for future in as_completed(futures):
                index, provider = futures[future]
                try:
                    results[index] = future.result()
                except Exception as exc:
                    errors.append(f"{provider}: {exc}")
                    failed.append(provider)
                    LOG.warning("IP 查询服务失败: %s", errors[-1])
        # Shown on the results page: which providers gave no answer in the last query.
        self.last_failed_providers = [p for p in config.providers if p in failed]
        if not results:
            raise RuntimeError("所有 IP 查询服务均失败: " + "; ".join(errors))
        return tuple(results[index] for index in sorted(results))

    def _lookup_geo_for_ip(
        self,
        ip: str,
        config: GuardConfig,
        force_refresh: bool,
    ) -> IpInfo | None:
        cache_key = (
            ip,
            config.ip_query_network_mode,
            tuple(config.geo_providers),
            config.request_timeout_seconds,
            config.cache_ttl_seconds,
        )
        if not force_refresh:
            cached = self._get_cached_geo(cache_key)
            if cached is not None:
                return cached

        with self._geo_refresh_lock:
            if not force_refresh:
                cached = self._get_cached_geo(cache_key)
                if cached is not None:
                    return cached
            for template in config.geo_providers:
                try:
                    url = template.format(ip=ip)
                    geo = self._lookup_provider(
                        url,
                        config.request_timeout_seconds,
                        expected_ip=ip,
                        network_mode=config.ip_query_network_mode,
                    )
                    if config.cache_ttl_seconds > 0:
                        with self._cache_lock:
                            self._geo_cache[cache_key] = (
                                time.monotonic() + config.cache_ttl_seconds,
                                geo,
                            )
                    return geo
                except (KeyError, OSError, ValueError, urllib.error.URLError) as exc:
                    LOG.warning("GeoIP 补充服务失败 %s: %s", template, exc)
        return None

    def _get_cached_geo(self, cache_key: tuple[object, ...]) -> IpInfo | None:
        with self._cache_lock:
            entry = self._geo_cache.get(cache_key)
            if entry is None:
                return None
            expires_at, info = entry
            if time.monotonic() < expires_at:
                return info
            self._geo_cache.pop(cache_key, None)
        return None

    @staticmethod
    def _merge_geo(original: IpInfo, geo: IpInfo | None) -> IpInfo:
        if geo is None:
            return original
        return IpInfo(
            ip=original.ip,
            country_code=geo.country_code,
            country_name=geo.country_name or original.country_name,
            provider=f"{original.provider} + {geo.provider}",
            source_provider=original.provider,
            source_country_code=original.country_code,
            geo_provider=geo.provider,
        )

    @staticmethod
    def _lookup_provider(
        url: str,
        timeout: int,
        expected_ip: str = "",
        network_mode: str = "direct",
    ) -> IpInfo:
        browser_platform = (
            "Macintosh; Intel Mac OS X 10_15_7"
            if platform.system() == "Darwin"
            else "Windows NT 10.0; Win64; x64"
        )
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Cache-Control": "no-cache, no-store",
            "Pragma": "no-cache",
            "User-Agent": (
                f"Mozilla/5.0 ({browser_platform}) "
                "AppleWebKit/537.36 Chrome/131.0 Safari/537.36"
            ),
        }
        if ".skk.moe/" in url:
            headers.update({"Origin": "https://ip.skk.moe", "Referer": "https://ip.skk.moe/"})
        request = urllib.request.Request(url, headers=headers)
        if network_mode == "direct":
            # Explicitly bypass environment variables and OS HTTP(S) proxy
            # settings. VPN/TUN routes still apply because they are OS routes.
            proxy_handler = urllib.request.ProxyHandler({})
        elif network_mode == "system_proxy":
            # Re-read proxies on every request so changing a proxy line while
            # the guard is running takes effect for the next policy check.
            proxy_handler = urllib.request.ProxyHandler(get_system_proxies())
        else:
            raise ValueError(f"未知网络检测模式: {network_mode}")
        opener = urllib.request.build_opener(proxy_handler)
        with opener.open(request, timeout=timeout) as response:
            text = response.read().decode("utf-8", errors="replace")

        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            payload = {
                key.strip(): value.strip()
                for line in text.splitlines()
                if "=" in line
                for key, value in [line.split("=", 1)]
            }

        if payload.get("success") is False or payload.get("error") is True:
            raise ValueError(payload.get("message") or payload.get("reason") or "服务返回错误")
        ip = str(payload.get("ip") or expected_ip).strip()
        raw_country = str(payload.get("country") or "").strip()
        # Only accept ISO alpha-2 values: some APIs (e.g. SKK) put coordinates
        # in "loc", which Cloudflare trace uses for the country code.
        country_code = next(
            (
                value
                for value in (
                    str(payload.get(key) or "").strip().upper()
                    for key in ("country_code", "countryCode", "loc")
                )
                if len(value) == 2 and value.isalpha()
            ),
            raw_country.upper() if len(raw_country) == 2 and raw_country.isalpha() else "",
        )
        country_name = str(payload.get("country_name") or (raw_country if len(raw_country) != 2 else "")).strip()
        if not ip or not country_code:
            raise ValueError("响应缺少 ip 或 country_code")
        address = ipaddress.ip_address(ip)
        if not address.is_global:
            raise ValueError(f"服务返回非公网 IP: {ip}")
        return IpInfo(ip=ip, country_code=country_code, country_name=country_name, provider=url)


class ClashDetector:
    """Detect whether a system proxy or TUN/VPN route is actually enabled."""

    def detect(self, config: GuardConfig) -> ClashStatus:
        errors: list[str] = []
        try:
            processes = self._find_processes(config.clash_process_names)
        except Exception as exc:
            LOG.warning("代理工具进程检测失败: %s", exc)
            processes = ()
            errors.append(f"进程: {exc}")

        pids = {pid for pid, _ in processes}
        process_names = tuple(sorted({name for _, name in processes}))
        try:
            owned_endpoints = (
                self._find_owned_listeners(pids, config.clash_proxy_ports) if pids else ()
            )
        except Exception as exc:
            LOG.warning("代理工具监听端口检测失败: %s", exc)
            owned_endpoints = ()
            errors.append(f"监听端口: {exc}")
        try:
            configured_system = self._system_proxy_endpoints()
            reachable_system = tuple(
                endpoint for endpoint in configured_system if self._endpoint_reachable(endpoint)
            )
        except Exception as exc:
            LOG.warning("系统代理检测失败: %s", exc)
            configured_system = ()
            reachable_system = ()
            errors.append(f"系统代理: {exc}")
        try:
            tun_interfaces = self._active_tun_interfaces()
        except Exception as exc:
            LOG.warning("TUN/VPN 网卡检测失败: %s", exc)
            tun_interfaces = ()
            errors.append(f"TUN/VPN: {exc}")

        # A listening core port alone does not mean traffic is using it. Only an
        # enabled, reachable OS proxy or an active TUN/VPN interface is evidence.
        has_evidence = bool(reachable_system or tun_interfaces)
        active: Optional[bool] = True if has_evidence else (None if errors else False)
        evidence: list[str] = []
        language = config.language
        if reachable_system:
            evidence.append(
                translate(language, "系统代理 {endpoints}", endpoints=", ".join(reachable_system))
            )
        if tun_interfaces:
            evidence.append("TUN/VPN " + ", ".join(tun_interfaces))
        process_text = ", ".join(process_names)
        process_note = (
            translate(language, "匹配进程 {processes}", processes=process_text)
            if process_text
            else translate(language, "未匹配到已配置进程名")
        )

        if active is True:
            reason = translate(
                language,
                "代理已启用：{evidence}；{process_note}",
                evidence="; ".join(evidence),
                process_note=process_note,
            )
        elif active is None:
            reason = translate(
                language,
                "无法确认代理是否启用（{errors}）",
                errors="; ".join(errors),
            )
            if process_text:
                reason += "; " + translate(language, "匹配进程 {processes}", processes=process_text)
        else:
            details: list[str] = [translate(language, "系统代理和 TUN/VPN 均未启用")]
            if configured_system:
                details.append(
                    translate(
                        language,
                        "系统代理端点不可连接 {endpoints}",
                        endpoints=", ".join(configured_system),
                    )
                )
            if process_text:
                details.append(
                    translate(language, "工具进程仍在运行 {processes}", processes=process_text)
                )
            if owned_endpoints:
                details.append(
                    translate(
                        language,
                        "仅发现监听端口 {endpoints}",
                        endpoints=", ".join(owned_endpoints),
                    )
                )
            reason = translate(language, "代理未启用：{details}", details="; ".join(details))

        return ClashStatus(
            active=active,
            running_processes=process_names,
            proxy_endpoints=tuple(sorted(reachable_system)),
            tun_interfaces=tuple(sorted(tun_interfaces)),
            reason=reason,
            listening_endpoints=tuple(sorted(owned_endpoints)),
        )

    @staticmethod
    def _find_processes(process_names: Iterable[str]) -> tuple[tuple[int, str], ...]:
        wanted = {str(name).strip().lower() for name in process_names}
        matches: list[tuple[int, str]] = []
        for process in psutil.process_iter(["pid", "name", "exe"]):
            try:
                name = str(process.info.get("name") or "").strip()
                executable = process.info.get("exe")
                candidates = {name.lower()}
                if executable:
                    candidates.add(Path(str(executable)).name.lower())
                if wanted.intersection(candidates):
                    matches.append((process.pid, name or Path(str(executable)).name))
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
        return tuple(matches)

    @staticmethod
    def _find_owned_listeners(pids: set[int], ports: Iterable[int]) -> tuple[str, ...]:
        wanted_ports = set(ports)
        endpoints: set[str] = set()
        for connection in psutil.net_connections(kind="tcp"):
            if connection.pid not in pids or connection.status != psutil.CONN_LISTEN:
                continue
            address = connection.laddr
            if not address or int(address.port) not in wanted_ports:
                continue
            host = str(address.ip)
            if host in {"0.0.0.0", "::"}:
                host = "127.0.0.1"
            endpoints.add(f"{host}:{address.port}")
        return tuple(sorted(endpoints))

    @staticmethod
    def _system_proxy_endpoints() -> tuple[str, ...]:
        endpoints: set[str] = set()
        for scheme, raw_value in get_system_proxies().items():
            if scheme.lower() not in {"http", "https", "all", "socks"}:
                continue
            value = str(raw_value)
            parsed = urlparse(value if "://" in value else f"http://{value}")
            host = (parsed.hostname or "").lower()
            if not host or not parsed.port:
                continue
            endpoints.add(f"{host}:{parsed.port}")
        return tuple(sorted(endpoints))

    @staticmethod
    def _endpoint_reachable(endpoint: str) -> bool:
        host, port_text = endpoint.rsplit(":", 1)
        try:
            with socket.create_connection((host, int(port_text)), timeout=0.4):
                return True
        except OSError:
            return False

    @staticmethod
    def _active_tun_interfaces() -> tuple[str, ...]:
        interfaces: list[str] = []
        for name, stats in psutil.net_if_stats().items():
            lower_name = name.lower()
            if stats.isup and any(keyword in lower_name for keyword in CLASH_TUN_KEYWORDS):
                interfaces.append(name)
        return tuple(sorted(interfaces))


def _split_process_patterns(
    process_names: Iterable[str],
) -> tuple[set[str], tuple[str, ...], tuple[str, ...]]:
    names: set[str] = set()
    patterns: list[str] = []
    cmdline_patterns: list[str] = []
    for value in process_names:
        text = str(value).strip().lower()
        if not text:
            continue
        if text.startswith(CMDLINE_PREFIX):
            pattern = text[len(CMDLINE_PREFIX):].strip()
            if pattern:
                cmdline_patterns.append(pattern.replace("\\", "/"))
            continue
        text = text.replace("\\", "/")
        if "/" in text or "*" in text or "?" in text:
            patterns.append(text)
        else:
            names.add(text)
    return names, tuple(patterns), tuple(cmdline_patterns)


class ProcessTerminator:
    def terminate_named(self, process_names: Iterable[str], grace_seconds: float = 3.0) -> tuple[int, ...]:
        wanted, patterns, cmdline_patterns = _split_process_patterns(process_names)
        current_pid = os.getpid()
        try:
            own_exe = str(Path(psutil.Process(current_pid).exe())).lower().replace("\\", "/")
        except (psutil.Error, OSError):
            own_exe = ""
        matched: list[psutil.Process] = []

        for process in psutil.process_iter(["pid", "name", "exe"]):
            try:
                if process.pid == current_pid:
                    continue
                candidates = {str(process.info.get("name") or "").lower()}
                executable = process.info.get("exe")
                exe_path = ""
                if executable:
                    candidates.add(Path(str(executable)).name.lower())
                    exe_path = str(executable).lower().replace("\\", "/")
                by_pattern = bool(exe_path) and exe_path != own_exe and any(
                    fnmatchcase(exe_path, pattern) for pattern in patterns
                )
                by_cmdline = False
                if cmdline_patterns and not by_pattern and candidates & _CMDLINE_HOSTS:
                    try:
                        cmdline = " ".join(process.cmdline()).lower().replace("\\", "/")
                    except (psutil.Error, OSError):
                        cmdline = ""
                    by_cmdline = bool(cmdline) and any(
                        fnmatchcase(cmdline, pattern) for pattern in cmdline_patterns
                    )
                if wanted.intersection(candidates) or by_pattern or by_cmdline:
                    process.terminate()
                    matched.append(process)
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess) as exc:
                LOG.warning("无法终止 PID %s: %s", getattr(process, "pid", "?"), exc)

        if not matched:
            return ()
        _, alive = psutil.wait_procs(matched, timeout=grace_seconds)
        for process in alive:
            try:
                process.kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess) as exc:
                LOG.warning("无法强制终止 PID %s: %s", process.pid, exc)
        return tuple(process.pid for process in matched)


class GuardService:
    def __init__(
        self,
        config_path: Path,
        lookup: Optional[GeoLookup] = None,
        terminator: Optional[ProcessTerminator] = None,
        clash_detector: Optional[ClashDetector] = None,
        on_result: Optional[Callable[[CheckResult], None]] = None,
    ) -> None:
        self.config_path = config_path
        self.lookup = lookup or GeoLookup(config_path.parent)
        self.terminator = terminator or ProcessTerminator()
        self.clash_detector = clash_detector or ClashDetector()
        self.on_result = on_result
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._lock = threading.RLock()
        self._thread: Optional[threading.Thread] = None
        self._last_logged_key: tuple[Optional[bool], str] | None = None
        self._last_logged_at = 0.0
        self.config = load_config(config_path)
        self._config_mtime_ns = self._get_config_mtime_ns()
        self.last_result = CheckResult(None, translate(self.config.language, "尚未检查"))

    def _get_config_mtime_ns(self) -> int:
        try:
            return self.config_path.stat().st_mtime_ns
        except OSError:
            return -1

    def reload_config(self) -> GuardConfig:
        config = load_config(self.config_path)
        with self._lock:
            self.config = config
            self._config_mtime_ns = self._get_config_mtime_ns()
            self._wake_event.set()
            return self.config

    def reload_if_changed(self) -> bool:
        mtime = self._get_config_mtime_ns()
        if mtime == self._config_mtime_ns:
            return False
        self.reload_config()
        self._publish(
            CheckResult(
                None,
                translate(self.config.language, "检测到配置变化，已自动重新加载"),
            )
        )
        return True

    def set_enabled(self, enabled: bool) -> None:
        with self._lock:
            self.config.enabled = bool(enabled)
            save_config(self.config_path, self.config)
            self._config_mtime_ns = self._get_config_mtime_ns()
            self._wake_event.set()
        self._publish(
            CheckResult(
                None,
                translate(
                    self.config.language,
                    "监控已开启" if enabled else "监控已暂停",
                ),
            )
        )

    def check_once(self, enforce: bool = True, force_refresh: bool = False) -> CheckResult:
        with self._lock:
            config = GuardConfig(**asdict(self.config)).normalized()

        clash_status = self.clash_detector.detect(config)
        configured_network_mode = config.ip_query_network_mode
        effective_network_mode = resolve_ip_query_network_mode(config, clash_status)
        config.ip_query_network_mode = effective_network_mode
        infos: tuple[IpInfo, ...] = ()
        evaluated: list[tuple[IpInfo, PolicyResult]] = []
        lookup_error: Exception | None = None
        try:
            lookup_all = getattr(self.lookup, "lookup_all", None)
            infos = (
                tuple(lookup_all(config, force_refresh=force_refresh))
                if lookup_all
                else (self.lookup.lookup(config),)
            )
            evaluated = [(info, evaluate_policy(info, config)) for info in infos]
        except Exception as exc:  # Keep the monitor alive when a provider is unavailable.
            lookup_error = exc
            LOG.exception("检查公网 IP 失败")

        stun_observations: tuple[StunObservation, ...] = ()
        stun_evaluated: list[tuple[IpInfo, PolicyResult]] = []
        stun_unknown = False
        # always: every check; fallback: only when every HTTPS provider failed.
        stun_fallback = config.stun_mode == "fallback" and lookup_error is not None
        lookup_stun = (
            getattr(self.lookup, "lookup_stun", None)
            if config.stun_mode == "always" or stun_fallback
            else None
        )
        if lookup_stun is not None:
            try:
                stun_observations = tuple(
                    lookup_stun(config, force_refresh=force_refresh, clash_status=clash_status)
                )
            except Exception:
                LOG.exception("STUN 检测失败")
            for observation in stun_observations:
                if not observation.ok or observation.info is None:
                    continue
                policy = evaluate_policy(observation.info, config)
                stun_evaluated.append(
                    (
                        observation.info,
                        PolicyResult(policy.compliant, f"STUN {observation.server}: {policy.reason}"),
                    )
                )
            # Like HTTP providers, a partial failure is fine; no answer at all is unknown.
            stun_unknown = config.stun_mode == "always" and not stun_evaluated
        # The STUN egress (geolocated with the GeoIP database) replaces the failed HTTPS answers.
        http_unknown = lookup_error is not None and not (stun_fallback and stun_evaluated)

        denied = [
            (info, policy) for info, policy in evaluated + stun_evaluated if not policy.compliant
        ]
        clash_denied = config.clash_required and clash_status.active is False
        clash_unknown = config.clash_required and clash_status.active is None
        if denied or clash_denied:
            compliant: Optional[bool] = False
        elif http_unknown or clash_unknown or stun_unknown:
            compliant = None
        else:
            compliant = True

        killed: tuple[int, ...] = ()
        should_terminate = compliant is False or (compliant is None and config.fail_closed)
        if should_terminate and enforce:
            killed = self.terminator.terminate_named(config.process_names)

        language = config.language
        if configured_network_mode == "auto":
            route_text = translate(
                language,
                "系统代理出口" if effective_network_mode == "system_proxy" else "本机直连",
            )
            network_reason = translate(language, "IP 检测线路：自动选择 {route}", route=route_text)
        else:
            network_reason = translate(
                language,
                "IP 检测线路：手动本机直连"
                if effective_network_mode == "direct"
                else "IP 检测线路：手动系统代理出口",
            )
        parts = [clash_status.reason, network_reason]
        primary: IpInfo | None = None
        if evaluated:
            observations = ", ".join(
                f"{info.country_code or '?'}@{info.ip}" for info, _ in evaluated
            )
            parts.append(translate(language, "多源观测 [{observations}]", observations=observations))
        if lookup_stun is not None:
            stun_text = ", ".join(
                f"{item.info.country_code}@{item.info.ip}"
                if item.ok and item.info is not None
                else f"{item.server}: {item.error}"
                for item in stun_observations
            ) or translate(language, "无结果")
            parts.append(translate(language, "STUN 观测 [{observations}]", observations=stun_text))
        if denied:
            parts.extend(policy.reason for _, policy in denied)
            primary = denied[0][0]
        elif evaluated or stun_evaluated:
            parts.append(translate(language, "所有已观测出口均符合 IP 策略"))
            primary = (evaluated or stun_evaluated)[0][0]
        if lookup_error is not None:
            parts.append(translate(language, "IP 查询失败: {error}", error=lookup_error))
            if stun_fallback:
                parts.append(
                    translate(language, "已改用 STUN + GeoIP 判断")
                    if stun_evaluated
                    else translate(language, "STUN 备用检测也没有结果")
                )
        if compliant is False:
            parts.append(
                translate(language, "已终止 {count} 个 Kiro 进程", count=len(killed))
                if enforce
                else translate(language, "未执行终止")
            )
        elif compliant is None:
            if config.fail_closed and enforce:
                parts.append(
                    translate(
                        language,
                        "故障关闭策略已终止 {count} 个 Kiro 进程",
                        count=len(killed),
                    )
                )
            else:
                parts.append(translate(language, "状态无法确认，未终止进程"))
        else:
            parts.append(translate(language, "代理状态与公网 IP 联合检查通过"))
        separator = "; " if effective_language(language) == "en" else "；"
        result = CheckResult(
            compliant,
            separator.join(parts),
            primary,
            killed,
            clash_status,
            stun_observations,
        )
        self._publish(result)
        return result

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name="ip-guard-monitor", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5)

    def _run(self) -> None:
        next_check = 0.0
        while not self._stop_event.is_set():
            try:
                if self.reload_if_changed():
                    next_check = 0.0
            except ValueError as exc:
                LOG.error("配置自动重新加载失败: %s", exc)

            with self._lock:
                enabled = self.config.enabled
                interval = self.config.check_interval_seconds
            now = time.monotonic()
            if enabled and now >= next_check:
                self.check_once(enforce=True)
                next_check = time.monotonic() + interval
            elif not enabled:
                next_check = 0.0

            if enabled:
                wait_seconds = max(0.1, min(2.0, next_check - time.monotonic()))
            else:
                wait_seconds = 2.0
            woke = self._wake_event.wait(wait_seconds)
            self._wake_event.clear()
            if woke:
                next_check = 0.0

    def _publish(self, result: CheckResult) -> None:
        self.last_result = result
        # Checks run every second by default. Log a result when it changes and
        # repeat an unchanged result only periodically, so logs stay small.
        key = (result.compliant, result.message)
        now = time.monotonic()
        if key != self._last_logged_key or now - self._last_logged_at >= _REPEAT_LOG_SECONDS:
            self._last_logged_key = key
            self._last_logged_at = now
            if result.compliant is False:
                LOG.error(result.message)
            else:
                LOG.info(result.message)
        if self.on_result:
            try:
                self.on_result(result)
            except Exception:
                LOG.exception("状态回调执行失败")
