"""Neon dark theme for the Tk settings window.

Everything here is plain Tk/ttk (no extra dependencies), so it works in the
PyInstaller onefile build as well as from source.  Chinese text uses a CJK UI
font (Microsoft YaHei UI on Windows, PingFang SC on macOS) so it never falls
back to a blurry bitmap font.
"""

from __future__ import annotations

import ctypes
import logging
import platform
import tkinter as tk
import tkinter.font as tkfont
from dataclasses import dataclass
from tkinter import ttk

from .resources import icon_path

LOG = logging.getLogger("kiro_ip_guard")

COLORS = {
    "bg": "#0b1020",
    "surface": "#111a2e",
    "surface_alt": "#16213a",
    "surface_hover": "#1d2b4a",
    "field": "#0e1628",
    "border": "#24324f",
    "border_strong": "#34507c",
    "text": "#e6edf7",
    "muted": "#93a4c3",
    "faint": "#61739a",
    "accent": "#22d3ee",
    "accent_hover": "#67e8f9",
    "accent_press": "#0891b2",
    "accent_text": "#04111c",
    "violet": "#a78bfa",
    "pink": "#f472b6",
    "success": "#34d399",
    "danger": "#f87171",
    "warning": "#fbbf24",
    "select": "#164e63",
    "stripe": "#0f1830",
}

_UI_FONTS = {
    "Windows": ("Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI"),
    "Darwin": ("PingFang SC", "Hiragino Sans GB", "Helvetica Neue"),
}
_LINUX_UI_FONTS = ("Noto Sans CJK SC", "Source Han Sans SC", "WenQuanYi Micro Hei", "DejaVu Sans")
_MONO_FONTS = ("Cascadia Mono", "Consolas", "JetBrains Mono", "SF Mono", "Menlo", "DejaVu Sans Mono")

UI_FONT_NAME = "KiroUIFont"
MONO_FONT_NAME = "KiroMonoFont"


@dataclass(frozen=True)
class ThemeFonts:
    ui: str
    mono: str
    size: int = 10

    def ui_font(self, size: int | None = None, weight: str = "normal") -> tuple[str, int, str]:
        return (self.ui, size or self.size, weight)


def _hex(color: str) -> tuple[int, int, int]:
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)


def mix(color_a: str, color_b: str, amount: float) -> str:
    """Linear blend of two #rrggbb colours (amount 0 → a, 1 → b)."""
    amount = min(1.0, max(0.0, amount))
    a, b = _hex(color_a), _hex(color_b)
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * amount) for x, y in zip(a, b))


def _gradient(stops: tuple[str, ...], position: float) -> str:
    if len(stops) == 1:
        return stops[0]
    position = min(1.0, max(0.0, position)) * (len(stops) - 1)
    index = min(int(position), len(stops) - 2)
    return mix(stops[index], stops[index + 1], position - index)


def _pick_font(root: tk.Misc, candidates: tuple[str, ...], fallback: str) -> str:
    try:
        families = {name.lower(): name for name in tkfont.families(root)}
    except tk.TclError:
        return fallback
    for candidate in candidates:
        if candidate.lower() in families:
            return families[candidate.lower()]
    return fallback


def _round_rect(canvas: tk.Canvas, x1: float, y1: float, x2: float, y2: float, radius: float, **options):
    radius = max(0.0, min(radius, (x2 - x1) / 2, (y2 - y1) / 2))
    points = (
        x1 + radius, y1, x2 - radius, y1, x2, y1, x2, y1 + radius,
        x2, y2 - radius, x2, y2, x2 - radius, y2, x1 + radius, y2,
        x1, y2, x1, y2 - radius, x1, y1 + radius, x1, y1,
    )
    return canvas.create_polygon(points, smooth=True, **options)


