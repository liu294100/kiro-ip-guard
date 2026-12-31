"""AI 配置 pages of the settings window: Kiro 配置管理 (kiro-setting-manager) and cross-tool migration.

Kiro, Claude Code and Codex hooks / steering / skills / MCP / agents for every project and globally:
view, switch on/off, check, migrate, MCP Hub, change history with undo.  Every write shows a diff first,
is backed up, and can be undone; the data folder is shared with the KiroCrew app and the `ksm` CLI.
"""

from __future__ import annotations

import json
import os
import platform
import queue
import subprocess
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable

from .aitools import crossmigrate
from .aitools.constants import KIND_LABEL, TOOL_LABEL
from .aitools.service import Service
from .aitools.writer import WriteError, preview
from .i18n import translate
from .theme import COLORS

LEVEL_LABEL = {"error": "错误", "warn": "注意", "info": "提示"}
LEVEL_COLOR = {"error": COLORS["danger"], "warn": COLORS["warning"], "info": COLORS["muted"]}
SCOPE_LABEL = {"global": "全局", "project": "项目", "local": "本机", "user": "用户"}
ALL = "全部"
_LANG = "auto"


def set_language(language: str | None) -> None:
    global _LANG
    _LANG = language or "auto"
    crossmigrate.set_language(_LANG)


def T(text: str) -> str:
    """Translate a UI text into the window language (zh-CN text is the key, see i18n.EN_TRANSLATIONS)."""
    return translate(_LANG, text)


def ksm_data_dir(home: Path | None = None) -> Path:
    """Same folder as the KiroCrew app and `ksm`, so history and undo are shared."""
    env = os.environ.get("KSM_DATA")
    if env:
        return Path(env)
    return (home or Path.home()) / ".kiro" / "crew" / "apps" / "kiro-setting-manager" / "data"


def open_path(path: str | Path) -> None:
    target = str(path)
    if platform.system() == "Windows":
        os.startfile(target)  # type: ignore[attr-defined]
    elif platform.system() == "Darwin":
        subprocess.Popen(["open", target])
    else:
        subprocess.Popen(["xdg-open", target])


def _tools_text(tools: list[str]) -> str:
    return " / ".join(TOOL_LABEL.get(t, t) for t in tools)


def _err_text(exc: BaseException) -> str:
    return str(exc) or exc.__class__.__name__


# ====================================================================== dialogs


