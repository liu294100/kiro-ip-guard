from __future__ import annotations

import ipaddress
import re
import threading
import time
import tkinter as tk
import webbrowser
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Mapping
from urllib.parse import urlparse

from . import __version__, features
from .autostart import install_autostart, is_autostart_installed, remove_autostart
from .core import (
    DEFAULT_STUN_SERVERS,
    ClashDetector,
    GeoLookup,
    GEO_LOOKUP_MODES,
    GuardConfig,
    IpInfo,
    NETWORK_MODES,
    StunObservation,
    POLICY_MODES,
    evaluate_policy,
    get_system_proxies,
    load_config,
    resolve_ip_query_network_mode,
    save_config,
)
from .geoip_db import (
    DEFAULT_GEOIP_UPDATE_INTERVAL_HOURS,
    DEFAULT_GEOIP_UPDATE_TIME,
    GEOIP_UPDATE_MODES,
    GeoUpdateSchedule,
    validate_database,
)
from .stun import normalize_stun_server, parse_socks_proxy
from .resources import (
    SETTINGS_WINDOW_TITLE_PREFIX,
    acquire_settings_window,
    apply_tk_window_icon,
    focus_window_titled,
    model_trace_signal,
    request_model_trace,
)
from .theme import COLORS, HeroHeader, SideNav, apply_theme
from .i18n import SUPPORTED_LANGUAGES, translate
from .update import (
    SETTINGS_EXIT_ALREADY_OPEN,
    SETTINGS_EXIT_RESTART_FOR_UPDATE,
    ReleaseInfo,
    can_self_update,
    check_latest_release,
    install_release,
    uses_installer,
)

COUNTRY_CODE_PATTERN = re.compile(r"^[A-Za-z]{2}$")
WEEKDAY_LABELS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
WEEK_OF_MONTH_LABELS = ("第 1 个", "第 2 个", "第 3 个", "第 4 个", "最后一个")


def _choice_index(value: object, labels: tuple[str, ...], translate_label) -> int:
    """Accept a 1-based number or a (translated) label; return the 1-based index."""
    text = str(value or "").strip()
    if text.isdigit():
        return int(text)
    for index, label in enumerate(labels, start=1):
        if text in {label, translate_label(label)}:
            return index
    raise ValueError(text)


