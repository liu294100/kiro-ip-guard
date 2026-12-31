r"""Take the README screenshots of the settings window, in English, from the demo environment.

    .venv\Scripts\python scripts\docs\capture_ui.py [--out docs\images] [--demo build\docs-demo]

Windows only (screen capture with Pillow's ImageGrab). Keep the window visible while it runs (~1 minute).

The app runs against demo_env.py's fake home folder / %APPDATA% / KSM data, so nothing of this machine
appears and nothing real is changed. IP lookups are replaced with documentation addresses
(198.51.100.0/24, 2001:db8::/32). Skill / MCP / project / path names and free-text boxes are pixelated.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import demo_env  # noqa: E402

parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
parser.add_argument("--out", type=Path, default=ROOT / "docs" / "images")
parser.add_argument("--demo", type=Path, default=demo_env.DEFAULT_TARGET)
args = parser.parse_args()
if sys.platform != "win32":
    raise SystemExit("capture_ui.py runs on Windows only")

# Copy the real GeoIP database before switching %APPDATA% to the demo folder.
real_app = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "KiroIPGuard"
DEMO = demo_env.build(args.demo, geoip_from=real_app)
HOME = DEMO["home"]
os.environ.update({"USERPROFILE": str(HOME), "HOME": str(HOME), "APPDATA": str(DEMO["appdata"]),
                   "LOCALAPPDATA": str(DEMO["localappdata"]), "KSM_DATA": str(DEMO["ksm"])})
os.environ.pop("CODEX_HOME", None)
if Path.home().resolve() != HOME.resolve():
    raise SystemExit("could not switch to the demo home folder; stopping so the real one is never touched")

import ctypes  # noqa: E402
import tkinter as tk  # noqa: E402

from PIL import Image, ImageGrab  # noqa: E402

from ip_guard.ai_pages import DiffDialog  # noqa: E402
from ip_guard.aitools import crossmigrate as cm  # noqa: E402
from ip_guard.aitools.service import Service  # noqa: E402
from ip_guard.core import IpInfo, StunObservation, default_config_dir, load_config, save_config  # noqa: E402
from ip_guard.settings import SettingsWindow  # noqa: E402

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:  # noqa: BLE001
    pass
OUT = args.out.resolve()
OUT.mkdir(parents=True, exist_ok=True)

# Change history: migrate one Claude skill globally and web-shop's CLAUDE.md, as a user would.
svc = Service(DEMO["ksm"])
projects = {p.name: p for p in svc.projects(refresh=True)}
picked = [c for c in cm.plan("claude", None, HOME, ["skill"]) if c.name == "code-review"]
svc._run(cm.changes_for(picked, None, HOME)[0], "Migrate 1 item(s) from Claude Code to Kiro", False)
web = Path(projects["web-shop"].root)
svc._run(cm.changes_for(cm.plan("claude", web, HOME, ["steering"]), web, HOME)[0],
         "Migrate 1 item(s) from Claude Code to Kiro", False)

cfg_path = default_config_dir() / "config.json"
cfg = load_config(cfg_path)
cfg.language = "en"
cfg.check_updates = False  # Capture the bundled ModelTrace bank without a network request.
save_config(cfg_path, cfg)
root = tk.Tk()
win = SettingsWindow(root, cfg_path, load_config(cfg_path))
root.geometry("1440x%d+20+10" % min(1000, root.winfo_screenheight() - 90))

LOCAL = "local:Country-without-asn.mmdb"


def fake_all(config, force_refresh=False):  # noqa: ANN001, ANN201
    rows = [("https://www.cloudflare.com/cdn-cgi/trace", "198.51.100.23"), ("https://cloudflare.com/cdn-cgi/trace", "198.51.100.23"),
            ("https://ipinfo.io/json", "198.51.100.23"), ("https://claude.ai/cdn-cgi/trace", "2001:db8:4a::23"),
            ("https://api.anthropic.com/cdn-cgi/trace", "2001:db8:4a::23")]
    return tuple(IpInfo(ip, "US", "United States", provider=f"{u} + {LOCAL}", source_provider=u, source_country_code="US",
                        geo_provider=LOCAL) for u, ip in rows)


def fake_stun(config, force_refresh=False, clash_status=None):  # noqa: ANN001, ANN201
    info = IpInfo("198.51.100.23", "US", "United States", provider=f"stun://stun.cloudflare.com:3478 + {LOCAL}",
                  source_provider="stun://stun.cloudflare.com:3478", geo_provider=LOCAL)
    return (StunObservation("stun.cloudflare.com:3478", "127.0.0.1:7890", info, via_source="system proxy"),)


win.geo_lookup.lookup_all = fake_all
win.geo_lookup.lookup_stun = fake_stun


# ------------------------------------------------------------------ capture helpers

def box(w: tk.Misc) -> tuple[int, int, int, int]:
    return w.winfo_rootx(), w.winfo_rooty(), w.winfo_rootx() + w.winfo_width(), w.winfo_rooty() + w.winfo_height()


def tree_cols(tree, cols):  # noqa: ANN001, ANN201
    """Screen boxes of the given columns over the visible rows (the header stays readable)."""
    boxes = []
    ox, oy = tree.winfo_rootx(), tree.winfo_rooty()
    for item in tree.get_children():
        for col in cols:
            b = tree.bbox(item, col)
            if b:
                x, y, w, h = b
                boxes.append((ox + x + 2, oy + y + 1, ox + x + w - 2, oy + y + h - 1))
    return boxes


def label_for(parent: tk.Misc, variable: tk.Variable) -> list[tuple[int, int, int, int]]:
    out = []
    for child in parent.winfo_children():
        try:
            if str(child.cget("textvariable")) == str(variable):
                out.append(box(child))
        except tk.TclError:
            pass
    return out


def mosaic(img: Image.Image, origin: tuple[int, int], boxes, block: int = 9) -> None:  # noqa: ANN001
    ox, oy = origin
    for x1, y1, x2, y2 in boxes:
        x1, y1, x2, y2 = max(0, x1 - ox), max(0, y1 - oy), min(img.width, x2 - ox), min(img.height, y2 - oy)
        if x2 - x1 < 4 or y2 - y1 < 4:
            continue
        region = img.crop((x1, y1, x2, y2))
        small = region.resize((max(1, (x2 - x1) // block), max(1, (y2 - y1) // block)), Image.BILINEAR)
        img.paste(small.resize(region.size, Image.NEAREST), (x1, y1))


def shot(name: str, widget: tk.Misc | None = None, masks=None) -> None:  # noqa: ANN001
    w = widget or root
    w.update()
    time.sleep(0.25)
    w.update()
    x, y = w.winfo_rootx(), w.winfo_rooty()
    img = ImageGrab.grab(bbox=(x, y, x + w.winfo_width(), y + w.winfo_height()), all_screens=True)
    if masks:
        mosaic(img, (x, y), masks())
    img.save(OUT / name)
    print("saved", OUT / name)


def page(key: str):  # noqa: ANN201
    return win.ai.pages[key]


def scroll_bottom(key: str) -> None:
    frame, _content = win._pages[key]
    for child in frame.winfo_children():
        canvas = getattr(child, "canvas", None)
        if canvas is not None:
            canvas.update_idletasks()
            canvas.yview_moveto(1.0)


# ------------------------------------------------------------------ the shots

steps: list[tuple[int, object]] = []


def step(delay: int, fn) -> None:  # noqa: ANN001
    steps.append((delay, fn))


def select_first(key: str) -> None:
    tree = page(key).tree
    tree.selection_set(tree.get_children()[:1])


def migrate_scan() -> None:
    p = page("ai_migrate")
    p.source_box.current(0)  # All (tools found on this computer)
    p._source_changed()
    p.scope_box.current(0)   # Global
    p._scan()


def open_diff() -> None:
    p = page("ai_migrate")
    diff = [c for c in p.cands if c.exists and not c.same and not c.info_only]
    if diff:
        p.tree.selection_set([diff[0].id])
        p._show_diff()


def diff_dialog() -> None:
    tops = [w for w in root.winfo_children() if isinstance(w, DiffDialog)]
    if not tops:
        print("no diff dialog")
        return
    top = tops[-1]
    top.geometry("980x560+150+160")
    top.update()
    body = top.winfo_children()[0].winfo_children()
    texts = [c for c in body if isinstance(c, tk.Text)]
    labels = [c for c in body if c.winfo_class() == "TLabel"][:1]
    shot("ai-migrate-diff.png", top, masks=lambda: [box(t) for t in texts + labels])
    top.destroy()


step(1500, lambda: win._show_page("policy"))
step(1200, lambda: shot("settings-policy.png"))
step(300, lambda: (win._show_page("results"), win._test_ip()))
step(3500, lambda: shot("settings-results.png"))
step(300, lambda: (win._show_page("providers"), scroll_bottom("providers")))
step(1200, lambda: shot("settings-providers-stun.png"))
step(300, lambda: win._show_page("startup"))
step(1200, lambda: shot("settings-startup.png"))
step(300, lambda: win._show_page("ai_overview"))
step(4000, lambda: shot("ai-overview.png", masks=lambda: tree_cols(page("ai_overview").tree, ["name", "root"])))
step(300, lambda: win.ai.open_project(projects["payments-api"].id))
step(4000, lambda: (select_first("ai_project"), shot("ai-project.png", masks=lambda: (
    tree_cols(page("ai_project").tree, ["name", "summary"]) + [box(page("ai_project").detail), box(page("ai_project").project_box)]))))
step(300, lambda: win._show_page("ai_problems"))
step(4000, lambda: shot("ai-problems.png", masks=lambda: tree_cols(page("ai_problems").tree, ["project", "message", "path"])))
step(300, lambda: win._show_page("ai_migrate"))
step(3500, migrate_scan)
step(4000, lambda: shot("ai-migrate.png", masks=lambda: (
    tree_cols(page("ai_migrate").tree, ["name", "target", "source"]) + [box(page("ai_migrate").notes)])))
step(300, open_diff)
step(3500, diff_dialog)
step(300, lambda: win._show_page("ai_hub"))
step(5000, lambda: shot("ai-mcp-hub.png", masks=lambda: (
    tree_cols(page("ai_hub").tree, ["name", "note", "command"]) + label_for(page("ai_hub").parent, page("ai_hub").info))))
if "tool_modeltrace" in win._pages:
    step(300, win.show_model_trace)
    step(2000, lambda: shot("tool-model-check.png"))
step(300, lambda: win._show_page("tool_feedback"))
step(500, lambda: shot("feedback.png"))
step(300, lambda: win._show_page("ai_history"))
step(3000, lambda: (select_first("ai_history"), page("ai_history")._detail(),
                    shot("ai-history.png", masks=lambda: [box(page("ai_history").detail)])))
step(300, root.destroy)

failures: list[str] = []


def run(i: int = 0) -> None:
    if i >= len(steps):
        return
    delay, fn = steps[i]

    def go() -> None:
        try:
            fn()  # type: ignore[operator]
        except Exception:  # noqa: BLE001
            failures.append(traceback.format_exc())
            traceback.print_exc()
        run(i + 1)

    root.after(delay, go)


run()
root.lift()
root.attributes("-topmost", True)
root.mainloop()
if failures:
    raise SystemExit("%d step(s) failed" % len(failures))