class DiffDialog(tk.Toplevel):
    """Shows what a change will write; calls on_confirm when the user agrees."""

    def __init__(self, master: tk.Misc, title: str, result: dict[str, Any], on_confirm: Callable[[], None] | None,
                 confirm_text: str = T("确认写入")) -> None:
        super().__init__(master)
        self.title(title)
        self.configure(background=COLORS["bg"])
        self.transient(master.winfo_toplevel())
        width = min(1000, self.winfo_screenwidth() - 120)
        height = min(720, self.winfo_screenheight() - 120)
        self.geometry("%dx%d+%d+%d" % (width, height, (self.winfo_screenwidth() - width) // 2,
                                        (self.winfo_screenheight() - height) // 2))
        self.minsize(560, 360)
        frame = ttk.Frame(self, padding=16)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(2, weight=1)
        previews = result.get("preview") or []
        stale = [p for p in previews if p.get("stale")]
        ttk.Label(frame, text=title, style="Value.TLabel").grid(row=0, column=0, sticky="w")
        summary = T("将修改 %d 个文件。写入前会自动备份，写完可以在「修改记录」里撤销。") % len(previews) if previews \
            else T("没有需要修改的内容。")
        if stale:
            summary += T("  其中 %d 个文件在预览后被改过，写入会被拒绝，请刷新后重试。") % len(stale)
        ttk.Label(frame, text=summary, style="Muted.TLabel", wraplength=width - 60).grid(row=1, column=0, sticky="w", pady=(4, 10))

        text = tk.Text(frame, wrap="none", height=20)
        text.grid(row=2, column=0, sticky="nsew")
        ys = ttk.Scrollbar(frame, orient="vertical", command=text.yview)
        ys.grid(row=2, column=1, sticky="ns")
        xs = ttk.Scrollbar(frame, orient="horizontal", command=text.xview)
        xs.grid(row=3, column=0, sticky="ew")
        text.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        text.tag_configure("file", foreground=COLORS["accent"], font=("TkDefaultFont", 10, "bold"),
                           spacing1=10, spacing3=4)
        text.tag_configure("add", foreground=COLORS["success"])
        text.tag_configure("del", foreground=COLORS["danger"])
        text.tag_configure("hunk", foreground=COLORS["violet"])
        text.tag_configure("note", foreground=COLORS["warning"])
        text.tag_configure("muted", foreground=COLORS["faint"])
        for note in (result.get("notes") or []) + (result.get("skipped") or []):
            text.insert("end", "• %s\n" % note, "note")
        for p in previews:
            op = {"create": T("新建"), "delete": T("删除"), "edit": T("修改"), "undo": T("撤销")}.get(p.get("op"), p.get("op") or T("修改"))
            flag = T("  ⚠ 文件已被改过") if p.get("stale") else ""
            text.insert("end", "%s  %s%s\n" % (op, p.get("path"), flag), "file")
            for line in str(p.get("diff") or T("（内容没有变化）")).splitlines():
                tag = "muted"
                if line.startswith("+") and not line.startswith("+++"):
                    tag = "add"
                elif line.startswith("-") and not line.startswith("---"):
                    tag = "del"
                elif line.startswith("@@"):
                    tag = "hunk"
                text.insert("end", line + "\n", tag)
        text.configure(state="disabled")

        buttons = ttk.Frame(frame)
        buttons.grid(row=4, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(buttons, text=T("取消") if on_confirm else T("关闭"), command=self.destroy).pack(side="right")
        if on_confirm is not None and previews and not stale:
            def confirm() -> None:
                self.destroy()
                on_confirm()

            ttk.Button(buttons, text=confirm_text, style="Accent.TButton", command=confirm).pack(side="right", padx=(0, 8))
        self.bind("<Escape>", lambda _e: self.destroy())
        self.after(30, self._modal)

    def _modal(self) -> None:
        try:
            self.grab_set()
            self.focus_set()
        except tk.TclError:
            pass


class TextDialog(tk.Toplevel):
    def __init__(self, master: tk.Misc, title: str, body: str) -> None:
        super().__init__(master)
        self.title(title)
        self.configure(background=COLORS["bg"])
        self.transient(master.winfo_toplevel())
        self.geometry("820x560")
        frame = ttk.Frame(self, padding=16)
        frame.pack(fill="both", expand=True)
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        text = tk.Text(frame, wrap="word")
        text.grid(row=0, column=0, sticky="nsew")
        sb = ttk.Scrollbar(frame, orient="vertical", command=text.yview)
        sb.grid(row=0, column=1, sticky="ns")
        text.configure(yscrollcommand=sb.set)
        text.insert("1.0", body)
        text.configure(state="disabled")
        ttk.Button(frame, text=T("关闭"), command=self.destroy).grid(row=1, column=0, columnspan=2, sticky="e", pady=(12, 0))
        self.bind("<Escape>", lambda _e: self.destroy())


# ====================================================================== controller


class AIConfigController:
    """Owns the shared Service and runs its (blocking) calls off the Tk thread."""

    PAGES = ("ai_overview", "ai_project", "ai_global", "ai_problems", "ai_migrate", "ai_hub", "ai_history", "ai_settings")

    def __init__(self, root: tk.Misc, set_status: Callable[[str], None], navigate: Callable[[str], None],
                 set_badge: Callable[[str, str, str], None] | None = None, language: str | None = None) -> None:
        set_language(language)
        self.root = root
        self.set_status = set_status
        self.navigate = navigate
        self.set_badge = set_badge or (lambda _key, _text, _color: None)
        self._svc: Service | None = None
        self._svc_error: Exception | None = None
        self._queue: queue.Queue[Callable[[], None]] = queue.Queue()
        self.pages: dict[str, Any] = {}
        self._poll()

    # services ------------------------------------------------------------
    @property
    def svc(self) -> Service:
        if self._svc is None:
            self._svc = Service(ksm_data_dir())
            try:
                self._svc.startup()
            except Exception:  # noqa: BLE001 - pruning old backups is best effort
                pass
        return self._svc

    def _poll(self) -> None:
        try:
            while True:
                self._queue.get_nowait()()
        except queue.Empty:
            pass
        try:
            self.root.after(60, self._poll)
        except tk.TclError:
            pass

    def run(self, work: Callable[[], Any], done: Callable[[Any], None], busy: str = "",
            failed: Callable[[BaseException], None] | None = None) -> None:
        if busy:
            self.set_status(busy)

        def worker() -> None:
            try:
                result = work()
            except Exception as exc:  # noqa: BLE001 - shown to the user
                error = exc
                self._queue.put(lambda: (failed or self.show_error)(error))
                return
            self._queue.put(lambda: done(result))

        threading.Thread(target=worker, name="kiro-ai-config", daemon=True).start()

    def show_error(self, exc: BaseException) -> None:
        self.set_status(T("操作失败：%s") % _err_text(exc))
        messagebox.showerror(T("Kiro 配置管理"), _err_text(exc), parent=self.root)

    def write_flow(self, title: str, plan: Callable[[bool], dict[str, Any]], after: Callable[[dict[str, Any]], None]) -> None:
        """dry-run → diff dialog → apply → after(result)."""

        def show(preview: dict[str, Any]) -> None:
            if preview.get("unchanged") and not preview.get("preview"):
                notes = "\n".join(preview.get("notes") or []) or T("没有需要修改的内容。")
                self.set_status(notes.splitlines()[0])
                messagebox.showinfo(title, notes, parent=self.root)
                return

            def confirm() -> None:
                self.run(lambda: plan(False), finished, busy=T("正在写入……"))

            DiffDialog(self.root, title, preview, confirm)

        def finished(result: dict[str, Any]) -> None:
            applied = result.get("applied") or {}
            files = len(applied.get("files") or [])
            self.set_status(T("已完成「%s」：写入 %d 个文件，可在「修改记录」里撤销。") % (applied.get("label") or title, files))
            after(result)

        self.run(lambda: plan(True), show, busy=T("正在生成预览……"))

    # pages ---------------------------------------------------------------
    def build(self, key: str, parent: ttk.Frame) -> None:
        page_cls = {
            "ai_overview": OverviewPage, "ai_project": ProjectItemsPage, "ai_global": GlobalItemsPage,
            "ai_problems": ProblemsPage, "ai_migrate": MigratePage, "ai_hub": HubPage,
            "ai_history": HistoryPage, "ai_settings": SettingsPage,
        }[key]
        self.pages[key] = page_cls(self, parent)

    def shown(self, key: str) -> None:
        page = self.pages.get(key)
        if page is not None and not page.loaded:
            page.refresh()

    def refresh_all(self) -> None:
        for page in self.pages.values():
            page.loaded = False

    def open_project(self, pid: str) -> None:
        page = self.pages.get("ai_project")
        self.navigate("ai_project")
        page = self.pages.get("ai_project")
        if page is not None:
            page.select_project(pid)


class Page:
    def __init__(self, ctl: AIConfigController, parent: ttk.Frame) -> None:
        self.ctl = ctl
        self.parent = parent
        self.loaded = False
        parent.columnconfigure(0, weight=1)

    def refresh(self) -> None:  # pragma: no cover - overridden
        self.loaded = True

    def _title(self, row: int, title: str, hint: str) -> None:
        ttk.Label(self.parent, text=title, style="Value.TLabel").grid(row=row, column=0, sticky="w")
        ttk.Label(self.parent, text=hint, style="Muted.TLabel", wraplength=820).grid(row=row + 1, column=0, sticky="w", pady=(2, 10))

    def _tree(self, parent: tk.Misc, columns: dict[str, tuple[str, int, bool]], height: int = 14,
              selectmode: str = "browse") -> ttk.Treeview:
        box = ttk.Frame(parent)
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)
        tree = ttk.Treeview(box, columns=list(columns), show="headings", height=height, selectmode=selectmode)
        for key, (label, width, stretch) in columns.items():
            tree.heading(key, text=label)
            tree.column(key, width=width, minwidth=50, stretch=stretch)
        ys = ttk.Scrollbar(box, orient="vertical", command=tree.yview)
        xs = ttk.Scrollbar(box, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        tree.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        tree.tag_configure("odd", background=COLORS["stripe"])
        tree.tag_configure("off", foreground=COLORS["faint"])
        tree.tag_configure("error", foreground=COLORS["danger"])
        tree.tag_configure("warn", foreground=COLORS["warning"])
        tree.tag_configure("info", foreground=COLORS["muted"])
        tree.tag_configure("ok", foreground=COLORS["success"])
        tree.tag_configure("legacy", foreground=COLORS["warning"])
        tree._kiro_box = box  # type: ignore[attr-defined]
        return tree


def _card(parent: tk.Misc, title: str, color: str) -> tuple[tk.Frame, tk.StringVar, tk.StringVar]:
    frame = tk.Frame(parent, background=COLORS["surface"], highlightthickness=1, highlightbackground=COLORS["border"])
    tk.Frame(frame, background=color, height=3).pack(fill="x", side="top")
    value = tk.StringVar(value="—")
    sub = tk.StringVar(value="")
    tk.Label(frame, text=title, background=COLORS["surface"], foreground=COLORS["muted"], anchor="w").pack(fill="x", padx=14, pady=(10, 0))
    tk.Label(frame, textvariable=value, background=COLORS["surface"], foreground=color, anchor="w",
             font=("TkDefaultFont", 22, "bold")).pack(fill="x", padx=14)
    tk.Label(frame, textvariable=sub, background=COLORS["surface"], foreground=COLORS["faint"], anchor="w").pack(fill="x", padx=14, pady=(0, 10))
    return frame, value, sub


# ====================================================================== overview


class OverviewPage(Page):
    def __init__(self, ctl: AIConfigController, parent: ttk.Frame) -> None:
        super().__init__(ctl, parent)
        self._title(0, T("AI 配置总览"), T("Kiro、Claude Code、Codex 的 hook、steering / 规则、skill、MCP、agent。"
                                   "以各工具的原生文件为准，改之前先看 diff，改了有备份可撤销。双击项目进入详情。"))
        cards = ttk.Frame(parent)
        cards.grid(row=2, column=0, sticky="ew", pady=(0, 12))
        self.cards = {}
        for i, (key, title, color) in enumerate((("projects", T("项目"), COLORS["accent"]), ("items", T("配置项"), COLORS["violet"]),
                                                 ("errors", T("错误"), COLORS["danger"]), ("warns", T("注意"), COLORS["warning"]))):
            cards.columnconfigure(i, weight=1, uniform="cards")
            frame, value, sub = _card(cards, title, color)
            frame.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 10, 0))
            self.cards[key] = (value, sub)

        bar = ttk.Frame(parent)
        bar.grid(row=3, column=0, sticky="ew", pady=(0, 8))
        self.show_empty = tk.BooleanVar(value=False)
        ttk.Button(bar, text=T("重新扫描"), style="Accent.TButton", command=lambda: self.refresh(True)).pack(side="left")
        ttk.Checkbutton(bar, text=T("显示空项目"), variable=self.show_empty, command=self._render).pack(side="left", padx=(12, 0))
        ttk.Button(bar, text=T("打开全局配置"), command=lambda: ctl.navigate("ai_global")).pack(side="right")
        self.scan_info = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.scan_info, style="Hint.TLabel").pack(side="right", padx=12)

        self.tree = self._tree(parent, {
            "name": (T("项目"), 170, False), "tools": (T("工具"), 170, False), "hook": ("Hook", 60, False),
            "steering": ("Steering", 74, False), "skill": ("Skill", 60, False), "mcp": ("MCP", 60, False),
            "agent": ("Agent", 64, False), "issues": (T("问题"), 90, False), "root": (T("路径"), 320, True),
        }, height=16)
        self.tree._kiro_box.grid(row=4, column=0, sticky="nsew")  # type: ignore[attr-defined]
        parent.rowconfigure(4, weight=1)
        self.tree.bind("<Double-1>", self._open)
        self.data: dict[str, Any] = {}

    def refresh(self, rescan: bool = False) -> None:
        self.loaded = True
        self.ctl.run(lambda: self.ctl.svc.overview(rescan), self._done, busy=T("正在扫描项目……"))

    def _done(self, data: dict[str, Any]) -> None:
        self.data = data
        self._render()
        st = data.get("status") or {}
        self.scan_info.set(T("扫描目录：%s（%s）") % ("；".join(st.get("roots") or []), st.get("scanned_at") or ""))
        self.ctl.set_status(T("AI 配置：%d 个项目，%d 个全局配置项") % (len(data.get("projects") or []), data.get("global", {}).get("total", 0)))

    def _render(self) -> None:
        data = self.data
        rows = data.get("projects") or []
        g = data.get("global") or {}
        total = g.get("total", 0) + sum(r.get("total", 0) for r in rows)
        errors = (g.get("issues") or {}).get("error", 0) + sum((r.get("issues") or {}).get("error", 0) for r in rows)
        warns = (g.get("issues") or {}).get("warn", 0) + sum((r.get("issues") or {}).get("warn", 0) for r in rows)
        self.cards["projects"][0].set(str(len(rows)))
        self.cards["projects"][1].set(T("其中 %d 个有配置") % len([r for r in rows if not r.get("empty")]))
        self.cards["items"][0].set(str(total))
        self.cards["items"][1].set(T("全局 %d 项") % g.get("total", 0))
        self.cards["errors"][0].set(str(errors))
        self.cards["errors"][1].set(T("会导致出错"))
        self.cards["warns"][0].set(str(warns))
        self.cards["warns"][1].set(T("建议修改"))
        self.ctl.set_badge("ai_problems", str(errors + warns) if errors + warns else "",
                           COLORS["danger"] if errors else COLORS["warning"])
        self.tree.delete(*self.tree.get_children())
        shown = [r for r in rows if self.show_empty.get() or not r.get("empty")]
        for i, r in enumerate(shown):
            counts: dict[str, int] = {}
            for per_tool in (r.get("counts") or {}).values():
                for kind, n in per_tool.items():
                    counts[kind] = counts.get(kind, 0) + n
            iss = r.get("issues") or {}
            issue_text = " ".join(x for x in (
                T("%d 错误") % iss["error"] if iss.get("error") else "", T("%d 注意") % iss["warn"] if iss.get("warn") else "") if x) or "—"
            tags = ["odd"] if i % 2 else []
            if iss.get("error"):
                tags.append("error")
            elif iss.get("warn"):
                tags.append("warn")
            elif r.get("empty"):
                tags.append("off")
            self.tree.insert("", "end", iid=r["id"], tags=tags, values=(
                r.get("name"), _tools_text(r.get("tools") or []) or "—",
                *(counts.get(k, 0) or "" for k in ("hook", "steering", "skill", "mcp", "agent")), issue_text, r.get("root")))

    def _open(self, _event: tk.Event) -> None:
        sel = self.tree.selection()
        if sel:
            self.ctl.open_project(sel[0])


