"""Desktop feedback controls and notebook-specific learning preferences."""
from __future__ import annotations

import sqlite3
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Callable, Optional

from local_notebook.hybrid import HybridClient
from local_notebook.models import Answer, Notebook


class FeedbackBar(tk.Frame):
    def __init__(self, parent: tk.Text, client: HybridClient, answer: Answer, colors: dict):
        super().__init__(parent, bg="white")
        self.client = client
        self.answer = answer
        self.rating: Optional[bool] = None
        self.buttons = []
        for value, label in ((True, "👍 Helpful"), (False, "👎 Not helpful"), (None, "Undo")):
            button = ttk.Button(self, text=label, style="Secondary.TButton", cursor="hand2",
                                command=lambda vote=value: self.submit(vote))
            button.pack(side="left", padx=(0, 5))
            self.buttons.append(button)
        self.status = tk.Label(self, bg="white", fg=colors["primary_dark"], font=("Segoe UI", 9))
        self.status.pack(side="left")
        self.refresh(True)

    def submit(self, rating: Optional[bool]) -> None:
        try:
            self.client.record_feedback(self.answer, rating)
        except (sqlite3.Error, ValueError) as error:
            messagebox.showerror("Could not save feedback", str(error), parent=self)
            return
        self.rating = rating
        self.refresh(True)
        self.status.configure(text="Undone" if rating is None else "Saved")

    def refresh(self, enabled: bool, reset: bool = False) -> None:
        if reset:
            self.rating = None
        for value, button in zip((True, False, None), self.buttons):
            button.configure(style="Rated.TButton" if value is not None and self.rating is value
                             else "Secondary.TButton")
            button.state(["!disabled"] if enabled and self.rating is not value else ["disabled"])
        self.status.configure(text="" if enabled else "Paused")


class LearningSettings(tk.Toplevel):
    def __init__(self, parent: tk.Tk, client: HybridClient, notebook: Notebook, colors: dict,
                 on_change: Callable[[bool, bool], None], open_setup: Callable[[], None]):
        super().__init__(parent)
        self.title("Settings")
        self.transient(parent)
        self.resizable(False, False)
        self.configure(bg="white", padx=24, pady=20)
        self.client = client
        self.notebook_id = notebook.id
        self.on_change = on_change
        self.enabled = tk.BooleanVar(self)
        self.bind("<Escape>", lambda _e: self.destroy())

        def label(text: str, size: int = 10, bold: bool = False) -> tk.Label:
            return tk.Label(self, text=text, bg="white", fg=colors["text" if bold else "muted"],
                            font=("Segoe UI", size, "bold" if bold else "normal"),
                            anchor="w", justify="left", wraplength=390)

        label("Learning", 16, True).pack(fill="x")
        label(notebook.title, 11, True).pack(fill="x", pady=(2, 12))
        self.toggle = tk.Checkbutton(self, text="Learn from my answer ratings", bg="white",
                                     activebackground="white", fg=colors["text"], anchor="w",
                                     variable=self.enabled, command=self._toggle, font=("Segoe UI", 10))
        self.toggle.pack(fill="x")
        label("Your ratings help choose between keyword and semantic search for each question "
              "type. Ratings stay in this notebook. Pausing keeps your history.").pack(
                  fill="x", pady=(5, 15))
        self.values = {}
        for key, title in (("total", "Rated answers"), ("percent", "Helpful answers"),
                           ("strategy", "Most successful strategy")):
            row = tk.Frame(self, bg=colors["canvas"], padx=12, pady=8)
            row.pack(fill="x", pady=1)
            tk.Label(row, text=title, bg=colors["canvas"], fg=colors["text"],
                     font=("Segoe UI", 10)).pack(side="left")
            self.values[key] = tk.Label(row, bg=colors["canvas"], fg=colors["primary_dark"],
                                        font=("Segoe UI", 10, "bold"))
            self.values[key].pack(side="right")
        self.reset = ttk.Button(self, text="Reset learning history", command=self._reset,
                                style="Secondary.TButton")
        self.reset.pack(anchor="w", pady=14)
        ttk.Separator(self).pack(fill="x", pady=(0, 14))

        def setup() -> None:
            self.destroy()
            open_setup()

        ttk.Button(self, text="System setup", style="Secondary.TButton", command=setup).pack(side="left")
        ttk.Button(self, text="Done", style="App.TButton", command=self.destroy).pack(side="right")
        self._refresh()
        self.grab_set()

    def _refresh(self) -> None:
        stats = self.client.learning_stats(self.notebook_id)
        self.enabled.set(stats["enabled"])
        self.values["total"].configure(text=str(stats["total"]))
        percent = stats["helpful_percent"]
        self.values["percent"].configure(text=f"{percent:g}%" if percent is not None else "—")
        self.values["strategy"].configure(text=(stats["best_strategy"] or "—").capitalize())
        self.reset.state(["!disabled"] if stats["total"] else ["disabled"])

    def _toggle(self) -> None:
        try:
            self.client.set_learning_enabled(self.notebook_id, self.enabled.get())
        except (sqlite3.Error, ValueError) as error:
            self.enabled.set(not self.enabled.get())
            messagebox.showerror("Could not change learning", str(error), parent=self)
            return
        self.on_change(self.enabled.get(), False)

    def _reset(self) -> None:
        if not messagebox.askyesno("Reset learning history?",
                                   "Delete all ratings for this notebook? Your sources and chat will stay.",
                                   parent=self):
            return
        try:
            self.client.reset_learning(self.notebook_id)
        except sqlite3.Error as error:
            messagebox.showerror("Could not reset learning", str(error), parent=self)
            return
        self._refresh()
        self.on_change(self.enabled.get(), True)
