"""Native manual ModelTrace workflow. No browser, API tokens or answer uploads."""

from __future__ import annotations

import threading
import tkinter as tk
from concurrent.futures import Future
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Callable

from .theme import COLORS, UI_FONT_NAME


class ModelTracePage:
    def __init__(self, parent: ttk.Frame, t: Callable[..., str], set_status: Callable[[str], None],
                 directory: Path, auto_update: bool) -> None:
        self.parent, self.t, self.status = parent, t, set_status
        self.directory = directory
        self.bank = None
        self.challenges: list[dict] = []
        self.prompts: list[tk.Text] = []
        self.answers: list[tk.Text] = []
        self.paste_buttons: list[ttk.Button] = []
        self.copy_buttons: list[ttk.Button] = []
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(2, weight=1)

        header = ttk.Frame(parent)
        header.grid(row=0, sticky="ew")
        header.columnconfigure(1, weight=1)
        ttk.Label(header, text=t("模型检测（ModelTrace）"), style="Value.TLabel").grid(row=0, column=0)
        self.bank_label = ttk.Label(header, text=t("正在加载本地指纹库……"), style="Muted.TLabel")
        self.bank_label.grid(row=0, column=1, sticky="e", padx=10)
        self.update_button = ttk.Button(header, text=t("更新指纹库"), state="disabled", command=self.update)
        self.update_button.grid(row=0, column=2)
        hint = ttk.Label(parent, text=t("同一模型、同一推理强度，每题新开一个对话。回答仅在本机分析。"),
                         style="Muted.TLabel", wraplength=610)
        hint.grid(row=1, sticky="ew", pady=(6, 12))
        hint.bind("<Configure>", lambda e: hint.configure(wraplength=max(1, e.width - 4)))

        self.tabs = ttk.Notebook(parent)
        self.tabs.grid(row=2, sticky="nsew")
        for index in range(3):
            self._task_tab(index)
        self._report_tab()
        actions = ttk.Frame(parent)
        actions.grid(row=3, sticky="ew", pady=(12, 0))
        actions.columnconfigure(0, weight=1)
        ttk.Label(actions, text=t("结果仅供参考"), style="Muted.TLabel").grid(row=0, column=0, sticky="w")
        self.new_button = ttk.Button(actions, text=t("重新出题"), state="disabled", command=self.regenerate)
        self.new_button.grid(row=0, column=1, padx=8)
        self.analyze_button = ttk.Button(actions, text=t("本地检测"), style="Accent.TButton",
                                         state="disabled", command=self.analyze)
        self.analyze_button.grid(row=0, column=2)

        def load():
            # NumPy and the engine are imported only when this page is first used.
            from .modeltrace import bank
            return bank, bank.load(directory), auto_update and bank.update_due(directory)

        def loaded(future: Future) -> None:
            if future.exception():
                self.bank_label.configure(text=t("无法加载本地指纹库，请检查安装文件和 NumPy。"))
                self.status(t("无法加载本地指纹库，请检查安装文件和 NumPy。"))
                return
            self.engine, self.bank, due = future.result()
            self._show_bank()
            self.regenerate()
            self._busy(False)
            if due:
                self.update()

        self._run(load, loaded)

    def _run(self, work: Callable, done: Callable[[Future], None]) -> None:
        # No calls into Tcl from worker threads, including when the window closes.
        future = Future()

        def worker() -> None:
            try:
                future.set_result(work())
            except Exception as exc:
                future.set_exception(exc)

        def poll() -> None:
            if future.done():
                done(future)
            else:
                self.parent.after(50, poll)

        threading.Thread(target=worker, name="model-trace", daemon=True).start()
        self.parent.after(50, poll)

    def _task_tab(self, index: int) -> None:
        tab = ttk.Frame(self.tabs, padding=10)
        self.tabs.add(tab, text=self.t("第 {n} 题", n=index + 1))
        tab.rowconfigure(1, weight=1)
        tab.columnconfigure((0, 1), weight=1, uniform="task")
        copy = ttk.Button(tab, text=self.t("复制题目"), state="disabled", command=lambda: self._copy(index))
        self.copy_buttons.append(copy)
        copy.grid(row=0, column=0, sticky="w", pady=(0, 8))
        paste = ttk.Button(tab, text=self.t("粘贴完整回答"), command=lambda: self._paste(index), state="disabled")
        paste.grid(row=0, column=1, sticky="w", padx=6, pady=(0, 8))
        self.paste_buttons.append(paste)
        for column in (0, 1):
            box = ttk.Frame(tab)
            box.grid(row=1, column=column, sticky="nsew", padx=(0, 6) if column == 0 else (6, 0))
            text = tk.Text(box, width=1, height=2, wrap="char", state="disabled", font=UI_FONT_NAME,
                           spacing2=3, undo=bool(column))
            scroll = ttk.Scrollbar(box, command=text.yview)
            text.configure(yscrollcommand=scroll.set)
            scroll.pack(side="right", fill="y")
            text.pack(side="left", fill="both", expand=True)
            if column == 0:
                self.prompts.append(text)
            else:
                self.answers.append(text)
                text.bind("<<Modified>>", lambda e: self._edited(index))

    def _report_tab(self) -> None:
        tab = ttk.Frame(self.tabs, padding=10)
        self.tabs.add(tab, text=self.t("检测报告"))
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(2, weight=1)
        self.verdict = ttk.Label(tab, style="Value.TLabel")
        self.verdict.grid(row=0, column=0, sticky="w")
        self.details = ttk.Label(tab, style="Muted.TLabel")
        self.details.grid(row=1, column=0, sticky="w", pady=(2, 8))
        self.ranking = ttk.Treeview(tab, columns=("model", "family", "prob"), show="headings", height=2)
        for name, label, width in (("model", self.t("候选模型"), 240), ("family", self.t("模型家族"), 110),
                                   ("prob", self.t("归因概率"), 120)):
            self.ranking.heading(name, text=label, anchor="w")
            self.ranking.column(name, width=width, anchor="w")
        scroll = ttk.Scrollbar(tab, command=self.ranking.yview)
        self.ranking.configure(yscrollcommand=scroll.set)
        self.ranking.grid(row=2, column=0, sticky="nsew")
        scroll.grid(row=2, column=1, sticky="ns")
        self._clear_report()

    def _clear_report(self) -> None:
        self.verdict.configure(text=self.t("粘贴三份回答后点击「本地检测」。"), foreground=COLORS["muted"])
        self.details.configure(text="")
        self.ranking.delete(*self.ranking.get_children())

    def _edited(self, index: int) -> None:
        text = self.answers[index]
        if text.edit_modified():
            text.edit_modified(False)
            mark = " ●" if text.get("1.0", "end-1c").strip() else ""
            self.tabs.tab(index, text=self.t("第 {n} 题", n=index + 1) + mark)
            self._clear_report()

    def _copy(self, index: int) -> None:
        if self.challenges:
            self.parent.clipboard_clear()
            self.parent.clipboard_append(self.challenges[index]["prompt"])
            self.status(self.t("已复制第 {n} 题。", n=index + 1))

    def _paste(self, index: int) -> None:
        try:
            value = self.parent.clipboard_get()
        except tk.TclError:
            value = ""
        if not value.strip():
            self.status(self.t("剪贴板中没有可用文本。"))
            return
        answer = self.answers[index]
        answer.replace("1.0", "end", value)
        answer.focus_set()

    def regenerate(self) -> None:
        if any(text.get("1.0", "end-1c").strip() for text in self.answers) and not messagebox.askyesno(
            self.t("重新出题"), self.t("重新出题会清空当前回答和报告，是否继续？"), parent=self.parent
        ):
            return
        self.challenges = self.engine.fingerprint.generate_challenges()
        for prompt, answer, task in zip(self.prompts, self.answers, self.challenges):
            prompt.configure(state="normal")
            prompt.replace("1.0", "end", task["prompt"])
            prompt.configure(state="disabled")
            answer.delete("1.0", "end")
            answer.edit_reset()
        self.tabs.select(0)
        self._clear_report()

    def _show_bank(self) -> None:
        self.bank_label.configure(text=self.t("指纹库 {date} · {count} 个模型", date=self.bank["built_at"][:10],
                                              count=len(self.bank["models"])))
        self.update_button.configure(text=self.t("更新指纹库"), state="normal")

    def update(self) -> None:
        current = self.bank
        self.update_button.configure(text=self.t("检查更新中……"), state="disabled")

        def finished(future: Future) -> None:
            if future.exception():
                message = self.t("更新失败或版本不兼容，仍可使用本地指纹库。")
            else:
                self.bank = future.result()
                message = self.t("指纹库已是最新版本。") if current is self.bank else self.t("指纹库已更新。")
            self._show_bank()
            self.status(message)

        self._run(lambda: self.engine.update(self.directory, current), finished)

    def _busy(self, active: bool) -> None:
        state = "disabled" if active else "normal"
        for widget in [self.new_button, self.analyze_button, *self.copy_buttons, *self.paste_buttons, *self.answers]:
            widget.configure(state=state)
        self.analyze_button.configure(text=self.t("检测中……") if active else self.t("本地检测"))

    def analyze(self) -> None:
        answers = [text.get("1.0", "end-1c") for text in self.answers]
        bank, tasks = self.bank, self.challenges
        self._busy(True)
        self._clear_report()

        def finished(future: Future) -> None:
            self._busy(False)
            try:
                result = future.result()
            except self.engine.InvalidAnswer as exc:
                index = exc.args[0]
                self.tabs.select(index)
                self.answers[index].focus_set()
                self.status(self.t("第 {n} 题需要完整的数字序列，请检查回答。", n=index + 1))
                return
            except Exception:
                self.status(self.t("检测失败，请检查回答或更新指纹库后重试。"))
                return
            if result["decision"] == "accept":
                self.verdict.configure(text=self.t("可能的模型：{name}（{prob:.2%}）", name=result["accepted_model_name"],
                                                   prob=result["probability"]), foreground=COLORS["success"])
            else:
                self.verdict.configure(text=self.t("暂不归因：证据不足，不能确定模型。"), foreground=COLORS["warning"])
            self.details.configure(text=self.t("未知来源：{prob:.2%} · 有效回答 {n}/3 · 指纹库 {date}",
                                               prob=result["unknown_probability"], n=result["used_outputs"],
                                               date=bank["built_at"][:10]))
            for item in result["results"]:
                self.ranking.insert("", "end", values=(item["display_name"], item["family_name"],
                                                      f'{item["probability"]:.2%}'))
            self.tabs.select(3)
            self.status(self.verdict.cget("text"))

        self._run(lambda: self.engine.analyze(bank, tasks, answers), finished)