# ====================================================================== items (project / global)


class ItemsPage(Page):
    OWNER_GLOBAL = "global"
    TITLE = ""
    HINT = ""

    def __init__(self, ctl: AIConfigController, parent: ttk.Frame) -> None:
        super().__init__(ctl, parent)
        self.owner = self.OWNER_GLOBAL
        self.items: list[dict[str, Any]] = []
        self._title(0, T(self.TITLE), T(self.HINT))
        bar = ttk.Frame(parent)
        bar.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        self._build_selector(bar)
        self.kind = tk.StringVar(value=T(ALL))
        self.tool = tk.StringVar(value=T(ALL))
        self.query = tk.StringVar()
        ttk.Label(bar, text=T("类型")).pack(side="left", padx=(0, 4))
        kind_box = ttk.Combobox(bar, state="readonly", width=12, textvariable=self.kind,
                                values=[T(ALL)] + [T(KIND_LABEL[k]) for k in KIND_LABEL])
        kind_box.pack(side="left")
        ttk.Label(bar, text=T("工具")).pack(side="left", padx=(10, 4))
        tool_box = ttk.Combobox(bar, state="readonly", width=12, textvariable=self.tool,
                                values=[T(ALL)] + list(TOOL_LABEL.values()))
        tool_box.pack(side="left")
        search = ttk.Entry(bar, textvariable=self.query, width=22)
        search.pack(side="left", padx=(10, 0))
        ttk.Button(bar, text=T("刷新"), command=self.refresh).pack(side="right")
        for widget in (kind_box, tool_box):
            widget.bind("<<ComboboxSelected>>", lambda _e: self._render())
        self.query.trace_add("write", lambda *_: self._render())

        self.tree = self._tree(parent, {
            "state": (T("状态"), 64, False), "kind": (T("类型"), 110, False), "name": (T("名称"), 220, False),
            "tools": (T("工具"), 150, False), "scope": (T("层级"), 60, False), "summary": (T("说明"), 300, True),
        }, height=13)
        self.tree._kiro_box.grid(row=3, column=0, sticky="nsew")  # type: ignore[attr-defined]
        parent.rowconfigure(3, weight=1)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._show_detail())
        self.tree.bind("<Double-1>", lambda _e: self._open_file())

        actions = ttk.Frame(parent)
        actions.grid(row=4, column=0, sticky="ew", pady=(10, 6))
        ttk.Button(actions, text=T("启用"), style="Accent.TButton", command=lambda: self._toggle(True)).pack(side="left")
        ttk.Button(actions, text=T("停用"), command=lambda: self._toggle(False)).pack(side="left", padx=(8, 0))
        ttk.Button(actions, text=T("迁移成 v1"), command=self._migrate_one).pack(side="left", padx=(8, 0))
        ttk.Button(actions, text=T("全部旧格式迁移成 v1"), command=self._migrate_all).pack(side="left", padx=(8, 0))
        ttk.Button(actions, text=T("打开所在目录"), style="Ghost.TButton", command=self._open_dir).pack(side="right")
        ttk.Button(actions, text=T("打开文件"), command=self._open_file).pack(side="right", padx=(0, 8))
        self.detail = tk.Text(parent, height=7, wrap="word")
        self.detail.grid(row=5, column=0, sticky="ew")
        self.detail.configure(state="disabled")
        self.issue_info = tk.StringVar(value="")
        ttk.Label(parent, textvariable=self.issue_info, style="Hint.TLabel", wraplength=820).grid(row=6, column=0, sticky="w", pady=(6, 0))

    def _build_selector(self, bar: ttk.Frame) -> None:
        pass

    def _load(self) -> dict[str, Any]:
        return self.ctl.svc.global_view()

    def refresh(self) -> None:
        self.loaded = True
        self.ctl.run(self._load, self._done, busy=T("正在读取配置……"))

    def _done(self, data: dict[str, Any]) -> None:
        self.items = data.get("items") or []
        issues = data.get("issues") or []
        levels = {"error": 0, "warn": 0, "info": 0}
        for i in issues:
            levels[i.get("level", "info")] = levels.get(i.get("level", "info"), 0) + 1
        self.issue_info.set(T("检查结果：%d 个错误，%d 个注意，%d 个提示（详情见「问题检查」）") % (levels["error"], levels["warn"], levels["info"]))
        self._render()
        self.ctl.set_status(T("已读取 %d 个配置项") % len(self.items))

    def _match(self, it: dict[str, Any]) -> bool:
        kind = self.kind.get()
        if kind != T(ALL) and T(KIND_LABEL.get(it.get("kind"), "")) != kind:
            return False
        tool = self.tool.get()
        if tool != T(ALL) and tool not in [TOOL_LABEL.get(t, t) for t in it.get("tools") or []]:
            return False
        q = self.query.get().strip().lower()
        if q and q not in ("%s %s %s" % (it.get("name"), it.get("summary"), it.get("path"))).lower():
            return False
        return True

    def _render(self) -> None:
        self.tree.delete(*self.tree.get_children())
        for i, it in enumerate(x for x in self.items if self._match(x)):
            if it.get("problem"):
                state, tag = T("出错"), "error"
            elif it.get("shadowed_by"):
                state, tag = T("被覆盖"), "off"
            elif it.get("enabled") is False:
                state, tag = T("停用"), "off"
            else:
                state, tag = T("启用"), "ok"
            tags = [tag] + (["legacy"] if it.get("legacy") else []) + (["odd"] if i % 2 else [])
            name = it.get("name") or ""
            if it.get("legacy"):
                name += T("（旧格式）")
            self.tree.insert("", "end", iid=it["id"], tags=tags, values=(
                state, T(KIND_LABEL.get(it.get("kind"), it.get("kind"))), name, _tools_text(it.get("tools") or []),
                T(SCOPE_LABEL.get(it.get("scope"), it.get("scope"))), it.get("problem") or it.get("summary") or ""))

    def _selected(self) -> dict[str, Any] | None:
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo(T("Kiro 配置管理"), T("先在列表里选中一项"), parent=self.ctl.root)
            return None
        return next((x for x in self.items if x["id"] == sel[0]), None)

    def _show_detail(self) -> None:
        sel = self.tree.selection()
        it = next((x for x in self.items if sel and x["id"] == sel[0]), None)
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        if it is not None:
            lines = [T("文件：%s%s") % (it.get("path"), ("  #" + it["key"]) if it.get("key") else "")]
            for note in it.get("notes") or []:
                lines.append("• " + note)
            if it.get("secrets"):
                lines.append(T("• 含密钥（已打码）：%s") % "、".join(it["secrets"]))
            detail = {k: v for k, v in (it.get("detail") or {}).items() if v not in (None, "", [], {})}
            if detail:
                lines.append(json.dumps(detail, ensure_ascii=False, indent=2))
            self.detail.insert("1.0", "\n".join(lines))
        self.detail.configure(state="disabled")

    def _owner_for(self, it: dict[str, Any]) -> str:
        return self.OWNER_GLOBAL if it.get("scope") == "global" else self.owner

    def _toggle(self, enabled: bool) -> None:
        it = self._selected()
        if it is None:
            return
        owner = self._owner_for(it)
        self.ctl.write_flow("%s「%s」" % (T("启用") if enabled else T("停用"), it.get("name")),
                            lambda dry: self.ctl.svc.toggle(owner, it["id"], enabled, dry_run=dry), lambda _r: self.refresh())

    def _migrate_one(self) -> None:
        it = self._selected()
        if it is None:
            return
        if not it.get("legacy"):
            messagebox.showinfo(T("Kiro 配置管理"), T("只有旧格式 .kiro.hook 需要迁移"), parent=self.ctl.root)
            return
        owner = self._owner_for(it)
        self.ctl.write_flow(T("迁移「%s」成 v1") % it.get("name"),
                            lambda dry: self.ctl.svc.migrate(owner, it["id"], dry_run=dry), lambda _r: self.refresh())

    def _migrate_all(self) -> None:
        owner = self.owner
        self.ctl.write_flow(T("全部旧格式 hook 迁移成 v1"), lambda dry: self.ctl.svc.migrate_all(owner, dry_run=dry),
                            lambda _r: self.refresh())

    def _open_file(self) -> None:
        it = self._selected()
        if it is not None:
            try:
                open_path(it["path"])
            except OSError as exc:
                self.ctl.show_error(exc)

    def _open_dir(self) -> None:
        it = self._selected()
        if it is not None:
            try:
                open_path(Path(it["path"]).parent)
            except OSError as exc:
                self.ctl.show_error(exc)


