from __future__ import annotations

import argparse
import logging
from pathlib import Path

from . import features
from .autostart import install_autostart, remove_autostart
from .core import GuardService, default_config_dir
from .i18n import translate
from .logs import DailyLogHandler
from .resources import acquire_single_instance, set_windows_app_id


def build_parser() -> argparse.ArgumentParser:
    text = lambda value: translate("auto", value)
    parser = argparse.ArgumentParser(description=text("按代理状态与公网 IP 地区策略守护 Kiro 进程"))
    parser.add_argument("--config", type=Path, help=text("自定义配置文件路径"))
    parser.add_argument("--once", action="store_true", help=text("检查一次、执行策略并退出"))
    parser.add_argument("--check-only", action="store_true", help=text("检查一次但不终止进程"))
    parser.add_argument("--settings", action="store_true", help=text("打开图形化设置窗口"))
    if features.MODEL_TRACE:
        parser.add_argument("--model-trace", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--install-update", action="store_true", help=text("打开设置窗口并显示进度安装最新版本"))
    parser.add_argument("--install-autostart", action="store_true", help=text("安装当前程序的用户级开机自启"))
    parser.add_argument("--remove-autostart", action="store_true", help=text("删除用户级开机自启"))
    parser.add_argument("--autostart", action="store_true", help=text("开机自启方式启动：只在系统托盘静默运行，不打开界面"))
    parser.add_argument("--after-update", action="store_true", help=argparse.SUPPRESS)
    return parser


def configure_logging(config_dir: Path) -> None:
    # Daily files, kept for 7 days and capped at 30 MB in total; legacy
    # kiro-ip-guard.log* files from older versions are removed automatically.
    handler = DailyLogHandler(config_dir)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    root = logging.getLogger("kiro_ip_guard")
    root.setLevel(logging.INFO)
    root.addHandler(handler)


def main() -> int:
    set_windows_app_id()
    args = build_parser().parse_args()
    config_path = args.config or (default_config_dir() / "config.json")
    configure_logging(config_path.parent)

    if args.install_autostart:
        destination = install_autostart(config_path)
        print(f"已安装开机自启: {destination}")
        return 0
    if args.remove_autostart:
        destination = remove_autostart()
        print(f"已删除开机自启: {destination}")
        return 0
    model_trace = features.MODEL_TRACE and args.model_trace
    if args.settings or args.install_update or model_trace:
        try:
            from .settings import run_settings
        except ImportError as exc:
            raise SystemExit(f"图形界面不可用，请确认 Python 包含 Tkinter：{exc}") from exc
        return run_settings(config_path, install_update=args.install_update, model_trace=model_trace)

    service = GuardService(config_path)
    if args.once or args.check_only:
        result = service.check_once(enforce=not args.check_only)
        print(result.message)
        return 0 if result.compliant is True else (2 if result.compliant is False else 3)

    # Started by hand (first launch after install, desktop / Start menu shortcut): show the menu window.
    # Started at login (--autostart) or after an update: stay silent in the tray.
    silent = args.autostart or args.after_update
    if not acquire_single_instance(wait_seconds=20.0 if args.after_update else 0.0):
        if silent:
            return 0  # the tray is already running
        try:
            from .settings import run_settings
        except ImportError as exc:
            raise SystemExit(f"图形界面不可用，请确认 Python 包含 Tkinter：{exc}") from exc
        return run_settings(config_path)

    try:
        from .tray import TrayApplication
    except ImportError as exc:
        raise SystemExit(f"托盘依赖缺失，请先执行 pip install -r requirements.txt：{exc}") from exc
    TrayApplication(service, show_settings=not silent).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
