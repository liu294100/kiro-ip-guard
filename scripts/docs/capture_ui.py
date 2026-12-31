r"""Take the README screenshots of the settings window, in English, from the demo environment.

    .venv\Scripts\python scripts\docs\capture_ui.py [--out docs\images] [--demo build\docs-demo]

Windows only (Pillow 11.2.1+). Use --ai-examples for migration, its diff, MCP Hub and history,
or --model-check for the offline ModelTrace report with simulated answers.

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
group = parser.add_mutually_exclusive_group()
group.add_argument("--ai-examples", action="store_true", help="Capture only migration, diff, MCP Hub and history")
group.add_argument("--model-check", action="store_true", help="Capture only the English ModelTrace report")
args = parser.parse_args()
if sys.platform != "win32":
    raise SystemExit("capture_ui.py runs on Windows only")

# Copy the real GeoIP database before switching %APPDATA% to the demo folder.
real_app = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "KiroIPGuard"
DEMO = demo_env.build(args.demo, geoip_from=None if args.ai_examples or args.model_check else real_app)
HOME = DEMO["home"]
os.environ.update({"USERPROFILE": str(HOME), "HOME": str(HOME), "APPDATA": str(DEMO["appdata"]),
                   "LOCALAPPDATA": str(DEMO["localappdata"]), "KSM_DATA": str(DEMO["ksm"])})
for key in ("CODEX_HOME", "COPILOT_HOME", "DSH_HOME", "XDG_CONFIG_HOME", "PI_CODING_AGENT_DIR"):
    os.environ.pop(key, None)
if Path.home().resolve() != HOME.resolve():
    raise SystemExit("could not switch to the demo home folder; stopping so the real one is never touched")

import ctypes  # noqa: E402
import tkinter as tk  # noqa: E402

from PIL import Image, ImageGrab  # noqa: E402

from unittest.mock import patch  # noqa: E402

from ip_guard.ai_pages import DiffDialog  # noqa: E402
from ip_guard.aitools.service import Service  # noqa: E402
from ip_guard.aitools.writer import preview  # noqa: E402
from ip_guard.core import IpInfo, StunObservation, default_config_dir, load_config, save_config  # noqa: E402
from ip_guard.settings import SettingsWindow  # noqa: E402

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:  # noqa: BLE001
    pass
OUT = args.out.resolve()
OUT.mkdir(parents=True, exist_ok=True)

class DemoService(Service):
    hub_view = staticmethod(demo_env.hub_view)
    history = staticmethod(demo_env.history)


svc = DemoService(DEMO["ksm"], home=HOME)
projects = {p.name: p for p in svc.projects(refresh=True)}
cfg_path = default_config_dir() / "config.json"
cfg = load_config(cfg_path)
cfg.language = "en"
cfg.check_updates = False  # Capture the bundled ModelTrace bank without a network request.
save_config(cfg_path, cfg)
root = tk.Tk()
with patch("ip_guard.settings.is_autostart_installed", return_value=True):
    win = SettingsWindow(root, cfg_path, load_config(cfg_path))
if win.ai is None:
    raise RuntimeError("AI configuration pages are unavailable")
win.ai._svc = svc
root.geometry("1440x%d+20+10" % min(1000, root.winfo_screenheight() - 75))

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


def mosaic(img: Image.Image, origin: tuple[int, int], boxes, block: int = 9) -> None:  # noqa: ANN001
    ox, oy = origin
    for x1, y1, x2, y2 in boxes:
        x1, y1, x2, y2 = max(0, x1 - ox), max(0, y1 - oy), min(img.width, x2 - ox), min(img.height, y2 - oy)
        if x2 - x1 < 4 or y2 - y1 < 4:
            continue
        region = img.crop((x1, y1, x2, y2))
        small = region.resize((max(1, (x2 - x1) // block), max(1, (y2 - y1) // block)), Image.BILINEAR)
        img.paste(small.resize(region.size, Image.NEAREST), (x1, y1))


def wait_for(ready, description: str, timeout: float = 12.0) -> None:  # noqa: ANN001
    deadline = time.monotonic() + timeout
    while not ready():
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Not ready: {description}")
        root.update()
        time.sleep(0.03)
    root.update_idletasks()


def shot(name: str, widget: tk.Misc | None = None, masks=None) -> None:  # noqa: ANN001
    w = widget or root
    wait_for(lambda: w.winfo_ismapped() and w.winfo_width() >= 560 and w.winfo_height() >= 360, name)
    w.update()
    # Windows can override the initial geometry. Window DCs clip pixels outside the screen.
    if w.winfo_rooty() + w.winfo_height() > w.winfo_screenheight() or w.winfo_rootx() + w.winfo_width() > w.winfo_screenwidth():
        w.geometry("+18+4")
        w.update()
    img = ImageGrab.grab(window=w.winfo_id())
    if (img.size != (w.winfo_width(), w.winfo_height()) or img.getbbox() != (0, 0, *img.size)
            or img.getcolors(64) is not None):
        raise RuntimeError(f"Refusing to save empty or incomplete window: {name} {img.size}")
    if masks:
        mosaic(img, (w.winfo_rootx(), w.winfo_rooty()), masks())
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


def demo_text(value: str) -> str:
    text = value.replace(str(HOME), "~").replace(HOME.as_posix(), "~")
    if str(HOME.parent).lower() in text.replace("/", "\\").lower():
        raise ValueError("Unexpected local path in demo text")
    return text


def demo_preview(changes):  # noqa: ANN001, ANN201
    items = preview(changes)
    for item in items:
        for key in ("path", "diff"):
            item[key] = demo_text(item[key])
    return items


def model_check_shot() -> None:
    win.show_model_trace()
    p = win._model_page
    wait_for(lambda: p.bank is not None and len(p.challenges) == 3, "bundled ModelTrace bank")
    for answer, text in zip(p.answers, demo_env.model_answers(), strict=True):
        answer.insert("1.0", text)
    root.update()  # Process <<Modified>> before analysis: editing clears the previous report.
    p.analyze_button.invoke()
    wait_for(lambda: p.tabs.index("current") == 3 and len(p.ranking.get_children()) == len(p.bank["models"]),
             "ModelTrace report")
    win.status.set("Demo: three simulated responses analyzed offline. No live model was queried.")
    print(p.verdict.cget("text"), p.details.cget("text"))
    shot("tool-model-check.png")


def migration_shots() -> None:
    win._show_page("ai_migrate")
    p = page("ai_migrate")
    wait_for(lambda: p.detected and p.scope_box.current() == 0, "global demo sources")
    p._scan()
    wait_for(lambda: p.cands, "migration candidates")
    for item in p.tree.get_children():
        for column in ("target", "source"):
            p.tree.set(item, column, demo_text(p.tree.set(item, column)))
    reviewer = next(c for c in p.cands if c.kind == "agent" and c.exists and not c.same and not c.info_only)
    p.tree.selection_set(reviewer.id)
    p.tree.see(reviewer.id)
    wait_for(lambda: p.notes.get("1.0", "end").strip(), "migration notes")
    shot("ai-migrate.png", masks=lambda: tree_cols(p.tree, ["name", "target", "source"]))

    def dialogs():
        return [w for w in root.winfo_children() if isinstance(w, DiffDialog)]

    with patch("ip_guard.ai_pages.preview", demo_preview):
        p._show_diff()
        wait_for(dialogs, "migration preview")
    top = dialogs()[-1]
    try:
        top.geometry("980x560+150+160")
        wait_for(lambda: top.winfo_width() == 980 and top.winfo_height() == 560, "diff layout")
        shot("ai-migrate-diff.png", top)
    finally:
        top.destroy()


def hub_shot() -> None:
    win._show_page("ai_hub")
    p = page("ai_hub")
    wait_for(lambda: p.tree.get_children(), "simulated Hub servers")
    shot("ai-mcp-hub.png", masks=lambda: tree_cols(p.tree, ["name", "command"]))


def history_shot() -> None:
    win._show_page("ai_history")
    p = page("ai_history")
    wait_for(lambda: p.tree.get_children(), "simulated history")
    select_first("ai_history")
    wait_for(lambda: p.detail.get("1.0", "end").strip(), "change details")
    shot("ai-history.png", masks=lambda: [box(p.detail)])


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
step(300, lambda: win._show_page("tool_feedback"))
step(500, lambda: shot("feedback.png"))
if args.ai_examples or args.model_check:
    steps.clear()
if not args.model_check:
    step(300, migration_shots)
    step(300, hub_shot)
    step(300, history_shot)
if args.model_check and "tool_modeltrace" not in win._pages:
    raise SystemExit("ModelTrace is disabled in build_feat.cfg")
if not args.ai_examples and "tool_modeltrace" in win._pages:
    step(300, model_check_shot)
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