class GlobalItemsPage(ItemsPage):
    TITLE = "全局配置"
    HINT = "~/.kiro、~/.claude（含 ~/.claude.json，只读）、~/.codex 里对所有项目生效的配置。"


class ProjectItemsPage(ItemsPage):
    TITLE = "项目配置"
    HINT = "项目自己的配置加上全局配置，也就是这个项目实际生效的全部内容；同名时以项目为准，全局那一项显示「被覆盖」。"

    def __init__(self, ctl: AIConfigController, parent: ttk.Frame) -> None:
        self.projects: list[dict[str, Any]] = []
        self._pending: str | None = None
        super().__init__(ctl, parent)
        self.owner = ""

    def _build_selector(self, bar: ttk.Frame) -> None:
        self.project_var = tk.StringVar()
        ttk.Label(bar, text=T("项目")).pack(side="left", padx=(0, 4))
        self.project_box = ttk.Combobox(bar, state="readonly", width=26, textvariable=self.project_var)
        self.project_box.pack(side="left", padx=(0, 12))
        self.project_box.bind("<<ComboboxSelected>>", lambda _e: self._project_changed())

    def select_project(self, pid: str) -> None:
        self._pending = pid
        if self.projects:
            self._apply_pending()
        elif not self.loaded:
            self.refresh()

    def _apply_pending(self) -> None:
        pid = self._pending
        self._pending = None
        match = next((i for i, p in enumerate(self.projects) if p["id"] == pid), None)
        if match is not None:
            self.project_box.current(match)
            self._project_changed()

    def refresh(self) -> None:
        self.loaded = True
        if not self.projects:
            self.ctl.run(lambda: [p.to_dict() for p in self.ctl.svc.projects()], self._projects_done, busy=T("正在扫描项目……"))
            return
        if self.owner:
            super().refresh()

    def _projects_done(self, projects: list[dict[str, Any]]) -> None:
        self.projects = projects
        self.project_box.configure(values=["%s  —  %s" % (p["name"], p["root"]) for p in projects])
        if self._pending:
            self._apply_pending()
        elif projects and not self.owner:
            self.project_box.current(0)
            self._project_changed()
        elif not projects:
            self.ctl.set_status(T("没有找到项目：到「扫描设置」里加扫描目录"))

    def _project_changed(self) -> None:
        index = self.project_box.current()
        if 0 <= index < len(self.projects):
            self.owner = self.projects[index]["id"]
            ItemsPage.refresh(self)

    def _load(self) -> dict[str, Any]:
        return self.ctl.svc.project_view(self.owner)

    def _migrate_all(self) -> None:
        if not self.owner:
            return
        super()._migrate_all()


# ====================================================================== problems