class ScrollableFrame(ttk.Frame):
    def __init__(self, parent: tk.Misc) -> None:
        super().__init__(parent)
        self.canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0)
        scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.content = ttk.Frame(self.canvas, padding=(0, 0, 8, 0))
        self.window_id = self.canvas.create_window((0, 0), window=self.content, anchor="nw")
        self.canvas.configure(yscrollcommand=scrollbar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self.content.bind("<Configure>", self._update_scroll_region)
        self.canvas.bind("<Configure>", self._resize_content)
        self.canvas.bind("<Enter>", self._bind_mousewheel)
        self.canvas.bind("<Leave>", self._unbind_mousewheel)

    def _update_scroll_region(self, event: tk.Event[tk.Misc]) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _resize_content(self, event: tk.Event[tk.Misc]) -> None:
        self.canvas.itemconfigure(self.window_id, width=event.width)

    def _bind_mousewheel(self, event: tk.Event[tk.Misc]) -> None:
        self.canvas.bind_all("<MouseWheel>", self._on_mousewheel)
        self.canvas.bind_all("<Button-4>", self._on_mousewheel)
        self.canvas.bind_all("<Button-5>", self._on_mousewheel)

    def _unbind_mousewheel(self, event: tk.Event[tk.Misc]) -> None:
        self.canvas.unbind_all("<MouseWheel>")
        self.canvas.unbind_all("<Button-4>")
        self.canvas.unbind_all("<Button-5>")

    def _on_mousewheel(self, event: tk.Event[tk.Misc]) -> str:
        if getattr(event, "num", None) == 4:
            units = -3
        elif getattr(event, "num", None) == 5:
            units = 3
        else:
            units = -max(-3, min(3, int(getattr(event, "delta", 0) / 120)))
        self.canvas.yview_scroll(units, "units")
        return "break"


def _split_values(value: object) -> list[str]:
    text = str(value or "").replace("，", ",").replace(";", ",")
    return [item.strip() for line in text.splitlines() for item in line.split(",") if item.strip()]


def _as_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def config_from_form(values: Mapping[str, object]) -> GuardConfig:
    language = str(values.get("language", "auto") or "auto").strip()
    if language == "zh_CN":
        language = "zh-CN"
    if language not in SUPPORTED_LANGUAGES:
        raise ValueError("language must be auto, zh-CN, or en")

    def text(message: str, **params: object) -> str:
        return translate(language, message, **params)

    policy_mode = str(values.get("policy_mode", "")).strip().lower()
    if policy_mode not in POLICY_MODES:
        raise ValueError(text("策略模式必须选择仅白名单、仅黑名单或组合模式"))
    network_mode = str(values.get("ip_query_network_mode", "")).strip().lower()
    if network_mode not in NETWORK_MODES:
        raise ValueError(text("网络检测模式必须选择自动、本机直连或系统代理出口"))
    geo_lookup_mode = str(values.get("geo_lookup_mode", "local") or "local").strip().lower()
    if geo_lookup_mode not in GEO_LOOKUP_MODES:
        raise ValueError(text("国家/地区判断方式必须选择本地 GeoIP 数据库优先或仅在线接口"))
    geoip_db_path = str(values.get("geoip_db_path", "") or "").strip().strip('"')
    if geoip_db_path and not Path(geoip_db_path).expanduser().is_file():
        raise ValueError(text("GeoIP 数据库文件不存在: {path}", path=geoip_db_path))

    geoip_update_mode = str(values.get("geoip_update_mode", "interval") or "interval").strip().lower()
    if geoip_update_mode not in GEOIP_UPDATE_MODES:
        raise ValueError(text("GeoIP 更新方式必须选择按间隔、每周或每月"))
    try:
        geoip_interval_hours = int(
            str(values.get("geoip_update_interval_hours", DEFAULT_GEOIP_UPDATE_INTERVAL_HOURS)).strip()
        )
        geoip_weekday = _choice_index(values.get("geoip_update_weekday", 5), WEEKDAY_LABELS, text)
        geoip_week = _choice_index(values.get("geoip_update_week_of_month", 1), WEEK_OF_MONTH_LABELS, text)
    except ValueError as exc:
        raise ValueError(text("GeoIP 更新间隔、星期和周次必须是有效值")) from exc
    try:
        geoip_schedule = GeoUpdateSchedule(
            mode=geoip_update_mode,
            interval_hours=geoip_interval_hours,
            time=str(values.get("geoip_update_time", DEFAULT_GEOIP_UPDATE_TIME) or "").strip(),
            weekday=geoip_weekday,
            week_of_month=geoip_week,
        )
    except ValueError as exc:
        raise ValueError(text("GeoIP 更新计划无效: {error}", error=exc)) from exc

    try:
        interval = int(str(values.get("check_interval_seconds", "")).strip())
        cache_ttl = int(str(values.get("cache_ttl_seconds", "")).strip())
        timeout = int(str(values.get("request_timeout_seconds", "")).strip())
    except ValueError as exc:
        raise ValueError(text("检查间隔、IP 地区缓存时间和请求超时必须是整数")) from exc

    if not 1 <= interval <= 86400:
        raise ValueError(text("检查间隔必须在 1～86400 秒之间"))
    if not 0 <= cache_ttl <= 86400:
        raise ValueError(text("同一 IP 的地区缓存时间必须在 0～86400 秒之间；0 表示禁用缓存"))
    if not 1 <= timeout <= 60:
        raise ValueError(text("请求超时必须在 1～60 秒之间"))

    allowed = _split_values(values.get("allowed_country_codes"))
    blocked = _split_values(values.get("blocked_country_codes"))
    for code in allowed + blocked:
        if not COUNTRY_CODE_PATTERN.fullmatch(code):
            raise ValueError(text("国家/地区代码必须是两个英文字母: {code}", code=code))

    allowed_set = {code.upper() for code in allowed}
    blocked_set = {code.upper() for code in blocked}
    overlap = sorted(allowed_set & blocked_set)
    if policy_mode == "combined" and overlap:
        raise ValueError(
            text("组合模式下，以下地区同时存在于白名单和黑名单: {codes}", codes=", ".join(overlap))
        )
    if policy_mode == "allowlist" and not allowed_set:
        raise ValueError(text("仅白名单模式至少需要填写一个允许国家/地区"))

    networks = _split_values(values.get("blocked_ip_networks"))
    for network in networks:
        try:
            ipaddress.ip_network(network, strict=False)
        except ValueError as exc:
            raise ValueError(text("无效的 IP/CIDR 黑名单项: {network}", network=network)) from exc

    process_names = _split_values(values.get("process_names"))
    if not process_names:
        raise ValueError(text("至少需要填写一个待保护的进程名"))

    clash_process_names = _split_values(values.get("clash_process_names"))
    if not clash_process_names:
        raise ValueError(text("至少需要填写一个代理工具进程名"))
    raw_clash_ports = _split_values(values.get("clash_proxy_ports"))
    try:
        clash_proxy_ports = [int(port) for port in raw_clash_ports]
    except ValueError as exc:
        raise ValueError(text("代理工具监听端口必须是整数")) from exc
    if not clash_proxy_ports or any(port < 1 or port > 65535 for port in clash_proxy_ports):
        raise ValueError(text("代理工具监听端口必须位于 1～65535，且至少填写一个"))

    providers = _split_values(values.get("providers"))
    geo_providers = _split_values(values.get("geo_providers"))
    if not providers:
        raise ValueError(text("至少需要填写一个公网 IP 查询源"))
    for url in providers + geo_providers:
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.netloc:
            raise ValueError(text("查询源必须是有效的 HTTPS URL: {url}", url=url))
    for url in geo_providers:
        if "{ip}" not in url:
            raise ValueError(text("GeoIP 查询源必须包含 {ip} 占位符: {url}", ip="{ip}", url=url))

    raw_stun_servers = values.get("stun_servers")
    stun_servers = (
        _split_values(raw_stun_servers) if raw_stun_servers is not None else list(DEFAULT_STUN_SERVERS)
    )
    if not stun_servers:
        raise ValueError(text("至少需要填写一个 STUN 服务器"))
    raw_stun_active = values.get("stun_active_servers")
    try:
        stun_servers = list(dict.fromkeys(normalize_stun_server(item) for item in stun_servers))
        if raw_stun_active is None:
            stun_active = [s for s in DEFAULT_STUN_SERVERS if s in stun_servers] or stun_servers[:1]
        else:
            stun_active = [normalize_stun_server(item) for item in _split_values(raw_stun_active)]
    except ValueError as exc:
        raise ValueError(text("STUN 服务器地址无效: {error}", error=exc)) from exc
    stun_active = [item for item in stun_active if item in stun_servers]
    if not stun_active:
        raise ValueError(text("至少选择一个生效的 STUN 服务器"))
    stun_socks_proxy = str(values.get("stun_socks_proxy", "") or "").strip()
    if stun_socks_proxy:
        try:
            parse_socks_proxy(stun_socks_proxy)
        except ValueError as exc:
            raise ValueError(text("SOCKS5 代理地址无效: {error}", error=exc)) from exc

    return GuardConfig(
        enabled=_as_bool(values.get("enabled")),
        policy_mode=policy_mode,
        ip_query_network_mode=network_mode,
        geo_lookup_mode=geo_lookup_mode,
        geoip_db_path=geoip_db_path,
        geoip_update_mode=geoip_schedule.mode,
        geoip_update_interval_hours=geoip_schedule.interval_hours,
        geoip_update_time=geoip_schedule.time,
        geoip_update_weekday=geoip_schedule.weekday,
        geoip_update_week_of_month=geoip_schedule.week_of_month,
        language=language,
        check_updates=_as_bool(values.get("check_updates", True)),
        auto_install_updates=_as_bool(values.get("auto_install_updates", True)),
        check_interval_seconds=interval,
        cache_ttl_seconds=cache_ttl,
        request_timeout_seconds=timeout,
        allowed_country_codes=allowed,
        blocked_country_codes=blocked,
        blocked_ip_networks=networks,
        process_names=process_names,
        fail_closed=_as_bool(values.get("fail_closed")),
        clash_required=_as_bool(values.get("clash_required")),
        clash_process_names=clash_process_names,
        clash_proxy_ports=clash_proxy_ports,
        claude_route_checks_enabled=_as_bool(values.get("claude_route_checks_enabled")),
        providers=providers,
        geo_providers=geo_providers,
        stun_enabled=_as_bool(values.get("stun_enabled", False)),
        stun_mode=str(values.get("stun_mode", "") or "").strip(),
        stun_servers=stun_servers,
        stun_active_servers=stun_active,
        stun_socks_proxy=stun_socks_proxy,
    ).normalized()


class SettingsWindow:
    def __init__(self, root: tk.Tk, config_path: Path, config: GuardConfig) -> None:
        self.root = root
        self.config_path = config_path
        self.language = config.language
        self.testing = False
        self.exit_code = 0
        self.installing_update = False
        self.checking_updates = False
        self.updating_geoip = False
        self.geo_lookup = GeoLookup(config_path.parent)
        self.vars: dict[str, tk.Variable] = {
            "enabled": tk.BooleanVar(),
            "policy_mode": tk.StringVar(),
            "ip_query_network_mode": tk.StringVar(),
            "geo_lookup_mode": tk.StringVar(),
            "geoip_db_path": tk.StringVar(),
            "geoip_update_mode": tk.StringVar(),
            "geoip_update_interval_hours": tk.StringVar(),
            "geoip_update_time": tk.StringVar(),
            "geoip_update_weekday": tk.StringVar(),
            "geoip_update_week_of_month": tk.StringVar(),
            "stun_enabled": tk.BooleanVar(),
            "stun_mode": tk.StringVar(),
            "stun_socks_proxy": tk.StringVar(),
            "language": tk.StringVar(),
            "check_updates": tk.BooleanVar(),
            "auto_install_updates": tk.BooleanVar(),
            "check_interval_seconds": tk.StringVar(),
            "cache_ttl_seconds": tk.StringVar(),
            "request_timeout_seconds": tk.StringVar(),
            "allowed_country_codes": tk.StringVar(),
            "blocked_country_codes": tk.StringVar(),
            "fail_closed": tk.BooleanVar(),
            "clash_required": tk.BooleanVar(),
            "claude_route_checks_enabled": tk.BooleanVar(),
        }
        self.text_fields: dict[str, tk.Text] = {}
        self.status = tk.StringVar(value=self._t("配置文件：{path}", path=config_path))
        self.autostart_status = tk.StringVar()
        self.last_checked = tk.StringVar(value=self._t("尚未检测"))
        self.proxy_status = tk.StringVar(value=self._t("系统代理：尚未读取"))
        self.update_status = tk.StringVar(value=self._t("尚未检查更新"))
        self.geoip_status = tk.StringVar()
        self.geoip_result_status = tk.StringVar(value=self._t("GeoIP：尚未检测"))

        root.title(f"Kiro IP Guard v{__version__} {self._t('设置')}")
        apply_tk_window_icon(root)
        screen_width = root.winfo_screenwidth()
        screen_height = root.winfo_screenheight()
        width = min(1220, max(960, screen_width - 80))
        height = min(900, max(640, screen_height - 60))
        x = max(0, (screen_width - width) // 2)
        y = max(0, (screen_height - height) // 2)
        root.geometry(f"{width}x{height}+{x}+{y}")
        root.minsize(min(960, width), min(640, height))
        self._set_native_appearance()
        self._build_ui()
        self._load_into_form(config)
        self._refresh_header_status()
        self._refresh_autostart_status()
        self._refresh_geoip_status()
        root.protocol("WM_DELETE_WINDOW", self._on_close_request)

    def _t(self, text: str, **values: object) -> str:
        return translate(self.language, text, **values)

    def _refresh_autostart_status(self) -> None:
        try:
            installed = is_autostart_installed()
            self.autostart_status.set(
                self._t("当前：已开启开机启动")
                if installed
                else self._t("当前：手动运行（未开机启动）")
            )
            header = getattr(self, "header", None)
            if header is not None:
                header.set_badge(
                    self._t("开机启动：已开启") if installed else self._t("开机启动：未开启"),
                    COLORS["success"] if installed else COLORS["faint"],
                )
        except RuntimeError as exc:
            self.autostart_status.set(str(exc))

    def _install_autostart(self) -> None:
        try:
            destination = install_autostart(self.config_path)
            self.status.set(self._t("已开启用户级开机启动：{destination}", destination=destination))
            self._refresh_autostart_status()
        except (OSError, RuntimeError) as exc:
            messagebox.showerror(self._t("无法开启开机启动"), str(exc), parent=self.root)

    def _remove_autostart(self) -> None:
        try:
            destination = remove_autostart()
            self.status.set(self._t("已关闭用户级开机启动：{destination}", destination=destination))
            self._refresh_autostart_status()
        except (OSError, RuntimeError) as exc:
            messagebox.showerror(self._t("无法关闭开机启动"), str(exc), parent=self.root)

    def _set_native_appearance(self) -> None:
        # Neon dark theme with a CJK UI font (Microsoft YaHei UI / PingFang SC) for crisp Chinese text.
        self.fonts = apply_theme(self.root)

    def _build_ui(self) -> None:
        outer = ttk.Frame(self.root, padding=(16, 14, 16, 14))
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(1, weight=1)

        self.header = HeroHeader(
            outer,
            title="Kiro IP Guard",
            version=f"v{__version__}",
            subtitle=self._t("公网 IP 地区守护 + Kiro / Claude Code / Codex 配置管理。保存后，正在运行的托盘程序会自动应用。"),
            fonts=self.fonts,
        )
        self.header.grid(row=0, column=0, sticky="ew", pady=(0, 14))
        self.vars["enabled"].trace_add("write", lambda *_: self._refresh_header_status())

        body = ttk.Frame(outer)
        body.grid(row=1, column=0, sticky="nsew")
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)
        sidebar = ttk.Frame(body)
        sidebar.grid(row=0, column=0, sticky="ns", padx=(0, 14))
        sidebar.rowconfigure(0, weight=1)
        menu = ScrollableFrame(sidebar)
        menu.grid(row=0, column=0, sticky="nsew")
        menu.canvas.configure(width=SideNav.WIDTH)
        menu.content.configure(padding=0)
        self._menu_canvas = menu.canvas
        self.nav = SideNav(menu.content, fonts=self.fonts, on_select=self._show_page)
        self.nav.pack(fill="both", expand=True)
        self._page_host = ttk.Frame(body)
        self._page_host.grid(row=0, column=1, sticky="nsew")
        self._page_host.columnconfigure(0, weight=1)
        self._page_host.rowconfigure(0, weight=1)
        self._pages: dict[str, tuple[ttk.Frame, ttk.Frame]] = {}
        self._current_page = ""

        self._build_basic_tab(self._new_page("policy", scroll=True))
        self._build_results_tab(self._new_page("results", scroll=False))
        self._build_advanced_tab(self._new_page("providers", scroll=True))
        self._build_startup_tab(self._new_page("startup", scroll=True))

        self.nav.section(self._t("IP 守护"))
        self.nav.item("policy", "◈", self._t("策略与监控"))
        self.nav.item("results", "◉", self._t("检测结果"))
        self.nav.item("providers", "◎", self._t("查询源"))
        self.nav.item("startup", "⚡", self._t("启动与更新"))

        self.ai = None
        try:
            from .ai_pages import AIConfigController

            self.ai = AIConfigController(
                self.root, self.status.set, self._show_page, self.nav.set_badge, language=self.language
            )
        except Exception as exc:  # the IP guard pages keep working without the AI tools
            self.status.set(self._t("AI 配置管理不可用：{error}", error=exc))
        if self.ai is not None or features.MODEL_TRACE:
            self.nav.section(self._t("AI 配置"))
        if self.ai is not None:
            for key, icon, label in (
                ("ai_overview", "▦", "总览"),
                ("ai_project", "▤", "项目配置"),
                ("ai_global", "◇", "全局配置"),
                ("ai_problems", "▲", "问题检查"),
                ("ai_migrate", "⇄", "迁移到 Kiro"),
                ("ai_hub", "⬢", "MCP Hub"),
                ("ai_history", "↺", "修改记录"),
                ("ai_settings", "☰", "扫描设置"),
            ):
                self._new_page(key, scroll=False)
                self.nav.item(key, icon, self._t(label))
        self._model_page = None
        if features.MODEL_TRACE:
            self._new_page("tool_modeltrace", scroll=False)
            self.nav.item("tool_modeltrace", "⌖", self._t("模型检测"))
        self.nav.footer(self._t("Kiro IP Guard v{version}\n开机自启时静默驻留托盘；左键托盘图标打开本界面。", version=__version__))

        from . import feedback

        self._pinned_nav = SideNav(sidebar, fonts=self.fonts, on_select=self._show_page)
        self._pinned_nav.grid(row=1, column=0, sticky="ew")
        self._pinned_nav.item("tool_feedback", "✉", self._t("反馈意见"))
        feedback.build(self._new_page("tool_feedback", scroll=True), self._t, self.status.set)

        status_bar = ttk.Frame(outer, style="StatusBar.TFrame")
        status_bar.grid(row=2, column=0, sticky="ew", pady=(14, 0))
        status_bar.columnconfigure(1, weight=1)
        tk.Frame(status_bar, width=3, background=COLORS["accent"]).grid(row=0, column=0, sticky="ns")
        ttk.Label(status_bar, textvariable=self.status, style="StatusBar.TLabel", wraplength=1000).grid(
            row=0, column=1, sticky="ew"
        )

        buttons = ttk.Frame(outer)
        buttons.grid(row=3, column=0, sticky="ew", pady=(12, 0))
        self._guard_buttons = buttons
        ttk.Button(buttons, text=self._t("恢复默认值"), style="Ghost.TButton", command=self._reset_defaults).pack(side="left")
        ttk.Button(buttons, text=self._t("取消"), command=self._on_close_request).pack(side="right")
        ttk.Button(buttons, text=self._t("保存并关闭"), style="Accent.TButton", command=lambda: self._save(True)).pack(
            side="right", padx=8
        )
        ttk.Button(buttons, text=self._t("保存"), command=lambda: self._save(False)).pack(side="right")
        self._show_page("policy")

    def _new_page(self, key: str, scroll: bool) -> ttk.Frame:
        frame = ttk.Frame(self._page_host)
        frame.grid(row=0, column=0, sticky="nsew")
        if scroll:
            scroller = ScrollableFrame(frame)
            scroller.pack(fill="both", expand=True)
            content = scroller.content
        else:
            content = ttk.Frame(frame, padding=(2, 2, 6, 2))
            content.pack(fill="both", expand=True)
        self._pages[key] = (frame, content)
        return content

    def _show_page(self, key: str) -> None:
        if key not in self._pages:
            return
        frame, content = self._pages[key]
        if key == "tool_modeltrace" and self._model_page is None:
            from .model_trace import ModelTracePage

            def page_status(message: str) -> None:
                if self._current_page == key:
                    self.status.set(message)

            self._model_page = ModelTracePage(content, self._t, page_status, self.config_path.parent / "modeltrace",
                                              bool(self.vars["check_updates"].get()))
        if key.startswith("ai_") and self.ai is not None and key not in self.ai.pages:
            try:
                self.ai.build(key, content)
            except Exception as exc:
                self.status.set(self._t("AI 配置管理不可用：{error}", error=exc))
                return
        frame.tkraise()
        self.nav.select(key)
        self._pinned_nav.select(key)
        self._current_page = key
        if key.startswith(("ai_", "tool_")):
            self._guard_buttons.grid_remove()
            if key.startswith("ai_") and self.ai is not None:
                self.ai.shown(key)
        else:
            self._guard_buttons.grid()

    def show_model_trace(self) -> None:
        if "tool_modeltrace" not in self._pages:
            return
        self._show_page("tool_modeltrace")
        self._menu_canvas.yview_moveto(1)
        self.root.deiconify()
        self.root.lift()

    def watch_model_trace_requests(self) -> None:
        # The tray and the single settings window are separate processes. Only
        # consume an empty, short-lived directory, never arbitrary commands.
        signal = model_trace_signal(self.config_path)
        try:
            age = time.time() - signal.stat().st_mtime
            signal.rmdir()
        except OSError:
            pass
        else:
            if age < 30 and not self.installing_update:
                self.show_model_trace()
        self.root.after(500, self.watch_model_trace_requests)

    def _refresh_header_status(self) -> None:
        header = getattr(self, "header", None)
        if header is None:
            return
        try:
            enabled = bool(self.vars["enabled"].get())
        except tk.TclError:
            enabled = False
        if enabled:
            header.set_status(self._t("后台监控已开启"), COLORS["success"])
        else:
            header.set_status(self._t("后台监控已关闭"), COLORS["warning"])

    def _build_basic_tab(self, parent: ttk.Frame) -> None:
        parent.columnconfigure(1, weight=1)
        row = 0
        ttk.Checkbutton(parent, text=self._t("开启后台监控"), variable=self.vars["enabled"]).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(0, 10)
        )
        row += 1
        ttk.Checkbutton(
            parent,
            text=self._t("要求系统代理或 TUN/VPN 已实际启用（与公网 IP 策略同时满足）"),
            variable=self.vars["clash_required"],
        ).grid(row=row, column=0, columnspan=2, sticky="w", pady=(0, 10))
        row += 1
        mode_frame = ttk.LabelFrame(parent, text=self._t("策略模式"), padding=8)
        mode_frame.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(0, 10))
        ttk.Radiobutton(
            mode_frame,
            text=self._t("仅白名单（只允许名单内地区）"),
            value="allowlist",
            variable=self.vars["policy_mode"],
        ).pack(anchor="w")
        ttk.Radiobutton(
            mode_frame,
            text=self._t("仅黑名单（只禁止名单内地区/IP）"),
            value="blocklist",
            variable=self.vars["policy_mode"],
        ).pack(anchor="w")
        ttk.Radiobutton(
            mode_frame,
            text=self._t("组合模式（先黑名单，再检查白名单）"),
            value="combined",
            variable=self.vars["policy_mode"],
        ).pack(anchor="w")
        row += 1
        self._entry(
            parent,
            row,
            self._t("检查间隔（秒）"),
            "check_interval_seconds",
            self._t("默认 1 秒；每次都会重新判断策略"),
        )
        row += 1
        self._entry(
            parent,
            row,
            self._t("同一 IP 地区缓存（秒）"),
            "cache_ttl_seconds",
            self._t("默认 600 秒；当前出口 IP 本身不会缓存"),
        )
        row += 1
        self._entry(parent, row, self._t("请求超时（秒）"), "request_timeout_seconds")
        row += 1
        self._entry(
            parent,
            row,
            self._t("允许国家/地区"),
            "allowed_country_codes",
            self._t("例如：US, CA；留空表示不启用白名单"),
        )
        row += 1
        self._entry(
            parent,
            row,
            self._t("禁止国家/地区"),
            "blocked_country_codes",
            self._t("默认：CN, CU, HK, IR, KP, MO, RU, SY"),
        )
        row += 1
        self._text(
            parent,
            row,
            self._t("IP/CIDR 黑名单"),
            "blocked_ip_networks",
            5,
            self._t("每行一个，例如：203.0.113.0/24"),
        )
        row += 1
        self._text(
            parent,
            row,
            self._t("Kiro 进程名"),
            "process_names",
            4,
            self._t("每行一个，按名称精确匹配；含 / 或 * 的按可执行文件完整路径通配匹配"),
        )
        row += 1
        ttk.Checkbutton(
            parent,
            text=self._t("查询源全部失败时也终止 Kiro（故障关闭，可能因断网误杀）"),
            variable=self.vars["fail_closed"],
        ).grid(row=row, column=0, columnspan=2, sticky="w", pady=(10, 0))

    def _build_startup_tab(self, parent: ttk.Frame) -> None:
        ttk.Label(
            parent,
            text=self._t("监控开关与开机启动互相独立：可以手动运行并监控，也可以设置为登录系统后自动驻留。"),
            wraplength=780,
        ).pack(anchor="w", pady=(0, 12))

        language_frame = ttk.LabelFrame(parent, text=self._t("语言"), padding=12)
        language_frame.pack(fill="x", pady=(0, 12))
        ttk.Radiobutton(
            language_frame,
            text=self._t("系统默认"),
            value="auto",
            variable=self.vars["language"],
        ).pack(side="left")
        ttk.Radiobutton(
            language_frame,
            text="中文",
            value="zh-CN",
            variable=self.vars["language"],
        ).pack(side="left", padx=(14, 0))
        ttk.Radiobutton(
            language_frame,
            text="English",
            value="en",
            variable=self.vars["language"],
        ).pack(side="left", padx=(14, 0))
        ttk.Label(
            language_frame,
            text=self._t("保存后重新打开窗口和托盘菜单即可应用语言。"),
            style="Hint.TLabel",
        ).pack(side="left", padx=(18, 0))

        status_frame = ttk.LabelFrame(parent, text=self._t("用户级开机启动"), padding=12)
        status_frame.pack(fill="x", pady=(0, 12))
        ttk.Label(status_frame, textvariable=self.autostart_status).pack(anchor="w", pady=(0, 12))
        actions = ttk.Frame(status_frame)
        actions.pack(fill="x")
        ttk.Button(actions, text=self._t("开启开机启动"), style="Accent.TButton", command=self._install_autostart).pack(side="left")
        ttk.Button(actions, text=self._t("关闭开机启动"), command=self._remove_autostart).pack(
            side="left", padx=8
        )
        ttk.Label(
            status_frame,
            text=self._t(
                "安装版在安装时默认勾选“开机自动启动”，登录后静默驻留托盘；手动打开程序时显示本界面。源码模式会记录当前虚拟环境，便携版会记录当前可执行文件位置，移动程序后请重新开启一次。"
            ),
            wraplength=760,
            style="Hint.TLabel",
        ).pack(anchor="w", pady=(12, 0))

        update_frame = ttk.LabelFrame(parent, text=self._t("软件更新"), padding=12)
        update_frame.pack(fill="x")
        ttk.Checkbutton(
            update_frame,
            text=self._t("启动后自动检查 GitHub Releases；持续运行时每 30 分钟检查一次"),
            variable=self.vars["check_updates"],
        ).pack(anchor="w")
        ttk.Checkbutton(
            update_frame,
            text=self._t("发现新版本时自动下载、校验并安装，然后重启（仅打包版）"),
            variable=self.vars["auto_install_updates"],
        ).pack(anchor="w", pady=(6, 0))
        update_actions = ttk.Frame(update_frame)
        update_actions.pack(fill="x", pady=(10, 0))
        self.check_update_button = ttk.Button(
            update_actions,
            text=self._t("检查更新"),
            style="Accent.TButton",
            command=self._check_for_updates,
        )
        self.check_update_button.pack(side="left")
        self.install_update_button = ttk.Button(
            update_actions,
            text=self._t("立即更新"),
            command=self._install_update,
            state="disabled",
        )
        self.install_update_button.pack(side="left", padx=(8, 0))
        ttk.Label(
            update_actions,
            text=self._t("当前版本：v{version}", version=__version__),
        ).pack(side="left", padx=(12, 0))
        self.update_progress_value = tk.DoubleVar(value=0.0)
        self.update_progress = ttk.Progressbar(
            update_frame, orient="horizontal", mode="determinate", maximum=100.0,
            variable=self.update_progress_value,
        )
        self.update_progress_text = tk.StringVar(value="")
        self.update_progress_label = ttk.Label(update_frame, textvariable=self.update_progress_text, style="Muted.TLabel")
        ttk.Label(update_frame, textvariable=self.update_status, style="Muted.TLabel").pack(
            anchor="w", pady=(8, 0)
        )
        self._update_frame = update_frame
        self._available_release: ReleaseInfo | None = None
        self.installing_update = False

    def _show_update_progress(self, visible: bool) -> None:
        if visible:
            self.update_progress.pack(fill="x", pady=(8, 0))
            self.update_progress_label.pack(anchor="w", pady=(4, 0))
        else:
            self.update_progress.pack_forget()
            self.update_progress_label.pack_forget()

    def _check_for_updates(self) -> None:
        if self.checking_updates or self.installing_update:
            return
        self.checking_updates = True
        self.check_update_button.configure(state="disabled")
        self.install_update_button.configure(state="disabled")
        self.update_status.set(self._t("正在检查 GitHub Releases……"))

        def worker() -> None:
            release: ReleaseInfo | None = None
            error: Exception | None = None
            try:
                release = check_latest_release(__version__)
            except Exception as exc:
                error = exc
            try:
                self.root.after(0, lambda: self._finish_update_check(release, error))
            except (tk.TclError, RuntimeError):
                pass

        threading.Thread(target=worker, name="settings-update-check", daemon=True).start()

    def _finish_update_check(
        self,
        release: ReleaseInfo | None,
        error: Exception | None,
    ) -> None:
        self.checking_updates = False
        self.check_update_button.configure(state="normal")
        if error is not None:
            self.update_status.set(self._t("检查更新失败：{error}", error=error))
            return
        if release is None:
            self._available_release = None
            self.update_status.set(self._t("当前已是最新版本 v{version}。", version=__version__))
            return
        self._available_release = release
        if can_self_update():
            self.install_update_button.configure(
                state="normal", text=self._t("立即更新到 v{version}", version=release.version)
            )
            self.update_status.set(
                self._t("发现新版本 v{version}，点击“立即更新”下载并安装，完成后自动重启。", version=release.version)
            )
        else:
            self.install_update_button.configure(
                state="normal", text=self._t("打开下载页 v{version}", version=release.version)
            )
            self.update_status.set(
                self._t("发现新版本 v{version}。当前是源码运行或目录不可写，请从下载页手动更新。", version=release.version)
            )

    def _install_update(self) -> None:
        release = self._available_release
        if release is None or self.installing_update:
            return
        if not can_self_update():
            webbrowser.open(release.html_url)
            return
        self.installing_update = True
        self.check_update_button.configure(state="disabled")
        self.install_update_button.configure(state="disabled")
        self.update_progress.configure(mode="determinate")
        self.update_progress_value.set(0.0)
        self._show_update_progress(True)
        self.update_status.set(self._t("正在更新到 v{version}……", version=release.version))
        started = time.monotonic()
        last_ui = [0.0]

        def post(callback) -> None:
            try:
                self.root.after(0, callback)
            except (tk.TclError, RuntimeError):
                pass

        installer = uses_installer()

        def on_stage(stage: str) -> None:
            texts = {
                "download": self._t("正在下载安装包……"),
                "verify": self._t("正在校验 SHA-256……"),
                "install": self._t("正在静默安装新版本，完成后自动重启……")
                if installer
                else self._t("正在替换程序文件……"),
            }

            def apply() -> None:
                if stage in {"verify", "install"}:
                    self.update_progress.configure(mode="indeterminate")
                    self.update_progress.start(12)
                self.update_progress_text.set(texts.get(stage, stage))

            post(apply)

        def on_bytes(received: int, total: int) -> None:
            now = time.monotonic()
            if now - last_ui[0] < 0.1 and (total <= 0 or received < total):
                return
            last_ui[0] = now
            speed = received / max(0.001, now - started)
            mb = 1024 * 1024
            if total > 0:
                percent = min(100.0, received * 100.0 / total)
                remaining = max(0.0, (total - received) / speed) if speed > 0 else 0.0
                text = self._t(
                    "下载中 {percent:.0f}%：{done:.1f} / {total:.1f} MB，{speed:.1f} MB/s，剩余约 {eta:.0f} 秒",
                    percent=percent, done=received / mb, total=total / mb, speed=speed / mb, eta=remaining,
                )
            else:
                percent = -1.0
                text = self._t("下载中：{done:.1f} MB，{speed:.1f} MB/s", done=received / mb, speed=speed / mb)

            def apply() -> None:
                if percent >= 0:
                    self.update_progress.configure(mode="determinate")
                    self.update_progress_value.set(percent)
                self.update_progress_text.set(text)

            post(apply)

        def worker() -> None:
            error: Exception | None = None
            try:
                install_release(release, __version__, progress=on_stage, on_bytes=on_bytes)
            except Exception as exc:
                error = exc
            post(lambda: self._finish_install(release, error))

        threading.Thread(target=worker, name="settings-update-install", daemon=True).start()

    def _finish_install(self, release: ReleaseInfo, error: Exception | None) -> None:
        self.update_progress.stop()
        self.update_progress.configure(mode="determinate")
        if error is not None:
            self.installing_update = False
            self.update_progress_value.set(0.0)
            self._show_update_progress(False)
            self.check_update_button.configure(state="normal")
            self.install_update_button.configure(state="normal")
            self.update_status.set(self._t("更新失败：{error}。可重试或打开下载页手动更新。", error=error))
            return
        self.update_progress_value.set(100.0)
        done = (
            self._t("安装程序已在后台静默升级到 v{version}，完成后自动重启……", version=release.version)
            if uses_installer()
            else self._t("已安装 v{version}，正在重启……", version=release.version)
        )
        self.update_progress_text.set(done)
        self.update_status.set(done)
        # The tray process restarts into the new build when it sees this code.
        self.root.after(800, lambda: self._exit_for_update())

    def start_update_from_tray(self) -> None:
        """Opened by the tray to install an update: show the update tab, check, then install."""
        try:
            self._show_page("startup")
        except (AttributeError, tk.TclError):
            pass
        self.update_status.set(self._t("正在检查 GitHub Releases……"))
        self.check_update_button.configure(state="disabled")
        self.installing_update = True

        def worker() -> None:
            release: ReleaseInfo | None = None
            error: Exception | None = None
            try:
                release = check_latest_release(__version__)
            except Exception as exc:
                error = exc

            def apply() -> None:
                self.installing_update = False
                self._finish_update_check(release, error)
                if release is not None and can_self_update():
                    self._install_update()

            try:
                self.root.after(0, apply)
            except (tk.TclError, RuntimeError):
                pass

        threading.Thread(target=worker, name="settings-tray-update", daemon=True).start()

    def _on_close_request(self) -> None:
        if self.installing_update:
            messagebox.showinfo(
                self._t("正在更新"),
                self._t("正在下载并安装新版本，请等待完成，完成后会自动重启。"),
                parent=self.root,
            )
            return
        self.root.destroy()

    def _exit_for_update(self) -> None:
        self.exit_code = SETTINGS_EXIT_RESTART_FOR_UPDATE
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def _build_advanced_tab(self, parent: ttk.Frame) -> None:
        parent.columnconfigure(1, weight=1)
        network_frame = ttk.LabelFrame(parent, text=self._t("本机公网 IP 检测方式"), padding=8)
        network_frame.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 10))
        ttk.Radiobutton(
            network_frame,
            text=self._t("自动选择（推荐；系统代理启用时走代理，否则走直连/TUN 路由）"),
            value="auto",
            variable=self.vars["ip_query_network_mode"],
        ).pack(anchor="w")
        ttk.Radiobutton(
            network_frame,
            text=self._t("始终本机直连（绕过 HTTP_PROXY、HTTPS_PROXY 和系统 HTTP 代理）"),
            value="direct",
            variable=self.vars["ip_query_network_mode"],
        ).pack(anchor="w")
        ttk.Radiobutton(
            network_frame,
            text=self._t("系统代理出口（检测代理线路对外显示的 IP）"),
            value="system_proxy",
            variable=self.vars["ip_query_network_mode"],
        ).pack(anchor="w")
        ttk.Checkbutton(
            parent,
            text=self._t("检测 Claude / Anthropic 实际访问路径（推荐开启）"),
            variable=self.vars["claude_route_checks_enabled"],
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 8))
        ttk.Label(
            parent,
            text=self._t("程序以实际启用且可连接的系统代理或活动 TUN/VPN 为准；仅运行工具或监听端口不算启用。"),
            wraplength=780,
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(0, 12))
        self._text(
            parent,
            3,
            self._t("代理工具进程名"),
            "clash_process_names",
            5,
            self._t("用于辅助显示；未知工具只要系统代理/TUN 已启用也可识别"),
        )
        self._text(
            parent,
            4,
            self._t("常用监听端口"),
            "clash_proxy_ports",
            3,
            self._t("用于诊断和查找 STUN 的 SOCKS5 端口；不作为代理已启用的依据"),
        )
        self._text(
            parent,
            5,
            self._t("公网 IP 查询源"),
            "providers",
            7,
            self._t("每行一个；Cloudflare trace 和 HTTPS JSON API 均支持"),
        )
        self._text(
            parent,
            6,
            self._t("GeoIP 补充源"),
            "geo_providers",
            5,
            self._t("每行一个，必须包含 {ip} 占位符", ip="{ip}"),
        )
        self._build_geo_lookup_frame(parent, 7)
        self._build_stun_frame(parent, 8)

    def _build_stun_frame(self, parent: ttk.Frame, row: int) -> None:
        frame = ttk.LabelFrame(parent, text=self._t("STUN 出口检测"), padding=8)
        frame.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        frame.columnconfigure(1, weight=1)
        modes = ttk.Frame(frame)
        modes.grid(row=0, column=0, columnspan=2, sticky="w")
        for value, label in (
            ("fallback", "备用（推荐）：网页查询源全部失败时，用 STUN 出口 + GeoIP 库判断地区，避免误判为无法确认"),
            ("always", "参与判断：每次都查，STUN 出口不合规也会终止 Kiro"),
            ("off", "关闭：只在「检测结果」页显示，不参与判断"),
        ):
            ttk.Radiobutton(modes, text=self._t(label), value=value, variable=self.vars["stun_mode"]).pack(anchor="w")
        ttk.Label(
            frame,
            text=self._t(
                "与原有检查共用同一套代理检测（上方“代理工具进程名”“常用监听端口”和“要求系统代理或 TUN/VPN 已实际启用”）：系统代理启用时经代理的 SOCKS5 UDP 转发，否则直接发送 UDP（TUN 规则仍生效）。关闭时“检测结果”页仍会显示 STUN 结果，仅供诊断。"
            ),
            wraplength=760,
            style="Hint.TLabel",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 4))
        self._text(
            frame,
            2,
            self._t("STUN 服务器"),
            "stun_servers",
            3,
            self._t("每行一个，格式 host:port（默认端口 3478）"),
        )
        ttk.Label(frame, text=self._t("生效的服务器")).grid(
            row=3, column=0, sticky="nw", padx=(0, 12), pady=6
        )
        box = ttk.Frame(frame)
        box.grid(row=3, column=1, sticky="ew", pady=6)
        box.columnconfigure(0, weight=1)
        self.stun_listbox = tk.Listbox(
            box, selectmode="multiple", height=4, exportselection=False, activestyle="none"
        )
        self.stun_listbox.grid(row=0, column=0, sticky="ew")
        ttk.Label(
            box,
            text=self._t("点击选中或取消；可同时选中多个，每个都会单独检测"),
            style="Hint.TLabel",
        ).grid(row=1, column=0, sticky="w", pady=(2, 0))
        self._entry(
            frame,
            4,
            self._t("SOCKS5 代理（可选）"),
            "stun_socks_proxy",
            self._t(
                "留空时自动选择：依次尝试系统代理端口和检测到的代理工具在“常用监听端口”上的端口，使用第一个支持 SOCKS5 UDP 的端口"
            ),
        )
        servers_text = self.text_fields["stun_servers"]
        servers_text.bind("<KeyRelease>", lambda _event: self._sync_stun_listbox())
        servers_text.bind("<FocusOut>", lambda _event: self._sync_stun_listbox())

    def _selected_stun_servers(self) -> list[str]:
        return [self.stun_listbox.get(index) for index in self.stun_listbox.curselection()]

    def _sync_stun_listbox(self, selected: list[str] | None = None) -> None:
        """Rebuild the active-server list from the text box, keeping selections."""
        servers: list[str] = []
        for item in _split_values(self.text_fields["stun_servers"].get("1.0", "end")):
            try:
                name = normalize_stun_server(item)
            except ValueError:
                continue  # Reported when saving.
            if name not in servers:
                servers.append(name)
        wanted = set(self._selected_stun_servers() if selected is None else selected)
        if list(self.stun_listbox.get(0, "end")) != servers:
            self.stun_listbox.delete(0, "end")
            for name in servers:
                self.stun_listbox.insert("end", name)
        self.stun_listbox.selection_clear(0, "end")
        for index, name in enumerate(servers):
            if name in wanted:
                self.stun_listbox.selection_set(index)

    def _build_geo_lookup_frame(self, parent: ttk.Frame, row: int) -> None:
        frame = ttk.LabelFrame(parent, text=self._t("国家/地区判断方式"), padding=8)
        frame.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        frame.columnconfigure(1, weight=1)
        ttk.Radiobutton(
            frame,
            text=self._t("本地 GeoIP 数据库优先（推荐；本地库缺失或未命中时回退到 GeoIP 补充源）"),
            value="local",
            variable=self.vars["geo_lookup_mode"],
        ).grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Radiobutton(
            frame,
            text=self._t("仅在线接口（使用上方 GeoIP 补充源）"),
            value="api",
            variable=self.vars["geo_lookup_mode"],
        ).grid(row=1, column=0, columnspan=3, sticky="w")
        ttk.Label(frame, text=self._t("本地数据库文件")).grid(
            row=2, column=0, sticky="w", padx=(0, 12), pady=(8, 0)
        )
        ttk.Entry(frame, textvariable=self.vars["geoip_db_path"]).grid(
            row=2, column=1, sticky="ew", pady=(8, 0)
        )
        ttk.Button(frame, text=self._t("选择文件…"), command=self._choose_geoip_db).grid(
            row=2, column=2, sticky="e", padx=(8, 0), pady=(8, 0)
        )
        actions = ttk.Frame(frame)
        actions.grid(row=3, column=1, columnspan=2, sticky="w", pady=(6, 0))
        ttk.Button(actions, text=self._t("还原默认位置"), command=self._reset_geoip_db_path).pack(side="left")
        ttk.Button(actions, text=self._t("立即更新本地库"), command=self._update_geoip_db).pack(
            side="left", padx=(8, 0)
        )
        ttk.Label(
            frame,
            text=self._t(
                "留空即使用默认位置：{path}。默认文件为 Loyalsoldier/geoip 的 Country-without-asn.mmdb，自动下载并按下方计划更新（默认每 2 天）；也可选择 Clash/mihomo 的 Country.mmdb 等 GeoLite2 兼容文件（自定义文件不会自动更新）",
                path=self.geo_lookup.local_db.managed_path,
            ),
            wraplength=760,
            style="Hint.TLabel",
        ).grid(row=4, column=0, columnspan=3, sticky="w", pady=(6, 0))
        ttk.Label(frame, textvariable=self.geoip_status, style="Muted.TLabel", wraplength=760).grid(
            row=5, column=0, columnspan=3, sticky="w", pady=(6, 0)
        )
        self.vars["geoip_db_path"].trace_add("write", lambda *_: self._refresh_geoip_status())
        self._build_geoip_schedule(frame, 6)

    def _build_geoip_schedule(self, frame: ttk.Frame, row: int) -> None:
        ttk.Label(frame, text=self._t("自动更新计划")).grid(
            row=row, column=0, sticky="nw", padx=(0, 12), pady=(10, 0)
        )
        box = ttk.Frame(frame)
        box.grid(row=row, column=1, columnspan=2, sticky="w", pady=(10, 0))
        mode = self.vars["geoip_update_mode"]

        ttk.Radiobutton(box, text=self._t("按间隔"), value="interval", variable=mode).grid(row=0, column=0, sticky="w")
        ttk.Label(box, text=self._t("每")).grid(row=0, column=1, sticky="e", padx=(8, 4))
        self.geoip_interval_entry = ttk.Spinbox(
            box, from_=1, to=8760, width=7, textvariable=self.vars["geoip_update_interval_hours"]
        )
        self.geoip_interval_entry.grid(row=0, column=2, sticky="w")
        ttk.Label(box, text=self._t("小时（48 = 2 天，168 = 7 天）")).grid(row=0, column=3, columnspan=3, sticky="w", padx=(4, 0))

        ttk.Radiobutton(box, text=self._t("每周"), value="weekly", variable=mode).grid(row=1, column=0, sticky="w", pady=(4, 0))
        ttk.Radiobutton(box, text=self._t("每月"), value="monthly", variable=mode).grid(row=2, column=0, sticky="w", pady=(4, 0))
        self.geoip_week_combo = ttk.Combobox(
            box,
            width=8,
            state="readonly",
            values=[self._t(label) for label in WEEK_OF_MONTH_LABELS],
            textvariable=self.vars["geoip_update_week_of_month"],
        )
        self.geoip_week_combo.grid(row=2, column=1, sticky="w", padx=(8, 4), pady=(4, 0))
        self.geoip_weekday_combo = ttk.Combobox(
            box,
            width=6,
            state="readonly",
            values=[self._t(label) for label in WEEKDAY_LABELS],
            textvariable=self.vars["geoip_update_weekday"],
        )
        self.geoip_weekday_combo.grid(row=1, column=2, rowspan=2, sticky="w", pady=(4, 0))
        ttk.Label(box, text=self._t("时间")).grid(row=1, column=3, rowspan=2, sticky="e", padx=(8, 4))
        self.geoip_time_entry = ttk.Entry(box, width=7, textvariable=self.vars["geoip_update_time"])
        self.geoip_time_entry.grid(row=1, column=4, rowspan=2, sticky="w")
        ttk.Label(box, text=self._t("（HH:MM，本机时间）")).grid(row=1, column=5, rowspan=2, sticky="w", padx=(4, 0))

        self.geoip_schedule_status = tk.StringVar()
        ttk.Label(frame, textvariable=self.geoip_schedule_status, style="Muted.TLabel", wraplength=760).grid(
            row=row + 1, column=0, columnspan=3, sticky="w", pady=(6, 0)
        )
        for key in (
            "geoip_update_mode",
            "geoip_update_interval_hours",
            "geoip_update_time",
            "geoip_update_weekday",
            "geoip_update_week_of_month",
        ):
            self.vars[key].trace_add("write", lambda *_: self._refresh_geoip_schedule())

    def _form_geoip_schedule(self) -> GeoUpdateSchedule:
        return GeoUpdateSchedule(
            mode=str(self.vars["geoip_update_mode"].get() or "interval"),
            interval_hours=int(str(self.vars["geoip_update_interval_hours"].get()).strip()),
            time=str(self.vars["geoip_update_time"].get()),
            weekday=_choice_index(self.vars["geoip_update_weekday"].get(), WEEKDAY_LABELS, self._t),
            week_of_month=_choice_index(self.vars["geoip_update_week_of_month"].get(), WEEK_OF_MONTH_LABELS, self._t),
        )

    def _refresh_geoip_schedule(self) -> None:
        if not hasattr(self, "geoip_schedule_status"):
            return
        mode = str(self.vars["geoip_update_mode"].get() or "interval")
        self.geoip_interval_entry.configure(state="normal" if mode == "interval" else "disabled")
        self.geoip_weekday_combo.configure(state="disabled" if mode == "interval" else "readonly")
        self.geoip_time_entry.configure(state="disabled" if mode == "interval" else "normal")
        self.geoip_week_combo.configure(state="readonly" if mode == "monthly" else "disabled")
        try:
            schedule = self._form_geoip_schedule()
        except (TypeError, ValueError) as exc:
            self.geoip_schedule_status.set(self._t("更新计划无效：{error}", error=exc))
            return
        now = datetime.now()
        file_time = None
        path = self.geo_lookup.local_db.managed_path
        try:
            file_time = datetime.fromtimestamp(path.stat().st_mtime)
        except OSError:
            pass
        if file_time is None:
            upcoming = self._t("文件不存在，下次检查时立即下载")
        elif schedule.is_due(file_time.timestamp()):
            upcoming = self._t("已到期，下次检查时更新")
        else:
            upcoming = schedule.next_due(now, file_time).strftime("%Y-%m-%d %H:%M")
        self.geoip_schedule_status.set(
            self._t(
                "更新计划：{plan}；下次更新：{next}（仅对默认位置的文件生效）",
                plan=schedule.describe(self._t),
                next=upcoming,
            )
        )

    def _geoip_status_text(self, custom_path: str) -> str:
        status = self.geo_lookup.local_db.status(custom_path)
        location = self._t("默认位置") if status.managed else self._t("自定义文件")
        if status.updating:
            text = self._t("本地库：正在下载……")
        elif status.available:
            built = datetime.fromtimestamp(status.build_epoch).strftime("%Y-%m-%d") if status.build_epoch else "?"
            text = self._t(
                "本地库（{location}）：可用，数据日期 {date}；{path}",
                location=location,
                date=built,
                path=status.path,
            )
        else:
            text = self._t("本地库（{location}）：不可用（{path}）", location=location, path=status.path)
        if status.managed and status.last_error:
            text += "；" + self._t("上次更新失败：{error}", error=status.last_error)
        return text

    def _refresh_geoip_status(self) -> None:
        self.geoip_status.set(self._geoip_status_text(str(self.vars["geoip_db_path"].get())))

    def _choose_geoip_db(self) -> None:
        current = str(self.vars["geoip_db_path"].get()).strip()
        initial = Path(current).parent if current else self.geo_lookup.local_db.data_dir
        selected = filedialog.askopenfilename(
            parent=self.root,
            title=self._t("选择 GeoIP 数据库文件"),
            initialdir=str(initial) if initial.is_dir() else None,
            filetypes=[(self._t("MaxMind 数据库"), "*.mmdb"), (self._t("所有文件"), "*.*")],
        )
        if not selected:
            return
        try:
            validate_database(Path(selected))
        except Exception as exc:
            messagebox.showerror(
                self._t("无效的 GeoIP 数据库"),
                self._t("无法使用该文件：{error}", error=exc),
                parent=self.root,
            )
            return
        self.vars["geoip_db_path"].set(str(Path(selected)))
        self.status.set(self._t("已选择自定义 GeoIP 文件；点击保存后生效。"))

    def _reset_geoip_db_path(self) -> None:
        self.vars["geoip_db_path"].set("")
        self.status.set(self._t("已还原为默认 GeoIP 文件位置；点击保存后生效。"))

    def _update_geoip_db(self) -> None:
        if self.updating_geoip:
            return
        if str(self.vars["geoip_db_path"].get()).strip():
            messagebox.showinfo(
                self._t("立即更新本地库"),
                self._t("已填写自定义路径，程序不会覆盖该文件。请清空路径以使用自动下载的数据库。"),
                parent=self.root,
            )
            return
        self.updating_geoip = True
        self.geoip_status.set(self._t("本地库：正在下载……"))

        def worker() -> None:
            error: Exception | None = None
            try:
                self.geo_lookup.local_db.update()
            except Exception as exc:
                error = exc
            try:
                self.root.after(0, lambda: self._finish_geoip_update(error))
            except (tk.TclError, RuntimeError):
                pass

        threading.Thread(target=worker, name="settings-geoip-update", daemon=True).start()

    def _finish_geoip_update(self, error: Exception | None) -> None:
        self.updating_geoip = False
        self._refresh_geoip_status()
        if error is not None:
            messagebox.showerror(self._t("本地库更新失败"), str(error), parent=self.root)

    def _build_results_tab(self, parent: ttk.Frame) -> None:
        ttk.Label(
            parent,
            text=self._t(
                "这里显示本机访问每个查询域名时，对方看到的本机公网出口 IP（不是网站服务器 IP）。切换线路后点击检测，或等待后台下一个检查周期。"
            ),
            wraplength=800,
        ).pack(anchor="w")
        actions = ttk.Frame(parent)
        actions.pack(fill="x", pady=(10, 8))
        ttk.Button(
            actions,
            text=self._t("检测当前出口（不终止进程）"),
            style="Accent.TButton",
            command=self._test_ip,
        ).pack(side="left")
        ttk.Label(actions, textvariable=self.last_checked).pack(side="right")
        ttk.Label(
            parent, textvariable=self.proxy_status, style="Muted.TLabel", wraplength=800
        ).pack(anchor="w", pady=(0, 4))
        ttk.Label(
            parent, textvariable=self.geoip_result_status, style="Muted.TLabel", wraplength=800
        ).pack(anchor="w", pady=(0, 8))

        columns = ("source", "method", "ip", "source_country", "geo_country", "geo_source", "state")
        self.result_tree = ttk.Treeview(parent, columns=columns, show="headings", height=12)
        headings = {
            "source": self._t("查询路径"),
            "method": self._t("获取方式"),
            "ip": self._t("本机公网出口 IP"),
            "source_country": self._t("查询源地区"),
            "geo_country": self._t("GeoIP 地区"),
            "geo_source": self._t("GeoIP 来源"),
            "state": self._t("策略结果"),
        }
        widths = {
            "source": 150,
            "method": 150,
            "ip": 120,
            "source_country": 96,
            "geo_country": 96,
            "geo_source": 170,
            "state": 150,
        }
        for column in columns:
            self.result_tree.heading(column, text=headings[column])
            self.result_tree.column(
                column,
                width=widths[column],
                minwidth=60,
                stretch=column in {"source", "geo_source"},
            )
        scrollbar = ttk.Scrollbar(parent, orient="vertical", command=self.result_tree.yview)
        self.result_tree.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.result_tree.pack(fill="both", expand=True)

    def _entry(
        self,
        parent: ttk.Frame,
        row: int,
        label: str,
        key: str,
        hint: str = "",
    ) -> None:
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="nw", padx=(0, 12), pady=6)
        frame = ttk.Frame(parent)
        frame.grid(row=row, column=1, sticky="ew", pady=6)
        frame.columnconfigure(0, weight=1)
        ttk.Entry(frame, textvariable=self.vars[key]).grid(row=0, column=0, sticky="ew")
        if hint:
            ttk.Label(frame, text=hint, style="Hint.TLabel").grid(row=1, column=0, sticky="w", pady=(2, 0))

    def _text(
        self,
        parent: ttk.Frame,
        row: int,
        label: str,
        key: str,
        height: int,
        hint: str,
    ) -> None:
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="nw", padx=(0, 12), pady=6)
        frame = ttk.Frame(parent)
        frame.grid(row=row, column=1, sticky="nsew", pady=6)
        frame.columnconfigure(0, weight=1)
        text = tk.Text(frame, height=height, wrap="none", undo=True)
        text.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=text.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        text.configure(yscrollcommand=scrollbar.set)
        ttk.Label(frame, text=hint, style="Hint.TLabel").grid(row=1, column=0, sticky="w", pady=(2, 0))
        self.text_fields[key] = text

    def _load_into_form(self, config: GuardConfig) -> None:
        values = asdict(config)
        for key, variable in self.vars.items():
            value = values[key]
            if isinstance(variable, tk.BooleanVar):
                variable.set(bool(value))
            elif isinstance(value, list):
                variable.set(", ".join(value))
            elif key == "geoip_update_weekday":
                variable.set(self._t(WEEKDAY_LABELS[int(value) - 1]))
            elif key == "geoip_update_week_of_month":
                variable.set(self._t(WEEK_OF_MONTH_LABELS[int(value) - 1]))
            else:
                variable.set(str(value))
        for key, text in self.text_fields.items():
            text.delete("1.0", "end")
            text.insert("1.0", "\n".join(str(value) for value in values[key]))
        self._sync_stun_listbox(list(values["stun_active_servers"]))
        self._refresh_geoip_schedule()

    def _form_values(self) -> dict[str, object]:
        values = {key: variable.get() for key, variable in self.vars.items()}
        values.update({key: text.get("1.0", "end").strip() for key, text in self.text_fields.items()})
        self._sync_stun_listbox()
        values["stun_active_servers"] = "\n".join(self._selected_stun_servers())
        return values

    def _read_config(self) -> GuardConfig:
        return config_from_form(self._form_values())

    def _save(self, close: bool) -> None:
        try:
            config = self._read_config()
            save_config(self.config_path, config)
        except (OSError, ValueError) as exc:
            messagebox.showerror(self._t("无法保存配置"), str(exc), parent=self.root)
            self.status.set(self._t("保存失败：{error}", error=exc))
            return
        self.status.set(self._t("配置已保存，后台守卫将自动重新加载。"))
        if close:
            self.root.destroy()

    def _reset_defaults(self) -> None:
        if messagebox.askyesno(
            self._t("恢复默认值"),
            self._t("确定把窗口中的内容恢复为默认值吗？尚未点击保存。"),
            parent=self.root,
        ):
            self._load_into_form(GuardConfig().normalized())
            self.status.set(self._t("已恢复默认值；点击保存后才会生效。"))

    def _test_ip(self) -> None:
        if self.testing:
            return
        try:
            config = self._read_config()
        except ValueError as exc:
            messagebox.showerror(self._t("配置有误"), str(exc), parent=self.root)
            return
        self.testing = True
        self.status.set(self._t("正在查询各路径看到的本机公网出口 IP……本次测试不会终止进程。"))
        self.last_checked.set(self._t("检测中……"))

        def worker() -> None:
            rows: list[tuple[tuple[str, ...], str]] = []
            if config.geo_lookup_mode == "local":
                geoip_summary = self._t(
                    "GeoIP：本地库优先；{status}",
                    status=self._geoip_status_text(config.geoip_db_path),
                )
            else:
                geoip_summary = self._t("GeoIP：仅在线接口")
            clash_status = ClashDetector().detect(config)
            configured_network_mode = config.ip_query_network_mode
            effective_network_mode = resolve_ip_query_network_mode(config, clash_status)
            config.ip_query_network_mode = effective_network_mode
            if effective_network_mode == "direct":
                network_summary = self._t("本机直连（绕过 HTTP(S) 系统代理；TUN 路由仍会生效）")
            else:
                proxies = get_system_proxies()
                proxy_types = sorted(key for key in proxies if key.lower() in {"http", "https", "all", "socks"})
                network_summary = self._t(
                    "系统代理出口；代理类型：{types}",
                    types=", ".join(proxy_types) if proxy_types else self._t("未发现代理配置"),
                )
            if configured_network_mode == "auto":
                network_summary = self._t("自动选择 → {summary}", summary=network_summary)
            requirement = self._t("必需") if config.clash_required else self._t("仅显示，不参与拦截")
            proxy_summary = self._t(
                "代理状态（{requirement}）：{reason}；IP 检测：{summary}",
                requirement=requirement,
                reason=clash_status.reason,
                summary=network_summary,
            )
            compliant_state = self._t("合规")
            blocked_state = self._t("不合规")
            unknown_state = self._t("无法确认")

            def state_of(info: IpInfo) -> str:
                policy = evaluate_policy(info, config)
                if not policy.compliant or (config.clash_required and clash_status.active is False):
                    return blocked_state
                if config.clash_required and clash_status.active is None:
                    return unknown_state
                return compliant_state

            counted: list[str] = []
            http_method = (
                self._t("HTTPS 直连")
                if effective_network_mode == "direct"
                else self._t("HTTPS 系统代理")
            )
            http_error: Exception | None = None
            self.geo_lookup.last_failed_providers = []
            try:
                for info in self.geo_lookup.lookup_all(config, force_refresh=True):
                    state = state_of(info)
                    counted.append(state)
                    rows.append((self._result_row(info, http_method, state), state))
            except Exception as exc:
                http_error = exc

            # STUN is always shown here for diagnosis. It counts in "always" mode, and in
            # "fallback" mode when every HTTPS provider failed (as in the background check).
            stun_counts = config.stun_mode == "always" or (config.stun_mode == "fallback" and http_error is not None)
            try:
                observations = self.geo_lookup.lookup_stun(
                    config, force_refresh=True, clash_status=clash_status
                )
            except Exception as exc:
                observations = (StunObservation("-", error=str(exc)),)
            for observation in observations:
                if observation.via:
                    method = self._t("STUN 经 SOCKS5 {via}", via=observation.via)
                    if observation.via_source:
                        method += self._t("（{source}）", source=observation.via_source)
                else:
                    method = self._t("STUN UDP 直连")
                if observation.ok and observation.info is not None:
                    state = state_of(observation.info)
                    tag = state
                    if not stun_counts:
                        state = self._t(
                            "{state}（备用）" if config.stun_mode == "fallback" else "{state}（仅显示）",
                            state=state,
                        )
                    rows.append((self._result_row(observation.info, method, state), tag))
                else:
                    tag = unknown_state
                    ip = observation.info.ip if observation.info is not None else "-"
                    values = (observation.server, method, ip, "-", "-", observation.error, self._t("失败"))
                    rows.append((values, tag))
                if stun_counts:
                    counted.append(tag)

            if http_error is not None and stun_counts and counted:
                message = self._t(
                    "网页查询源全部失败（{error}），已改用 STUN + GeoIP 判断：{count} 个路径，{failed} 个不合规，{unknown} 个无法确认。",
                    error=http_error,
                    count=len(counted),
                    failed=counted.count(blocked_state),
                    unknown=counted.count(unknown_state),
                )
            elif http_error is not None:
                message = self._t("测试失败：{error}", error=http_error)
            else:
                message = self._t(
                    "检测完成：{count} 个路径，{failed} 个不合规，{unknown} 个无法确认。",
                    count=len(counted),
                    failed=counted.count(blocked_state),
                    unknown=counted.count(unknown_state),
                )
                mismatched = sorted(
                    {
                        values[2]
                        for values, _ in rows
                        if values[3] != "-" and values[4] != "-" and values[3] != values[4]
                    }
                )
                if mismatched:
                    message += " " + self._t(
                        "以下 IP 的查询源地区与 GeoIP 地区不一致，策略以 GeoIP 为准：{ips}",
                        ips=", ".join(mismatched),
                    )
            failed_providers = list(getattr(self.geo_lookup, "last_failed_providers", []) or [])
            if failed_providers and http_error is None:
                message += " " + self._t(
                    "以下查询源这次没有响应（可能被代理规则拦截），可在「查询源」页删除：{hosts}",
                    hosts=", ".join(urlparse(p).netloc or p for p in failed_providers),
                )
            if not stun_counts and observations:
                message += " " + (
                    self._t("STUN 为备用检测：网页查询源全部失败时才参与判断。")
                    if config.stun_mode == "fallback"
                    else self._t("STUN 结果仅显示，未参与策略判断。")
                )
            try:
                self.root.after(
                    0, lambda: self._finish_test(message, rows, proxy_summary, geoip_summary)
                )
            except (tk.TclError, RuntimeError):
                pass

        threading.Thread(target=worker, name="settings-ip-test", daemon=True).start()

    def _result_row(self, info: IpInfo, method: str, state: str) -> tuple[str, ...]:
        """Columns: source, method, IP, source region, GeoIP region, GeoIP source, state."""
        source_url = info.source_provider or info.provider
        source = urlparse(source_url).netloc or source_url
        if info.geo_provider:
            source_country = info.source_country_code or "-"
            geo_country = info.country_code
            if info.geo_provider.startswith("local:"):
                geo_source = self._t("本地库 {name}", name=info.geo_provider[len("local:"):])
            else:
                geo_source = self._t(
                    "在线接口 {host}",
                    host=urlparse(info.geo_provider).netloc or info.geo_provider,
                )
        else:
            source_country = info.country_code
            geo_country = "-"
            geo_source = self._t("未获取（使用查询源地区）")
        return (source, method, info.ip, source_country, geo_country, geo_source, state)

    def _finish_test(
        self,
        message: str,
        rows: list[tuple[tuple[str, ...], str]],
        proxy_summary: str,
        geoip_summary: str = "",
    ) -> None:
        self.testing = False
        self._refresh_geoip_status()
        self.status.set(message)
        self.proxy_status.set(proxy_summary)
        self.geoip_result_status.set(geoip_summary)
        self.last_checked.set(
            self._t("最近检测：{time}", time=datetime.now().strftime("%H:%M:%S"))
        )
        for item in self.result_tree.get_children():
            self.result_tree.delete(item)
        for index, (values, tag) in enumerate(rows):
            self.result_tree.insert("", "end", values=values, tags=(tag, "odd" if index % 2 else "even"))
        self.result_tree.tag_configure("odd", background=COLORS["stripe"])
        self.result_tree.tag_configure(self._t("合规"), foreground=COLORS["success"])
        self.result_tree.tag_configure(self._t("不合规"), foreground=COLORS["danger"])
        self.result_tree.tag_configure(self._t("无法确认"), foreground=COLORS["warning"])
        compliant = [tag for _values, tag in rows]
        if compliant:
            if self._t("不合规") in compliant:
                self.header.set_status(self._t("检测：不合规"), COLORS["danger"])
            elif self._t("无法确认") in compliant:
                self.header.set_status(self._t("检测：无法确认"), COLORS["warning"])
            else:
                self.header.set_status(self._t("检测：全部合规"), COLORS["success"])


def run_settings(config_path: Path, install_update: bool = False, *, model_trace: bool = False) -> int:
    if not acquire_settings_window():
        # One settings window at a time: show the open one instead of a second copy.
        if not (features.MODEL_TRACE and model_trace and request_model_trace(config_path)):
            focus_window_titled(SETTINGS_WINDOW_TITLE_PREFIX)
        return SETTINGS_EXIT_ALREADY_OPEN
    root = tk.Tk()
    try:
        config = load_config(config_path)
    except ValueError as exc:
        root.withdraw()
        messagebox.showerror(translate("auto", "配置文件错误"), str(exc), parent=root)
        root.destroy()
        return 2
    window = SettingsWindow(root, config_path, config)
    if install_update:
        window.start_update_from_tray()
    elif features.MODEL_TRACE and model_trace:
        root.after_idle(window.show_model_trace)
    if features.MODEL_TRACE:
        root.after(500, window.watch_model_trace_requests)
    root.mainloop()
    return window.exit_code