def enable_dark_title_bar(window: tk.Misc) -> None:
    """Dark caption + neon border on Windows 10 (1809+) / 11; no-op elsewhere."""
    if platform.system() != "Windows":
        return
    try:
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id()) or window.winfo_id()
        dwm = ctypes.windll.dwmapi
        enabled = ctypes.c_int(1)
        for attribute in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (new, pre-20H1)
            if dwm.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(enabled), ctypes.sizeof(enabled)) == 0:
                break

        def colorref(color: str) -> ctypes.c_int:
            red, green, blue = _hex(color)
            return ctypes.c_int(red | (green << 8) | (blue << 16))

        for attribute, color in ((35, COLORS["bg"]), (34, COLORS["border_strong"]), (36, COLORS["text"])):
            value = colorref(color)  # caption / border / caption text (Windows 11 only)
            dwm.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value))
        # SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED
        ctypes.windll.user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)
    except Exception:  # pragma: no cover - cosmetic only
        LOG.debug("无法启用深色标题栏", exc_info=True)


def _install_checkmark(root: tk.Tk, style: ttk.Style) -> None:
    """Replace clam's X, not the native Checkbutton bindings, label or focus ring."""
    from PIL import Image, ImageDraw, ImageTk

    if "Guard.check" in style.element_names():
        return
    size = max(16, round(root.winfo_fpixels("12p")))
    images = []

    def indicator(fill: str, border: str, selected: bool = False):
        image = Image.new("RGBA", (96, 64))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((1, 1, 62, 62), radius=12, fill=COLORS[fill], outline=COLORS[border], width=5)
        if selected:
            draw.line([(14, 32), (26, 44), (50, 18)], fill=COLORS["accent_text"], width=10, joint="curve")
        photo = ImageTk.PhotoImage(image.resize((size * 3 // 2, size), Image.Resampling.LANCZOS), master=root)
        images.append(photo)
        return photo

    style.element_create(
        "Guard.check", "image", indicator("field", "muted"),
        ("disabled", "selected", indicator("faint", "faint", True)),
        ("disabled", indicator("surface", "border_strong")),
        ("active", "selected", indicator("accent_hover", "accent_hover", True)),
        ("selected", indicator("accent", "accent", True)),
        ("active", indicator("surface_hover", "accent")),
    )
    root._guard_check_images = images  # Tk only keeps image names.
    style.layout("TCheckbutton", [
        ("Checkbutton.padding", {"sticky": "nswe", "children": [
            ("Guard.check", {"side": "left", "sticky": ""}),
            ("Checkbutton.focus", {"side": "left", "sticky": "w", "children": [
                ("Checkbutton.label", {"sticky": "nswe"}),
            ]}),
        ]}),
    ])


def apply_theme(root: tk.Tk) -> ThemeFonts:
    """Install the neon dark ttk theme on ``root`` and return the chosen fonts."""
    system = platform.system()
    ui_family = _pick_font(root, _UI_FONTS.get(system, _LINUX_UI_FONTS), "TkDefaultFont")
    mono_family = _pick_font(root, _MONO_FONTS, "TkFixedFont")
    size = 10 if system == "Windows" else 12 if system == "Darwin" else 10
    fonts = ThemeFonts(ui=ui_family, mono=mono_family, size=size)

    for name in (
        "TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont",
        "TkCaptionFont", "TkSmallCaptionFont", "TkIconFont", "TkTooltipFont",
    ):
        try:
            tkfont.nametofont(name, root=root).configure(family=ui_family, size=size)
        except tk.TclError:
            pass
    try:
        tkfont.nametofont("TkFixedFont", root=root).configure(family=mono_family, size=size)
    except tk.TclError:
        pass
    for name, family in ((UI_FONT_NAME, ui_family), (MONO_FONT_NAME, mono_family)):
        try:
            tkfont.Font(root=root, name=name, family=family, size=size, exists=False)
        except tk.TclError:
            tkfont.Font(root=root, name=name, exists=True).configure(family=family, size=size)

    c = COLORS
    root.configure(background=c["bg"])
    # Classic Tk widgets (Text, Listbox, Canvas, combobox drop-downs) read the option database.
    for pattern, value in (
        ("*Text.background", c["field"]),
        ("*Text.foreground", c["text"]),
        ("*Text.insertBackground", c["accent"]),
        ("*Text.selectBackground", c["select"]),
        ("*Text.selectForeground", c["text"]),
        ("*Text.inactiveSelectBackground", c["surface_hover"]),
        ("*Text.relief", "flat"),
        ("*Text.borderWidth", 0),
        ("*Text.highlightThickness", 1),
        ("*Text.highlightBackground", c["border"]),
        ("*Text.highlightColor", c["accent"]),
        ("*Text.padX", 8),
        ("*Text.padY", 6),
        ("*Text.font", MONO_FONT_NAME),
        ("*Listbox.background", c["field"]),
        ("*Listbox.foreground", c["text"]),
        ("*Listbox.selectBackground", c["accent"]),
        ("*Listbox.selectForeground", c["accent_text"]),
        ("*Listbox.relief", "flat"),
        ("*Listbox.borderWidth", 0),
        ("*Listbox.highlightThickness", 1),
        ("*Listbox.highlightBackground", c["border"]),
        ("*Listbox.highlightColor", c["accent"]),
        ("*Listbox.font", MONO_FONT_NAME),
        ("*Canvas.background", c["bg"]),
        ("*Canvas.highlightThickness", 0),
        ("*Toplevel.background", c["bg"]),
        ("*TCombobox*Listbox.background", c["surface_alt"]),
        ("*TCombobox*Listbox.foreground", c["text"]),
        ("*TCombobox*Listbox.selectBackground", c["accent"]),
        ("*TCombobox*Listbox.selectForeground", c["accent_text"]),
        ("*TCombobox*Listbox.font", UI_FONT_NAME),
    ):
        root.option_add(pattern, value, "widgetDefault")

    style = ttk.Style(root)
    if "clam" in style.theme_names():
        style.theme_use("clam")

    body = fonts.ui_font()
    bold = fonts.ui_font(weight="bold")
    small = fonts.ui_font(size - 1)

    style.configure(
        ".",
        background=c["bg"],
        foreground=c["text"],
        fieldbackground=c["field"],
        bordercolor=c["border"],
        lightcolor=c["surface"],
        darkcolor=c["surface"],
        troughcolor=c["field"],
        selectbackground=c["select"],
        selectforeground=c["text"],
        insertcolor=c["accent"],
        focuscolor=c["accent"],
        font=body,
    )
    style.map(".", foreground=[("disabled", c["faint"])])

    style.configure("TFrame", background=c["bg"])
    style.configure("Card.TFrame", background=c["surface"])
    style.configure("StatusBar.TFrame", background=c["surface"])
    style.configure("TLabel", background=c["bg"], foreground=c["text"])
    style.configure("Muted.TLabel", background=c["bg"], foreground=c["muted"])
    style.configure("Hint.TLabel", background=c["bg"], foreground=c["faint"], font=small)
    style.configure("StatusBar.TLabel", background=c["surface"], foreground=c["muted"], padding=(12, 9))
    style.configure("Value.TLabel", background=c["bg"], foreground=c["accent"], font=bold)

    style.configure(
        "TLabelframe",
        background=c["bg"],
        bordercolor=c["border"],
        lightcolor=c["bg"],
        darkcolor=c["bg"],
        relief="solid",
        borderwidth=1,
    )
    style.configure("TLabelframe.Label", background=c["bg"], foreground=c["accent"], font=bold)

    # Buttons --------------------------------------------------------------
    style.configure(
        "TButton",
        background=c["surface_alt"],
        foreground=c["text"],
        bordercolor=c["border_strong"],
        lightcolor=c["surface_alt"],
        darkcolor=c["surface_alt"],
        focuscolor=c["surface_alt"],
        padding=(14, 7),
        relief="flat",
    )
    style.map(
        "TButton",
        background=[("disabled", c["surface"]), ("pressed", c["border"]), ("active", c["surface_hover"])],
        bordercolor=[("disabled", c["border"]), ("active", c["accent"]), ("focus", c["accent"])],
        lightcolor=[("active", c["surface_hover"])],
        darkcolor=[("active", c["surface_hover"])],
        foreground=[("disabled", c["faint"])],
    )
    style.configure(
        "Accent.TButton",
        background=c["accent"],
        foreground=c["accent_text"],
        bordercolor=c["accent"],
        lightcolor=c["accent"],
        darkcolor=c["accent"],
        focuscolor=c["accent"],
        font=bold,
    )
    style.map(
        "Accent.TButton",
        background=[("disabled", c["surface"]), ("pressed", c["accent_press"]), ("active", c["accent_hover"])],
        bordercolor=[("disabled", c["border"]), ("pressed", c["accent_press"]), ("active", c["accent_hover"])],
        lightcolor=[("disabled", c["surface"]), ("active", c["accent_hover"])],
        darkcolor=[("disabled", c["surface"]), ("active", c["accent_hover"])],
        foreground=[("disabled", c["faint"])],
    )
    style.configure(
        "Ghost.TButton",
        background=c["bg"],
        foreground=c["muted"],
        bordercolor=c["border"],
        lightcolor=c["bg"],
        darkcolor=c["bg"],
        focuscolor=c["bg"],
    )
    style.map(
        "Ghost.TButton",
        background=[("pressed", c["surface"]), ("active", c["surface"])],
        foreground=[("disabled", c["faint"]), ("active", c["text"])],
        bordercolor=[("active", c["border_strong"])],
        lightcolor=[("active", c["surface"])],
        darkcolor=[("active", c["surface"])],
    )

    # Check / radio buttons ---------------------------------------------------
    for widget in ("TCheckbutton", "TRadiobutton"):
        style.configure(
            widget,
            background=c["bg"],
            foreground=c["text"],
            indicatorbackground=c["field"],
            indicatorforeground=c["accent_text"],
            upperbordercolor=c["border_strong"],
            lowerbordercolor=c["border_strong"],
            indicatormargin=(0, 2, 8, 2),
            focuscolor=c["bg"],
            padding=(0, 3),
        )
        style.map(
            widget,
            background=[("active", c["bg"])],
            foreground=[("disabled", c["faint"]), ("active", c["accent_hover"])],
            indicatorbackground=[
                ("disabled", c["surface"]),
                ("pressed", c["accent_press"]),
                ("selected", c["accent"]),
                ("active", c["surface_hover"]),
            ],
            upperbordercolor=[("selected", c["accent"]), ("active", c["accent"])],
            lowerbordercolor=[("selected", c["accent"]), ("active", c["accent"])],
        )

    _install_checkmark(root, style)

    # Inputs ----------------------------------------------------------------
    for widget in ("TEntry", "TSpinbox", "TCombobox"):
        style.configure(
            widget,
            fieldbackground=c["field"],
            foreground=c["text"],
            background=c["surface_alt"],
            bordercolor=c["border"],
            lightcolor=c["field"],
            darkcolor=c["field"],
            insertcolor=c["accent"],
            arrowcolor=c["accent"],
            selectbackground=c["select"],
            selectforeground=c["text"],
            padding=(8, 5),
        )
        style.map(
            widget,
            fieldbackground=[("readonly", c["field"]), ("disabled", c["surface"])],
            foreground=[("disabled", c["faint"]), ("readonly", c["text"])],
            bordercolor=[("focus", c["accent"]), ("hover", c["border_strong"])],
            lightcolor=[("focus", c["accent"])],
            darkcolor=[("focus", c["accent"])],
            background=[("active", c["surface_hover"]), ("pressed", c["border"])],
            arrowcolor=[("disabled", c["faint"])],
            selectbackground=[("readonly", c["field"])],
            selectforeground=[("readonly", c["text"])],
        )

    # Notebook --------------------------------------------------------------
    style.configure(
        "TNotebook",
        background=c["bg"],
        bordercolor=c["border"],
        lightcolor=c["bg"],
        darkcolor=c["bg"],
        tabmargins=(0, 0, 0, 0),
        borderwidth=1,
    )
    style.configure(
        "TNotebook.Tab",
        background=c["surface"],
        foreground=c["muted"],
        bordercolor=c["border"],
        lightcolor=c["surface"],
        darkcolor=c["surface"],
        padding=(18, 9),
        font=bold,
    )
    style.map(
        "TNotebook.Tab",
        background=[("selected", c["bg"]), ("active", c["surface_alt"])],
        foreground=[("selected", c["accent"]), ("active", c["text"])],
        lightcolor=[("selected", c["accent"]), ("active", c["surface_alt"])],
        bordercolor=[("selected", c["border_strong"])],
        expand=[("selected", (0, 2, 0, 0))],
    )

    # Tables ----------------------------------------------------------------
    style.configure(
        "Treeview",
        background=c["surface"],
        fieldbackground=c["surface"],
        foreground=c["text"],
        bordercolor=c["border"],
        lightcolor=c["surface"],
        darkcolor=c["surface"],
        rowheight=max(28, size * 3),
        font=body,
    )
    style.map(
        "Treeview",
        background=[("selected", c["select"])],
        foreground=[("selected", c["accent_hover"])],
    )
    style.configure(
        "Treeview.Heading",
        background=c["surface_alt"],
        foreground=c["accent"],
        bordercolor=c["border"],
        lightcolor=c["surface_alt"],
        darkcolor=c["surface_alt"],
        relief="flat",
        padding=(8, 7),
        font=bold,
    )
    style.map("Treeview.Heading", background=[("active", c["surface_hover"])])

    # Scrollbars / progress / separators ---------------------------------------
    for orient in ("Vertical", "Horizontal"):
        style.configure(
            f"{orient}.TScrollbar",
            background=c["surface_alt"],
            troughcolor=c["bg"],
            bordercolor=c["bg"],
            lightcolor=c["surface_alt"],
            darkcolor=c["surface_alt"],
            arrowcolor=c["muted"],
            gripcount=0,
            arrowsize=12,
        )
        style.map(
            f"{orient}.TScrollbar",
            background=[("pressed", c["accent_press"]), ("active", c["border_strong"])],
            arrowcolor=[("active", c["accent"])],
        )
    style.configure(
        "Horizontal.TProgressbar",
        background=c["accent"],
        troughcolor=c["field"],
        bordercolor=c["border"],
        lightcolor=c["accent_hover"],
        darkcolor=c["accent_press"],
        thickness=10,
    )
    style.configure("TSeparator", background=c["border"])

    root.after(60, lambda: enable_dark_title_bar(root))
    return fonts


class HeroHeader(tk.Canvas):
    """Gradient banner with glowing title, version pill and a pulsing status lamp."""

    HEIGHT = 112
    _STOPS = ("#0c1430", "#1b1450", "#07304a")
    _LINE = (COLORS["accent"], COLORS["violet"], COLORS["pink"])

    def __init__(self, parent: tk.Misc, *, title: str, subtitle: str, version: str, fonts: ThemeFonts) -> None:
        super().__init__(parent, height=self.HEIGHT, background=COLORS["bg"], highlightthickness=0, borderwidth=0)
        self._title = title
        self._subtitle = subtitle
        self._version = version
        self._title_font = tkfont.Font(root=self, family=fonts.ui, size=fonts.size + 12, weight="bold")
        self._pill_font = tkfont.Font(root=self, family=fonts.ui, size=fonts.size - 1, weight="bold")
        self._text_font = tkfont.Font(root=self, family=fonts.ui, size=fonts.size)
        self._status_text = ""
        self._status_color = COLORS["faint"]
        self._badge_text = ""
        self._badge_color = COLORS["faint"]
        self._width = 0
        self._phase = 0
        self._scan_x = -200.0
        self._ring: int | None = None
        self._ring_center = (0.0, 0.0)
        self._scanner: int | None = None
        self._job: str | None = None
        self._logo: tk.PhotoImage | None = None
        try:
            logo = icon_path("small")
            if logo.is_file():
                self._logo = tk.PhotoImage(master=self, file=str(logo))
        except tk.TclError:
            self._logo = None
        self.bind("<Configure>", self._on_configure)
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._job = self.after(80, self._tick)

    # public API -------------------------------------------------------------
    def set_status(self, text: str, color: str) -> None:
        self._status_text, self._status_color = text, color
        self._draw_status()

    def set_badge(self, text: str, color: str) -> None:
        self._badge_text, self._badge_color = text, color
        self._draw_status()

    # drawing ----------------------------------------------------------------
    def _on_configure(self, event: tk.Event) -> None:
        if event.width != self._width:
            self._width = event.width
            self._redraw()

    def _bg_at(self, x: float) -> str:
        return _gradient(self._STOPS, x / max(1, self._width - 1))

    def _redraw(self) -> None:
        self.delete("all")
        width, height = max(self._width, 320), self.HEIGHT
        step = 3
        for x in range(0, width, step):
            self.create_rectangle(x, 0, x + step, height, outline="", fill=self._bg_at(x))
        # dotted "data grid" fading in on the right
        start = int(width * 0.52)
        for gx in range(start, width - 6, 16):
            fade = (gx - start) / max(1, width - start)
            for gy in range(12, height - 12, 16):
                self.create_rectangle(gx, gy, gx + 2, gy + 2, outline="", fill=mix(self._bg_at(gx), "#3b5f96", 0.25 + fade * 0.45))
        self.create_line(0, 0, width, 0, fill="#22345a")
        for x in range(0, width, step):
            self.create_rectangle(x, height - 3, x + step, height, outline="", fill=_gradient(self._LINE, x / max(1, width - 1)))
        self._scanner = self.create_rectangle(-140, height - 4, -20, height, outline="", fill="#d9fbff")

        # logo with glow rings
        cx, cy = 54, height / 2 - 2
        for radius, amount in ((40, 0.12), (34, 0.22), (29, 0.38)):
            self.create_oval(cx - radius, cy - radius, cx + radius, cy + radius, outline=mix(self._bg_at(cx), COLORS["accent"], amount), width=2)
        if self._logo is not None:
            self.create_image(cx, cy, image=self._logo)
        else:
            self.create_text(cx, cy, text="IP", fill=COLORS["accent"], font=self._title_font)

        # glowing title
        tx, ty = 108, 40
        glow = mix(self._bg_at(tx), COLORS["accent"], 0.45)
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1), (2, 2)):
            self.create_text(tx + dx, ty + dy, text=self._title, anchor="w", fill=glow, font=self._title_font)
        self.create_text(tx, ty, text=self._title, anchor="w", fill="#f5fdff", font=self._title_font)
        px = tx + self._title_font.measure(self._title) + 14
        pill_w = self._pill_font.measure(self._version) + 18
        _round_rect(self, px, ty - 11, px + pill_w, ty + 11, 10, fill=mix(self._bg_at(px), COLORS["accent"], 0.15), outline=COLORS["accent"])
        self.create_text(px + pill_w / 2, ty, text=self._version, fill=COLORS["accent_hover"], font=self._pill_font)
        self.create_text(
            tx, 76, text=self._subtitle, anchor="w", fill=COLORS["muted"], font=self._text_font,
            width=max(200, width - tx - 250),
        )
        self._draw_status()

    def _draw_status(self) -> None:
        if not self._width:
            return
        self.delete("status")
        right = max(self._width, 320) - 22
        y = 36
        if self._status_text:
            text_w = self._text_font.measure(self._status_text)
            left = right - text_w - 46
            _round_rect(self, left, y - 15, right, y + 15, 15, fill="#0b1426", outline=self._status_color, width=1, tags="status")
            cx = left + 20
            self._ring_center = (cx, y)
            self._ring = self.create_oval(cx - 5, y - 5, cx + 5, y + 5, outline=self._status_color, width=2, tags="status")
            self.create_oval(cx - 5, y - 5, cx + 5, y + 5, fill=self._status_color, outline="", tags="status")
            self.create_text(cx + 14, y, text=self._status_text, anchor="w", fill=COLORS["text"], font=self._text_font, tags="status")
        else:
            self._ring = None
        if self._badge_text:
            y2 = 76
            text_w = self._pill_font.measure(self._badge_text)
            left = right - text_w - 22
            _round_rect(self, left, y2 - 12, right, y2 + 12, 12, fill="#0b1426", outline=COLORS["border_strong"], tags="status")
            self.create_text(right - 11, y2, text=self._badge_text, anchor="e", fill=self._badge_color, font=self._pill_font, tags="status")

    # animation --------------------------------------------------------------
    def _tick(self) -> None:
        self._job = None
        try:
            if self._width:
                self._phase = (self._phase + 1) % 36
                progress = self._phase / 36
                if self._ring is not None:
                    cx, cy = self._ring_center
                    radius = 5 + 9 * progress
                    self.coords(self._ring, cx - radius, cy - radius, cx + radius, cy + radius)
                    self.itemconfigure(self._ring, outline=mix(self._status_color, "#0b1426", progress))
                if self._scanner is not None:
                    self._scan_x += max(8.0, self._width / 110)
                    if self._scan_x > self._width + 400:
                        self._scan_x = -160.0
                    self.coords(self._scanner, self._scan_x, self.HEIGHT - 4, self._scan_x + 120, self.HEIGHT)
            self._job = self.after(50, self._tick)
        except tk.TclError:
            self._job = None

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self and self._job is not None:
            try:
                self.after_cancel(self._job)
            except tk.TclError:
                pass
            self._job = None


class SideNav(tk.Frame):
    """Left menu: grouped entries with an accent bar, hover glow and optional badges."""

    WIDTH = 214
    _ACTIVE_BG = "#14213f"

    def __init__(self, parent: tk.Misc, *, fonts: ThemeFonts, on_select) -> None:
        super().__init__(parent, background=COLORS["surface"], width=self.WIDTH,
                         highlightthickness=1, highlightbackground=COLORS["border"])
        self.columnconfigure(0, weight=1)
        self._fonts = fonts
        self._on_select = on_select
        self._items: dict[str, dict[str, tk.Widget]] = {}
        self._active: str | None = None
        self._row = 0
        tk.Frame(self, background=COLORS["surface"], height=6).grid(row=self._next(), column=0)

    def _next(self) -> int:
        self._row += 1
        return self._row

    def section(self, title: str) -> None:
        tk.Label(
            self, text=title, anchor="w", background=COLORS["surface"], foreground=COLORS["faint"],
            font=self._fonts.ui_font(self._fonts.size - 1, "bold"),
        ).grid(row=self._next(), column=0, sticky="ew", padx=20, pady=(14, 4))

    def item(self, key: str, icon: str, text: str) -> None:
        bg = COLORS["surface"]
        row = tk.Frame(self, background=bg, cursor="hand2")
        bar = tk.Frame(row, background=bg, width=3)
        bar.pack(side="left", fill="y")
        glyph = tk.Label(row, text=icon, width=2, background=bg, foreground=COLORS["muted"],
                         font=self._fonts.ui_font(self._fonts.size + 1), cursor="hand2")
        glyph.pack(side="left", padx=(10, 4), pady=3)
        label = tk.Label(row, text=text, anchor="w", background=bg, foreground=COLORS["text"],
                         font=self._fonts.ui_font(), cursor="hand2")
        label.pack(side="left", fill="x", expand=True)
        badge = tk.Label(row, text="", background=bg, foreground=COLORS["warning"],
                         font=self._fonts.ui_font(self._fonts.size - 1, "bold"))
        badge.pack(side="right", padx=(4, 12))
        row.grid(row=self._next(), column=0, sticky="ew", padx=8, pady=1)
        parts = {"row": row, "bar": bar, "glyph": glyph, "label": label, "badge": badge}
        self._items[key] = parts
        for widget in (row, glyph, label, badge):
            widget.bind("<Button-1>", lambda _e, k=key: self._on_select(k))
            widget.bind("<Enter>", lambda _e, k=key: self._hover(k, True))
            widget.bind("<Leave>", lambda _e, k=key: self._hover(k, False))

    def footer(self, text: str) -> None:
        self.rowconfigure(self._next(), weight=1)
        tk.Label(self, text=text, anchor="w", justify="left", background=COLORS["surface"], foreground=COLORS["faint"],
                 font=self._fonts.ui_font(self._fonts.size - 1), wraplength=self.WIDTH - 36,
                 ).grid(row=self._next(), column=0, sticky="sew", padx=18, pady=(0, 14))

    def _paint(self, key: str, background: str, active: bool) -> None:
        parts = self._items[key]
        for name in ("row", "glyph", "label", "badge"):
            parts[name].configure(background=background)
        parts["bar"].configure(background=COLORS["accent"] if active else background)
        parts["glyph"].configure(foreground=COLORS["accent"] if active else COLORS["muted"])
        parts["label"].configure(
            foreground="#ffffff" if active else COLORS["text"],
            font=self._fonts.ui_font(weight="bold" if active else "normal"),
        )

    def _hover(self, key: str, inside: bool) -> None:
        if key == self._active:
            return
        self._paint(key, COLORS["surface_alt"] if inside else COLORS["surface"], False)

    def select(self, key: str) -> None:
        previous, self._active = self._active, key
        if previous in self._items:
            self._paint(previous, COLORS["surface"], False)
        if key in self._items:
            self._paint(key, self._ACTIVE_BG, True)

    def set_badge(self, key: str, text: str, color: str | None = None) -> None:
        parts = self._items.get(key)
        if parts is not None:
            parts["badge"].configure(text=text, foreground=color or COLORS["warning"])