class ProblemsPage(Page):
    def __init__(self, ctl: AIConfigController, parent: ttk.Frame) -> None:
        super().__init__(ctl, parent)
        self._title(0, T("问题检查"), T("文件读不了、旧格式 hook、trigger 拼错、脚本不存在、Windows 上用 python3、"
                                 "steering 缺 fileMatchPattern、SKILL.md 没写 description、明文密钥等。"))
        bar = ttk.Frame(parent)
        bar.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        ttk.Button(bar, text=T("重新检查"), style="Accent.TButton", command=self.refresh).pack(side="left")
        self.only = tk.StringVar(value=T(ALL))
        box = ttk.Combobox(bar, state="readonly", width=10, textvariable=self.only, values=[T(ALL), T("错误"), T("注意"), T("提示")])
        box.pack(side="left", padx=(12, 0))
        box.bind("<<ComboboxSelected>>", lambda _e: self._render())
        self.counts = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.counts, style="Muted.TLabel").pack(side="left", padx=12)
        ttk.Button(bar, text=T("打开文件"), command=self._open).pack(side="right")
        ttk.Button(bar, text=T("进入项目"), style="Ghost.TButton", command=self._goto).pack(side="right", padx=(0, 8))
        self.tree = self._tree(parent, {
            "level": (T("级别"), 60, False), "project": (T("项目"), 150, False), "message": (T("说明"), 440, True),
            "fix": (T("可修复"), 80, False), "path": (T("文件"), 280, True),
        }, height=18)
        self.tree._kiro_box.grid(row=3, column=0, sticky="nsew")  # type: ignore[attr-defined]
        parent.rowconfigure(3, weight=1)
        self.tree.bind("<Double-1>", lambda _e: self._open())
        self.issues: list[dict[str, Any]] = []

    def refresh(self) -> None:
        self.loaded = True
        self.ctl.run(self.ctl.svc.problems, self._done, busy=T("正在检查……"))

    def _done(self, data: dict[str, Any]) -> None:
        self.issues = data.get("issues") or []
        c = data.get("counts") or {}
        self.counts.set(T("%d 个错误 · %d 个注意 · %d 个提示") % (c.get("error", 0), c.get("warn", 0), c.get("info", 0)))
        self.ctl.set_badge("ai_problems", str(c.get("error", 0) + c.get("warn", 0)) if c.get("error", 0) + c.get("warn", 0) else "",
                           COLORS["danger"] if c.get("error") else COLORS["warning"])
        self._render()
        self.ctl.set_status(T("检查完成：%s") % self.counts.get())

    def _render(self) -> None:
        self.tree.delete(*self.tree.get_children())
        want = {T("错误"): "error", T("注意"): "warn", T("提示"): "info"}.get(self.only.get())
        order = {"error": 0, "warn": 1, "info": 2}
        rows = sorted((i for i in self.issues if not want or i.get("level") == want), key=lambda i: order.get(i.get("level"), 3))
        for n, i in enumerate(rows):
            self.tree.insert("", "end", iid=str(n), tags=[i.get("level", "info")] + (["odd"] if n % 2 else []), values=(
                T(LEVEL_LABEL.get(i.get("level"), i.get("level"))), i.get("project_name") or "", i.get("message"),
                T("可一键修复") if i.get("fix") else "", i.get("path")))
        self._rows = rows

    def _current(self) -> dict[str, Any] | None:
        sel = self.tree.selection()
        return self._rows[int(sel[0])] if sel else None

    def _open(self) -> None:
        issue = self._current()
        if issue and issue.get("path"):
            try:
                open_path(issue["path"] if Path(issue["path"]).exists() else Path(issue["path"]).parent)
            except OSError as exc:
                self.ctl.show_error(exc)

    def _goto(self) -> None:
        issue = self._current()
        if not issue:
            return
        if issue.get("project") in (None, "global"):
            self.ctl.navigate("ai_global")
        else:
            self.ctl.open_project(issue["project"])


# ====================================================================== cross-tool migration


