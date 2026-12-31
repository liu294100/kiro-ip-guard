"""Public feedback instructions. Never include local configuration or diagnostics in the URL."""

from __future__ import annotations

import tkinter as tk
import webbrowser
from tkinter import ttk
from typing import Callable

from . import __version__
from .update import GITHUB_REPOSITORY

ISSUES_URL = f"https://github.com/{GITHUB_REPOSITORY}/issues"


def build(parent: ttk.Frame, t: Callable[..., str], set_status: Callable[[str], None]) -> None:
    parent.columnconfigure(0, weight=1)
    ttk.Label(parent, text=t("反馈意见"), style="Value.TLabel").grid(row=0, sticky="w")
    ttk.Label(parent, text=f"Kiro IP Guard v{__version__}  ·  GitHub Issues", style="Muted.TLabel").grid(
        row=1, sticky="w", pady=(4, 16))
    guide = ttk.LabelFrame(parent, text=t("如何反馈"), padding=14)
    guide.grid(row=2, sticky="ew")
    guide.columnconfigure(0, weight=1)
    for row, text in enumerate((
        t("登录 GitHub 后先搜索相关问题。已有相同问题时请补充评论，否则点击 New issue 新建反馈。"),
        t("报告问题：注明系统和应用版本、复现步骤、预期结果和实际结果。"),
        t("功能建议：说明使用场景、遇到的困难和希望实现的效果。"),
    )):
        label = ttk.Label(guide, text=text, justify="left", wraplength=600)
        label.grid(row=row, sticky="ew", pady=4)
        label.bind("<Configure>", lambda e: e.widget.configure(wraplength=max(1, e.width - 4)))

    confirm = ttk.LabelFrame(parent, text=t("提交前确认"), padding=14)
    confirm.grid(row=3, sticky="ew", pady=16)
    public = tk.BooleanVar(parent, False)
    private = tk.BooleanVar(parent, False)

    def ready() -> bool:
        return public.get() and private.get()

    def changed() -> None:
        button.configure(state="normal" if ready() else "disabled")

    def open_issues() -> None:
        if not ready():
            return
        try:
            opened = webbrowser.open(ISSUES_URL)
        except (OSError, webbrowser.Error):
            opened = False
        set_status(t("已打开 GitHub Issues，请在浏览器中提交反馈。") if opened else
                   t("无法打开浏览器，请手动访问：{url}", url=ISSUES_URL))

    ttk.Checkbutton(confirm, variable=public, command=changed,
                    text=t("我了解 GitHub Issues 中的内容会公开。")).pack(anchor="w")
    ttk.Checkbutton(confirm, variable=private, command=changed,
                    text=t("我会移除正文、截图和日志中的密钥、IP、用户名及本地路径。")).pack(anchor="w")
    button = ttk.Button(parent, text=t("前往 GitHub Issues 反馈"), style="Accent.TButton",
                        command=open_issues, state="disabled")
    button.grid(row=4, sticky="w")
    ttk.Label(parent, text=t("仅打开反馈页面，不自动提交或上传任何文件。"), style="Muted.TLabel").grid(
        row=5, sticky="w", pady=(8, 0))