class MigratePage(Page):
    SOURCE_KEYS = [crossmigrate.ALL_SOURCES] + list(crossmigrate.SOURCES)

    def __init__(self, ctl: AIConfigController, parent: ttk.Frame) -> None:
        super().__init__(ctl, parent)
        self._title(0, T("迁移到 Kiro"), T("把 Claude Code、OpenAI Codex、Google Antigravity、GitHub Copilot CLI、DeepSeek Harness、goose、"
                                    "MiMo Code、OpenCode、Pi（或任意目录）里的规则、Skill、MCP、Hook、Agent 转成 Kiro 的格式。"
                                    "不需要安装这些工具，只读取它们留在本机的配置文件，不会改动它们；写入 Kiro 前先看 diff，可撤销。"))
        form = ttk.LabelFrame(parent, text=T("迁移来源"), padding=12)
        form.grid(row=2, column=0, sticky="ew")
        form.columnconfigure(1, weight=1)
        ttk.Label(form, text=T("来源工具")).grid(row=0, column=0, sticky="w", padx=(0, 10))
        self.source_var = tk.StringVar()
        self.source_box = ttk.Combobox(form, state="readonly", textvariable=self.source_var, width=40)
        self.source_box.grid(row=0, column=1, sticky="w")
        self.source_box.bind("<<ComboboxSelected>>", lambda _e: self._source_changed())
        self.detect_info = tk.StringVar(value="")
        ttk.Label(form, textvariable=self.detect_info, style="Hint.TLabel").grid(row=0, column=2, sticky="w", padx=(12, 0))
        ttk.Label(form, text=T("迁移范围")).grid(row=1, column=0, sticky="w", pady=(10, 0), padx=(0, 10))
        self.scope_var = tk.StringVar()
        self.scope_box = ttk.Combobox(form, state="readonly", textvariable=self.scope_var)
        self.scope_box.grid(row=1, column=1, columnspan=2, sticky="ew", pady=(10, 0))
        self.scope_box.bind("<<ComboboxSelected>>", lambda _e: self._detect())
        ttk.Label(form, text=T("来源目录")).grid(row=2, column=0, sticky="w", pady=(8, 0), padx=(0, 10))
        folder_row = ttk.Frame(form)
        folder_row.grid(row=2, column=1, columnspan=2, sticky="ew", pady=(8, 0))
        folder_row.columnconfigure(0, weight=1)
        self.folder = tk.StringVar()
        self.folder_entry = ttk.Entry(folder_row, textvariable=self.folder)
        self.folder_entry.grid(row=0, column=0, sticky="ew")
        ttk.Button(folder_row, text=T("选择…"), command=self._browse).grid(row=0, column=1, padx=(8, 0))
        self.folder_hint = tk.StringVar()
        ttk.Label(form, textvariable=self.folder_hint, style="Hint.TLabel", wraplength=760).grid(row=3, column=1, columnspan=2, sticky="w", pady=(2, 0))
        kinds = ttk.Frame(form)
        kinds.grid(row=4, column=0, columnspan=3, sticky="w", pady=(10, 0))
        self.kind_vars = {k: tk.BooleanVar(value=True) for k in crossmigrate.KINDS}
        for k in crossmigrate.KINDS:
            ttk.Checkbutton(kinds, text=T(crossmigrate.KIND_LABEL[k]), variable=self.kind_vars[k]).pack(side="left", padx=(0, 14))
        self.overwrite = tk.BooleanVar(value=False)
        ttk.Checkbutton(kinds, text=T("覆盖 Kiro 里内容不同的同名项"), variable=self.overwrite,
                        command=lambda: self.tree.selection_set([c.id for c in self.cands if self._movable(c)])).pack(side="left", padx=(10, 0))
        ttk.Button(form, text=T("扫描可迁移内容"), style="Accent.TButton", command=self._scan).grid(row=5, column=0, columnspan=3, sticky="w", pady=(12, 0))

        self.tree = self._tree(parent, {
            "tool": (T("工具"), 130, False), "kind": (T("类型"), 100, False), "name": (T("名称"), 190, False), "state": (T("状态"), 112, False),
            "target": (T("写到 Kiro"), 280, True), "source": (T("来源"), 280, True),
        }, height=10, selectmode="extended")
        self.tree._kiro_box.grid(row=3, column=0, sticky="nsew", pady=(12, 0))  # type: ignore[attr-defined]
        parent.rowconfigure(3, weight=1)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._show_notes())
        actions = ttk.Frame(parent)
        actions.grid(row=4, column=0, sticky="ew", pady=(10, 6))
        ttk.Button(actions, text=T("预览并迁移选中项"), style="Accent.TButton", command=self._apply).pack(side="left")
        ttk.Button(actions, text=T("全选"), command=self._select_movable).pack(side="left", padx=(8, 0))
        ttk.Button(actions, text=T("全不选"), style="Ghost.TButton", command=lambda: self.tree.selection_set(())).pack(side="left", padx=(8, 0))
        ttk.Button(actions, text=T("查看差异"), command=self._show_diff).pack(side="left", padx=(8, 0))
        self.summary = tk.StringVar(value="")
        ttk.Label(actions, textvariable=self.summary, style="Muted.TLabel").pack(side="right")
        self.notes = tk.Text(parent, height=5, wrap="word")
        self.notes.grid(row=5, column=0, sticky="ew")
        self.notes.configure(state="disabled")
        self.cands: list[crossmigrate.Candidate] = []
        self.projects: list[dict[str, Any]] = []
        self.detected: dict[str, bool] = {}
        self._plan_owner: Path | None = None
        self._render_sources()
        self.source_box.current(0)
        self._source_changed()

    # sources ---------------------------------------------------------------
    def _source_key(self) -> str:
        index = self.source_box.current()
        return self.SOURCE_KEYS[index] if 0 <= index < len(self.SOURCE_KEYS) else crossmigrate.ALL_SOURCES

    def _render_sources(self) -> None:
        labels = []
        for key in self.SOURCE_KEYS:
            if key == crossmigrate.ALL_SOURCES:
                n = sum(1 for v in self.detected.values() if v)
                labels.append(T("全部（本机检测到的 %d 个工具）") % n if self.detected else T("全部（本机检测到的工具）"))
                continue
            label = T(crossmigrate.SOURCES[key]["label"])
            if key != "custom" and self.detected:
                label += T("   ✓ 有配置") if self.detected.get(key) else T("   · 未找到")
            labels.append(label)
        current = self.source_box.current()
        self.source_box.configure(values=labels)
        if 0 <= current < len(labels):
            self.source_box.current(current)

    def _detect(self) -> None:
        owner, home = self._owner_root(), self.ctl.svc.home

        def done(found: dict[str, bool]) -> None:
            self.detected = found
            self._render_sources()
            hits = [T(crossmigrate.SOURCES[k]["label"]) for k, v in found.items() if v]
            self.detect_info.set(T("检测到：%s") % (T("、").join(hits) if hits else T("无")))

        self.ctl.run(lambda: crossmigrate.detect(owner, home), done)

    def refresh(self) -> None:
        self.loaded = True
        self.ctl.run(lambda: [p.to_dict() for p in self.ctl.svc.projects()], self._projects_done, busy=T("正在扫描项目……"))

    def _projects_done(self, projects: list[dict[str, Any]]) -> None:
        self.projects = projects
        values = [T("全局（写到 ~/.kiro）")] + [T("项目：%s  —  %s") % (p["name"], p["root"]) for p in projects]
        current = self.scope_box.current()
        self.scope_box.configure(values=values)
        self.scope_box.current(current if 0 <= current < len(values) else 0)
        self._detect()
        self.ctl.set_status(T("选好来源和范围后点「扫描可迁移内容」"))

    def _owner_root(self) -> Path | None:
        index = self.scope_box.current()
        if index <= 0 or index - 1 >= len(self.projects):
            return None
        return Path(self.projects[index - 1]["root"])

    def _source_changed(self) -> None:
        src = self._source_key()
        if src == crossmigrate.ALL_SOURCES:
            self.folder_hint.set(T("自动扫描本机所有能找到配置的工具；同一个 MCP 服务器或同一个目标文件只列一次"))
            self.folder_entry.configure(state="disabled")
            return
        self.folder_entry.configure(state="normal")
        info = crossmigrate.SOURCES[src]
        if src == "custom":
            self.folder_hint.set(T("必填：要导入的目录（里面可以有 AGENTS.md、rules/、skills/<名>/SKILL.md、mcp.json、opencode.json、"
                                 "config.yaml、cordis.patch.yml、settings.json、agents/）"))
        else:
            self.folder_hint.set(T("留空即可：全局读取 %s；项目里读取 %s。配置放在别处时可以选目录") % (T(info["global"]), T(info["project"])))

    def _browse(self) -> None:
        path = filedialog.askdirectory(parent=self.ctl.root, title=T("选择要导入的目录"))
        if path:
            self.folder.set(path)

    # scan / apply ------------------------------------------------------------
    def _scan(self) -> None:
        kinds = [k for k, v in self.kind_vars.items() if v.get()]
        if not kinds:
            messagebox.showinfo(T("迁移到 Kiro"), T("至少勾选一类"), parent=self.ctl.root)
            return
        src, owner = self._source_key(), self._owner_root()
        folder = (self.folder.get().strip() or None) if src != crossmigrate.ALL_SOURCES else None
        home = self.ctl.svc.home
        self._plan_owner = owner
        self.ctl.run(lambda: crossmigrate.plan(src, owner, home, kinds, folder), self._scan_done, busy=T("正在扫描可迁移内容……"))

    def _movable(self, c: crossmigrate.Candidate) -> bool:
        if c.info_only or (c.exists and c.same):
            return False
        return not c.exists or self.overwrite.get()

    def _select_movable(self) -> None:
        self.tree.selection_set([c.id for c in self.cands if not c.info_only and not (c.exists and c.same)])

    @staticmethod
    def _state(c: crossmigrate.Candidate) -> tuple[str, str]:
        if c.info_only:
            return T("无需迁移"), "off"
        if not c.exists:
            return T("新建"), "ok"
        if c.same:
            return T("内容相同"), "off"
        return T("内容不同"), "warn"

    def _show_diff(self) -> None:
        sel = self.tree.selection()
        c = next((x for x in self.cands if sel and x.id == sel[0]), None)
        if c is None or c.info_only:
            messagebox.showinfo(T("迁移到 Kiro"), T("先选中一个已存在的项目"), parent=self.ctl.root)
            return
        if c.exists and c.same:
            messagebox.showinfo(T("迁移到 Kiro"), T("「%s」和 Kiro 里现有的一样") % c.name, parent=self.ctl.root)
            return
        owner, home = self._plan_owner, self.ctl.svc.home

        def work() -> dict[str, Any]:
            changes, copies, notes = crossmigrate.changes_for([c], owner, home, overwrite=True)
            previews = preview(changes) if changes else []
            previews += [{"path": d, "op": "create", "diff": T("（按原样复制 %s）") % s, "stale": False, "exists": False}
                         for s, d in copies if not Path(d).exists()]
            return {"preview": previews, "notes": notes}

        self.ctl.run(work, lambda r: DiffDialog(self.ctl.root, T("「%s」与 Kiro 现有版本的差异") % c.name, r, None),
                     busy=T("正在生成预览……"))

    def _scan_done(self, cands: list[crossmigrate.Candidate]) -> None:
        self.cands = cands
        self.tree.delete(*self.tree.get_children())
        movable = []
        for i, c in enumerate(cands):
            state, tag = self._state(c)
            self.tree.insert("", "end", iid=c.id, tags=[tag] + (["odd"] if i % 2 else []), values=(
                T(crossmigrate.SOURCES.get(c.tool, {}).get("label", c.tool)), T(crossmigrate.KIND_LABEL.get(c.kind, c.kind)),
                c.name, state, c.target, c.source))
            if self._movable(c):
                movable.append(c.id)
        self.tree.selection_set(movable)
        src = self._source_key()
        label = T("全部工具") if src == crossmigrate.ALL_SOURCES else T(crossmigrate.SOURCES[src]["label"])
        real = [c for c in cands if not c.info_only]
        self.summary.set(T("找到 %d 项：新建 %d，内容不同 %d，内容相同 %d") % (
            len(real), len([c for c in real if not c.exists]), len([c for c in real if c.exists and not c.same]),
            len([c for c in real if c.exists and c.same])))
        self.ctl.set_status(T("%s：找到 %d 项可迁移的内容") % (label, len(cands)) if cands else T("%s：这个范围里没找到可迁移的内容") % label)

    def _show_notes(self) -> None:
        sel = set(self.tree.selection())
        lines = []
        for c in self.cands:
            if c.id in sel and c.notes:
                lines += ["%s：%s" % (c.name, n) for n in c.notes]
        self.notes.configure(state="normal")
        self.notes.delete("1.0", "end")
        self.notes.insert("1.0", "\n".join(lines) or T("选中的项目没有需要特别注意的地方。"))
        self.notes.configure(state="disabled")

    def _apply(self) -> None:
        sel = set(self.tree.selection())
        picked = [c for c in self.cands if c.id in sel and not c.info_only]
        if not picked:
            messagebox.showinfo(T("迁移到 Kiro"), T("先扫描，再选中要迁移的项目"), parent=self.ctl.root)
            return
        owner, home, overwrite = self._plan_owner, self.ctl.svc.home, self.overwrite.get()
        tools = sorted({T(crossmigrate.SOURCES.get(c.tool, {}).get("label", c.tool)) for c in picked})
        label = T("从 %s 迁移 %d 项到 Kiro") % ("、".join(tools), len(picked))

        def plan(dry: bool) -> dict[str, Any]:
            changes, copies, notes = crossmigrate.changes_for(picked, owner, home, overwrite=overwrite)
            if not changes and not copies:
                return {"preview": [], "notes": notes, "unchanged": True}
            out = self.ctl.svc._run(changes, label, dry, {"notes": notes}) if changes else {"preview": [], "notes": notes}
            if dry and copies and not changes:
                out["preview"] = [{"path": dst, "op": "create", "diff": T("（按原样复制 %s）") % src, "stale": False, "exists": False}
                                  for src, dst in copies]
            if not dry:
                out["copied"] = crossmigrate.copy_files(copies)
                if not changes:
                    out["applied"] = {"label": label, "files": [{"path": d} for _s, d in copies]}
            return out

        def after(result: dict[str, Any]) -> None:
            copied = result.get("copied") or 0
            if copied:
                self.ctl.set_status(T("%s；另外复制了 %d 个脚本 / 资源文件") % (label, copied))
            self.ctl.refresh_all()
            self.loaded = True
            self._scan()

        self.ctl.write_flow(label, plan, after)


# ====================================================================== MCP Hub


class HubPage(Page):
    def __init__(self, ctl: AIConfigController, parent: ttk.Frame) -> None:
        super().__init__(ctl, parent)
        self._title(0, "MCP Hub", T("所有 Kiro / KiroCrew 会话共用一份 MCP 服务器：stdio 服务器只跑一份，懒启动、闲置自动停，"
                                "能省下大量进程和内存。你维护 ~/.kiro/settings/all-mcp.json，mcp.json 由它生成。"))
        cards = ttk.Frame(parent)
        cards.grid(row=2, column=0, sticky="ew", pady=(0, 12))
        self.cards = {}
        for i, (key, title, color) in enumerate((("mode", T("模式"), COLORS["accent"]), ("hub", T("Hub 进程"), COLORS["success"]),
                                                 ("servers", T("服务器"), COLORS["violet"]), ("autostart", T("开机自启"), COLORS["pink"]))):
            cards.columnconfigure(i, weight=1, uniform="hub")
            frame, value, sub = _card(cards, title, color)
            frame.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 10, 0))
            self.cards[key] = (value, sub)
        bar = ttk.Frame(parent)
        bar.grid(row=3, column=0, sticky="ew", pady=(0, 8))
        ttk.Button(bar, text=T("一键切到 Hub"), style="Accent.TButton", command=lambda: self._plan("on")).pack(side="left")
        ttk.Button(bar, text=T("同步"), command=lambda: self._plan("sync")).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text=T("还原直连"), command=lambda: self._plan("off")).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text=T("刷新"), style="Ghost.TButton", command=self.refresh).pack(side="right")
        ttk.Button(bar, text=T("进程内存"), style="Ghost.TButton", command=self._memory).pack(side="right", padx=(0, 8))
        bar2 = ttk.Frame(parent)
        bar2.grid(row=4, column=0, sticky="ew", pady=(0, 8))
        for text, action in ((T("启动 Hub"), "start"), (T("停止 Hub"), "stop"), (T("重新加载"), "reload"),
                             (T("开机自启：开"), "autostart-on"), (T("开机自启：关"), "autostart-off")):
            ttk.Button(bar2, text=text, command=lambda a=action: self._ctl(a)).pack(side="left", padx=(0, 8))
        ttk.Button(bar2, text=T("重启选中的服务器"), style="Ghost.TButton", command=lambda: self._ctl("restart", True)).pack(side="right")
        self.tree = self._tree(parent, {
            "name": (T("服务器"), 170, False), "via": (T("走 Hub"), 70, False), "state": (T("状态"), 80, False),
            "tools": (T("工具"), 60, False), "calls": (T("调用"), 60, False), "note": (T("说明"), 220, True), "command": (T("命令"), 300, True),
        }, height=12)
        self.tree._kiro_box.grid(row=5, column=0, sticky="nsew")  # type: ignore[attr-defined]
        parent.rowconfigure(5, weight=1)
        self.info = tk.StringVar(value="")
        ttk.Label(parent, textvariable=self.info, style="Hint.TLabel", wraplength=820).grid(row=6, column=0, sticky="w", pady=(6, 0))
        self.data: dict[str, Any] = {}

    def refresh(self) -> None:
        self.loaded = True
        self.ctl.run(self.ctl.svc.hub_view, self._done, busy=T("正在读取 MCP Hub 状态……"))

    def _done(self, data: dict[str, Any]) -> None:
        self.data = data
        active = data.get("active")
        hub = data.get("hub") or None
        servers = data.get("servers") or []
        self.cards["mode"][0].set("Hub" if active else T("直连"))
        self.cards["mode"][1].set("all-mcp.json：%s" % (T("有") if data.get("has_all") else T("没有")))
        self.cards["hub"][0].set(T("运行中") if hub else T("未运行"))
        self.cards["hub"][1].set(T("端口 %s") % data.get("port", "—"))
        self.cards["servers"][0].set(str(len(servers)))
        self.cards["servers"][1].set(T("走 Hub %d 个") % len([s for s in servers if s.get("served")]))
        self.cards["autostart"][0].set(T("已开启") if data.get("autostart") else T("未开启"))
        self.cards["autostart"][1].set(T("登录 Windows 时启动 Hub"))
        self.tree.delete(*self.tree.get_children())
        for i, s in enumerate(servers):
            state = s.get("state") or (T("停用") if s.get("disabled") else (T("待命") if s.get("served") else T("直连")))
            tag = "off" if s.get("disabled") else ("error" if s.get("last_error") else ("ok" if s.get("served") else "info"))
            note = s.get("last_error") or s.get("direct_reason") or s.get("suggest_direct") or ""
            self.tree.insert("", "end", iid=s["name"], tags=[tag] + (["odd"] if i % 2 else []), values=(
                s["name"], T("是") if s.get("served") else T("否"), state, s.get("tools") or "", s.get("calls") or "", note, s.get("command")))
        problems = list(data.get("problems") or [])
        if data.get("drift"):
            problems.append(T("mcp.json 和 all-mcp.json 对不上：点「同步」把 Kiro 界面里的改动收回 all-mcp.json"))
        self.info.set(T("Python：%s    脚本：%s%s") % (data.get("python") or T("没找到装了 mcp 包的 Python（pip install mcp）"),
                                               data.get("script"), ("\n" + "；".join(problems)) if problems else ""))
        self.ctl.set_status(T("MCP Hub：%s 模式，%d 个服务器") % ("Hub" if active else T("直连"), len(servers)))

    def _plan(self, action: str) -> None:
        title = {"on": T("一键切到 Hub"), "sync": T("同步 Kiro 界面里的改动"), "off": T("还原直连")}[action]
        self.ctl.write_flow(title, lambda dry: self.ctl.svc.hub_plan(action, dry_run=dry), self._after_plan)

    def _after_plan(self, result: dict[str, Any]) -> None:
        hub = result.get("hub") or {}
        if hub and not hub.get("ok", True):
            messagebox.showwarning("MCP Hub", hub.get("error") or T("Hub 没有启动起来"), parent=self.ctl.root)
        if result.get("rolled_back"):
            messagebox.showwarning("MCP Hub", T("Hub 没启动起来，mcp.json 已经自动改回直连"), parent=self.ctl.root)
        self.refresh()

    def _ctl(self, action: str, need_server: bool = False) -> None:
        name = None
        if need_server:
            sel = self.tree.selection()
            if not sel:
                messagebox.showinfo("MCP Hub", T("先选中一个服务器"), parent=self.ctl.root)
                return
            name = sel[0]

        def done(result: dict[str, Any]) -> None:
            if isinstance(result, dict) and result.get("ok") is False:
                messagebox.showwarning("MCP Hub", result.get("error") or T("没有成功"), parent=self.ctl.root)
            self.refresh()

        self.ctl.run(lambda: self.ctl.svc.hub_ctl(action, name), done, busy=T("正在执行……"))

    def _memory(self) -> None:
        def done(data: dict[str, Any]) -> None:
            TextDialog(self.ctl.root, T("MCP 进程内存"), json.dumps(data, ensure_ascii=False, indent=2))
            self.ctl.set_status(T("已统计 MCP 进程内存"))

        self.ctl.run(self.ctl.svc.hub_memory, done, busy=T("正在统计 MCP 进程……"))


# ====================================================================== history


class HistoryPage(Page):
    def __init__(self, ctl: AIConfigController, parent: ttk.Frame) -> None:
        super().__init__(ctl, parent)
        self._title(0, T("修改记录"), T("这里和 KiroCrew 应用、ksm 命令行写过的每一次修改都在这里，可以撤销（文件之后又被改过的不能直接撤销）。"))
        bar = ttk.Frame(parent)
        bar.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        ttk.Button(bar, text=T("撤销选中的修改"), style="Accent.TButton", command=self._undo).pack(side="left")
        ttk.Button(bar, text=T("刷新"), style="Ghost.TButton", command=self.refresh).pack(side="right")
        self.tree = self._tree(parent, {
            "at": (T("时间"), 150, False), "label": (T("说明"), 380, True), "files": (T("文件"), 60, False), "state": (T("状态"), 80, False),
        }, height=14)
        self.tree._kiro_box.grid(row=3, column=0, sticky="nsew")  # type: ignore[attr-defined]
        parent.rowconfigure(3, weight=1)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._detail())
        self.detail = tk.Text(parent, height=6, wrap="none")
        self.detail.grid(row=4, column=0, sticky="ew", pady=(8, 0))
        self.detail.configure(state="disabled")
        self.rows: list[dict[str, Any]] = []

    def refresh(self) -> None:
        self.loaded = True
        self.ctl.run(self.ctl.svc.history, self._done, busy=T("正在读取修改记录……"))

    def _done(self, data: dict[str, Any]) -> None:
        self.rows = data.get("changes") or []
        self.tree.delete(*self.tree.get_children())
        for i, r in enumerate(self.rows):
            self.tree.insert("", "end", iid=r["id"], tags=(["off"] if r.get("undone") else []) + (["odd"] if i % 2 else []),
                             values=(r.get("at"), r.get("label"), len(r.get("files") or []), T("已撤销") if r.get("undone") else ""))
        self.ctl.set_status(T("共 %d 次修改") % len(self.rows))

    def _detail(self) -> None:
        sel = self.tree.selection()
        r = next((x for x in self.rows if sel and x["id"] == sel[0]), None)
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        if r:
            ops = {"create": T("新建"), "delete": T("删除"), "edit": T("修改"), "undo": T("撤销")}
            self.detail.insert("1.0", "\n".join("%s  %s" % (ops.get(f.get("op"), f.get("op")), f.get("path")) for f in r.get("files") or []))
        self.detail.configure(state="disabled")

    def _undo(self) -> None:
        sel = self.tree.selection()
        r = next((x for x in self.rows if sel and x["id"] == sel[0]), None)
        if r is None:
            return
        if r.get("undone"):
            messagebox.showinfo(T("修改记录"), T("这次修改已经撤销过了"), parent=self.ctl.root)
            return
        if not messagebox.askyesno(T("撤销修改"), T("把「%s」涉及的 %d 个文件改回修改前的样子？") % (r.get("label"), len(r.get("files") or [])),
                                   parent=self.ctl.root):
            return

        def done(_result: dict[str, Any]) -> None:
            self.ctl.set_status(T("已撤销：%s") % r.get("label"))
            self.ctl.refresh_all()
            self.refresh()

        self.ctl.run(lambda: self.ctl.svc.undo(r["id"]), done, busy=T("正在撤销……"))


# ====================================================================== settings


class SettingsPage(Page):
    def __init__(self, ctl: AIConfigController, parent: ttk.Frame) -> None:
        super().__init__(ctl, parent)
        self._title(0, T("扫描设置"), T("在哪些目录里找项目（有 .kiro、.claude、.codex、.agents、AGENTS.md、CLAUDE.md、.mcp.json 的目录算项目）。"))
        form = ttk.Frame(parent)
        form.grid(row=2, column=0, sticky="ew")
        form.columnconfigure(1, weight=1)
        self.fields: dict[str, tk.Text] = {}
        for row, (key, label, hint) in enumerate((
            ("roots", T("扫描目录"), T("每行一个")), ("exclude", T("跳过的目录名"), T("每行一个，例如 archive")),
            ("extra", T("手动添加的项目"), T("每行一个项目目录")),
        )):
            ttk.Label(form, text=label).grid(row=row * 2, column=0, sticky="nw", padx=(0, 12), pady=(6, 0))
            text = tk.Text(form, height=3, wrap="none")
            text.grid(row=row * 2, column=1, sticky="ew", pady=(6, 0))
            ttk.Label(form, text=hint, style="Hint.TLabel").grid(row=row * 2 + 1, column=1, sticky="w")
            self.fields[key] = text
        self.depth = tk.StringVar()
        self.keep_days = tk.StringVar()
        self.hub_python = tk.StringVar()
        ttk.Label(form, text=T("扫描深度")).grid(row=6, column=0, sticky="w", padx=(0, 12), pady=(10, 0))
        ttk.Spinbox(form, from_=0, to=6, width=6, textvariable=self.depth).grid(row=6, column=1, sticky="w", pady=(10, 0))
        ttk.Label(form, text=T("备份保留天数")).grid(row=7, column=0, sticky="w", padx=(0, 12), pady=(10, 0))
        ttk.Spinbox(form, from_=0, to=3650, width=6, textvariable=self.keep_days).grid(row=7, column=1, sticky="w", pady=(10, 0))
        ttk.Label(form, text=T("Hub 用的 Python")).grid(row=8, column=0, sticky="w", padx=(0, 12), pady=(10, 0))
        py = ttk.Frame(form)
        py.grid(row=8, column=1, sticky="ew", pady=(10, 0))
        py.columnconfigure(0, weight=1)
        ttk.Entry(py, textvariable=self.hub_python).grid(row=0, column=0, sticky="ew")
        ttk.Button(py, text=T("选择…"), command=self._browse_python).grid(row=0, column=1, padx=(8, 0))
        ttk.Label(form, text=T("留空自动找装了 mcp 包的 Python"), style="Hint.TLabel").grid(row=9, column=1, sticky="w")
        bar = ttk.Frame(parent)
        bar.grid(row=3, column=0, sticky="ew", pady=(14, 0))
        ttk.Button(bar, text=T("保存扫描设置"), style="Accent.TButton", command=self._save).pack(side="left")
        ttk.Button(bar, text=T("打开数据目录"), style="Ghost.TButton", command=lambda: open_path(ksm_data_dir())).pack(side="left", padx=(8, 0))
        self.data_info = tk.StringVar(value=T("数据目录：%s（与 KiroCrew 应用、ksm 命令行共用）") % ksm_data_dir())
        ttk.Label(parent, textvariable=self.data_info, style="Hint.TLabel", wraplength=820).grid(row=4, column=0, sticky="w", pady=(10, 0))

    def refresh(self) -> None:
        self.loaded = True
        self.ctl.run(self.ctl.svc.settings.view, self._done)

    def _done(self, data: dict[str, Any]) -> None:
        for key, text in self.fields.items():
            text.delete("1.0", "end")
            text.insert("1.0", "\n".join(data.get(key) or []))
        self.depth.set(str(data.get("depth", 3)))
        self.keep_days.set(str(data.get("keep_days", 30)))
        self.hub_python.set(str(data.get("hub_python") or ""))

    def _browse_python(self) -> None:
        path = filedialog.askopenfilename(parent=self.ctl.root, title=T("选择 Python"),
                                          filetypes=[("Python", "python*.exe python*"), (T("所有文件"), "*")])
        if path:
            self.hub_python.set(path)

    def _save(self) -> None:
        body = {key: [x.strip() for x in text.get("1.0", "end").splitlines() if x.strip()] for key, text in self.fields.items()}
        body.update({"depth": self.depth.get(), "keep_days": self.keep_days.get(), "hub_python": self.hub_python.get().strip()})

        def done(_data: dict[str, Any]) -> None:
            self.ctl.set_status(T("扫描设置已保存，项目列表已刷新"))
            self.ctl.refresh_all()
            self.loaded = True

        def failed(exc: BaseException) -> None:
            messagebox.showerror(T("扫描设置"), _err_text(exc), parent=self.ctl.root)

        self.ctl.run(lambda: self.ctl.svc.save_settings(body), done, busy=T("正在保存……"), failed=failed)


__all__ = ["AIConfigController", "DiffDialog", "WriteError", "ksm_data_dir"]
