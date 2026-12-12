"""Native desktop interface for Local Notebook with live research, indexing, and Markdown chat."""
from __future__ import annotations

import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Any, Callable, Dict, List, Optional

from local_notebook.config import ASSETS_DIR
from local_notebook.hybrid import HybridClient
from local_notebook.local.bootstrap import (
    SetupReport,
    inspect_environment,
    run_auto_setup,
    start_ollama_server,
)
from local_notebook.models import Answer, ChatTurn, Notebook
from local_notebook.ui_markdown import (
    BASE_LEFT_MARGIN,
    BASE_RIGHT_MARGIN,
    configure_markdown_tags,
    insert_markdown,
)

_SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")


def _safe_after(widget: tk.Misc, callback: Callable[[], None]) -> None:
    """Schedules a Tk callback safely, ignoring teardown races when destroyed."""
    try:
        if widget.winfo_exists():
            widget.after(0, callback)
    except (tk.TclError, RuntimeError):
        pass


def _apply_window_icon(window: tk.Wm) -> None:
    """Applies the bundled app icon (.ico and .png) to a Tk/Toplevel window."""
    ico_path = ASSETS_DIR / "icon.ico"
    png_path = ASSETS_DIR / "icon.png"
    if ico_path.exists():
        try:
            window.iconbitmap(str(ico_path))
        except tk.TclError:
            pass
    if png_path.exists():
        try:
            photo = tk.PhotoImage(file=str(png_path))
            window._app_icon_photo = photo  # Keep reference alive for Tk
            window.iconphoto(True, photo)
        except tk.TclError:
            pass


class _ResearchCard(tk.Frame):
    """Collapsible Copilot-style live research trace embedded inside an assistant turn."""

    def __init__(
        self,
        parent: tk.Widget,
        colors: Dict[str, str],
        width: int = 560,
        scroll_handler: Optional[Callable[[Any], None]] = None,
    ) -> None:
        super().__init__(
            parent,
            bg="#F8F5FF",
            highlightbackground="#E2D9F3",
            highlightthickness=1,
            padx=12,
            pady=8,
        )
        self.colors = colors
        self.expanded = True
        self.running = True
        self.summary_text = "Researching notebook sources"
        self.steps: Dict[str, Dict[str, Any]] = {}
        self._step_order: List[str] = []
        self._step_labels: Dict[str, tk.Label] = {}
        self._card_width = max(320, width)
        self._scroll_handler = scroll_handler

        # Zero-height spacer locks card width while preserving automatic vertical height.
        self._width_spacer = tk.Frame(self, bg="#F8F5FF", height=0, width=self._card_width - 24)
        self._width_spacer.pack(fill="x")

        header = tk.Frame(self, bg="#F8F5FF")
        header.pack(fill="x")

        self.toggle_btn = tk.Label(
            header,
            text="▾  ⠋  Researching notebook sources...",
            bg="#F8F5FF",
            fg=colors["primary_dark"],
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
            anchor="w",
        )
        self.toggle_btn.pack(side="left", fill="x", expand=True)
        self.toggle_btn.bind("<Button-1>", lambda _e: self.toggle())

        self.body = tk.Frame(self, bg="#F8F5FF")
        self.body.pack(fill="x", pady=(6, 0))
        self._bind_scroll(self, header, self.toggle_btn, self.body)

    def _bind_scroll(self, *widgets: tk.Widget) -> None:
        if self._scroll_handler is None:
            return
        for widget in widgets:
            widget.bind("<MouseWheel>", self._scroll_handler)

    def set_width(self, width: int) -> None:
        self._card_width = max(320, width)
        self._width_spacer.configure(width=self._card_width - 24)
        wrap = max(240, self._card_width - 40)
        for lbl in self._step_labels.values():
            lbl.configure(wraplength=wrap)

    def toggle(self) -> None:
        self.expanded = not self.expanded
        if self.expanded:
            self.body.pack(fill="x", pady=(6, 0))
        else:
            self.body.pack_forget()
        self._refresh_header(spinner_char="")

    def update_step(self, step: str, status: str, detail: str, matches: Optional[List[Dict[str, Any]]] = None) -> None:
        if step not in self.steps:
            self._step_order.append(step)
            lbl = tk.Label(
                self.body,
                text="",
                bg="#F8F5FF",
                fg=self.colors["text"],
                font=("Segoe UI", 9),
                justify="left",
                anchor="w",
                wraplength=max(240, self._card_width - 40),
            )
            lbl.pack(fill="x", anchor="w", pady=1)
            self._bind_scroll(lbl)
            self._step_labels[step] = lbl

        self.steps[step] = {"status": status, "detail": detail, "matches": matches or []}
        self._render_step(step, _SPINNER_FRAMES[0])

    def finish(self, summary: str) -> None:
        self.running = False
        self.summary_text = summary
        self.expanded = False
        self.body.pack_forget()
        self._refresh_header(spinner_char="")

    def tick(self, frame_idx: int) -> None:
        if not self.running:
            return
        spinner = _SPINNER_FRAMES[frame_idx % len(_SPINNER_FRAMES)]
        self._refresh_header(spinner_char=spinner)
        for step in self._step_order:
            if self.steps[step]["status"] == "running":
                self._render_step(step, spinner)

    def _refresh_header(self, spinner_char: str) -> None:
        arrow = "▾" if self.expanded else "▸"
        if self.running:
            prefix = f"{arrow}  {spinner_char or _SPINNER_FRAMES[0]}  "
            self.toggle_btn.configure(text=f"{prefix}{self.summary_text}...")
        else:
            self.toggle_btn.configure(text=f"{arrow}  ✓  {self.summary_text}")

    def _render_step(self, step: str, spinner: str) -> None:
        info = self.steps[step]
        status = info["status"]
        detail = info["detail"]
        matches = info["matches"]

        if status == "done":
            icon = "✓"
            fg = self.colors["success"]
        elif status == "running":
            icon = spinner
            fg = self.colors["primary_dark"]
        else:
            icon = "○"
            fg = self.colors["muted"]

        lines = [f"  {icon}  {detail}"]
        for m in matches[:3]:
            page = f" (p.{m['page']})" if m.get("page") else ""
            lines.append(f"       • {m['title']}{page}  [{m['score']:.2f}]")

        self._step_labels[step].configure(text="\n".join(lines), fg=fg)


class _SetupDialog(tk.Toplevel):
    """Pre-flight check & automatic installer dialog with live terminal output."""

    def __init__(
        self,
        parent: tk.Tk,
        colors: Dict[str, str],
        db_path: Any,
        initial_report: Optional[SetupReport],
        on_complete: Callable[[], None],
        on_seed_sample: Callable[[], None],
        auto_start: bool = False,
    ) -> None:
        super().__init__(parent)
        self.colors = colors
        self.db_path = db_path
        self.on_complete = on_complete
        self.on_seed_sample = on_seed_sample
        self._running = False
        self._auto_start = auto_start

        self.title("Local Notebook — System Setup & Live Installer")
        self.geometry("680x590")
        self.resizable(False, False)
        self.configure(bg=colors["canvas"])
        self.transient(parent)
        _apply_window_icon(self)

        container = tk.Frame(self, bg=colors["surface"], highlightbackground=colors["border"], highlightthickness=1, padx=20, pady=16)
        container.pack(fill="both", expand=True, padx=16, pady=16)

        tk.Label(
            container,
            text="Local AI & Database Setup",
            bg=colors["surface"],
            fg=colors["text"],
            font=("Segoe UI", 14, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            container,
            text="Verifies and automatically installs SQLite DB, Ollama runtime, and AI models.",
            bg=colors["surface"],
            fg=colors["muted"],
            font=("Segoe UI", 9),
            anchor="w",
        ).pack(fill="x", pady=(2, 10))

        self.rows: Dict[str, tk.Label] = {}
        for key, label_text in (
            ("db", "1. SQLite Database"),
            ("ollama_bin", "2. Ollama Runtime"),
            ("ollama_srv", "3. Ollama Service"),
            ("embed", "4. Embedding Model"),
            ("llm", "5. Local LLM Model"),
        ):
            lbl = tk.Label(
                container,
                text=f"○  {label_text}: checking...",
                bg=colors["surface"],
                fg=colors["text"],
                font=("Segoe UI", 9),
                anchor="w",
                justify="left",
                wraplength=600,
            )
            lbl.pack(fill="x", pady=2)
            self.rows[key] = lbl

        self.status_label = tk.Label(
            container,
            text="Ready",
            bg=colors["surface"],
            fg=colors["primary_dark"],
            font=("Segoe UI", 9, "bold"),
            anchor="w",
        )
        self.status_label.pack(fill="x", pady=(10, 4))

        self.progress = ttk.Progressbar(
            container,
            style="Index.Horizontal.TProgressbar",
            mode="determinate",
            maximum=100,
            value=0,
        )
        self.progress.pack(fill="x", pady=(0, 10))

        tk.Label(
            container,
            text="INSTALL TERMINAL (files, paths & model downloads)",
            bg=colors["surface"],
            fg=colors["muted"],
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 4))

        term_frame = tk.Frame(container, bg="#14111D", highlightbackground="#2E2642", highlightthickness=1)
        term_frame.pack(fill="both", expand=True, pady=(0, 12))

        term_scroll = ttk.Scrollbar(term_frame, orient="vertical")
        term_scroll.pack(side="right", fill="y")

        self.terminal_text = tk.Text(
            term_frame,
            bg="#14111D",
            fg="#E2DCF5",
            font=("Consolas", 9),
            relief="flat",
            wrap="word",
            height=10,
            padx=10,
            pady=8,
            state="disabled",
            yscrollcommand=term_scroll.set,
        )
        self.terminal_text.pack(side="left", fill="both", expand=True)
        term_scroll.configure(command=self.terminal_text.yview)
        self.terminal_text.tag_configure("cmd", foreground="#A78BFA", font=("Consolas", 9, "bold"))
        self.terminal_text.tag_configure("ok", foreground="#4ADE80")
        self.terminal_text.tag_configure("info", foreground="#E2DCF5")
        self.terminal_text.tag_configure("warn", foreground="#FBBF24")
        self.terminal_text.tag_configure("err", foreground="#F87171")

        btn_row = tk.Frame(container, bg=colors["surface"])
        btn_row.pack(fill="x")

        self.install_btn = ttk.Button(
            btn_row,
            text="Auto-Install Missing",
            style="App.TButton",
            command=self._run_install,
        )
        self.install_btn.pack(side="left")

        self.recheck_btn = ttk.Button(
            btn_row,
            text="Re-check",
            style="Secondary.TButton",
            command=self._refresh_async,
        )
        self.recheck_btn.pack(side="left", padx=(8, 0))

        self.sample_btn = ttk.Button(
            btn_row,
            text="Load Sample Notebook",
            style="Secondary.TButton",
            command=self._load_sample,
        )
        self.sample_btn.pack(side="left", padx=(8, 0))

        ttk.Button(
            btn_row,
            text="Close",
            style="Secondary.TButton",
            command=self.destroy,
        ).pack(side="right")

        if initial_report is not None:
            self._apply_report(initial_report)
            self._log_report_summary(initial_report)
            if self._auto_start and not initial_report.all_ready:
                self.after(150, self._run_install)
        else:
            self._refresh_async()

    def _log_terminal(self, text: str, level: str = "info") -> None:
        if not text:
            return
        tag = level if level in ("cmd", "ok", "info", "warn", "err") else "info"
        self.terminal_text.configure(state="normal")
        self.terminal_text.insert(tk.END, text.rstrip("\n") + "\n", (tag,))
        self.terminal_text.see(tk.END)
        self.terminal_text.configure(state="disabled")

    def _log_report_summary(self, report: SetupReport) -> None:
        self._log_terminal(f"$ inspect environment --db \"{report.db_path}\"", "cmd")
        self._log_terminal(
            f"[{'OK' if report.db_ready else 'ERR'}] Database file: {report.db_path}",
            "ok" if report.db_ready else "err",
        )
        self._log_terminal(
            f"[{'OK' if report.ollama_installed else 'WARN'}] Ollama binary: {report.ollama_path or 'Not found'}",
            "ok" if report.ollama_installed else "warn",
        )
        self._log_terminal(
            f"[{'OK' if report.ollama_running else 'WARN'}] Ollama service: http://localhost:11434",
            "ok" if report.ollama_running else "warn",
        )
        self._log_terminal(
            f"[{'OK' if report.embed_ready else 'WARN'}] Embedding model: {report.embed_model}",
            "ok" if report.embed_ready else "warn",
        )
        self._log_terminal(
            f"[{'OK' if report.llm_ready else 'WARN'}] Local LLM model: {report.llm_model}",
            "ok" if report.llm_ready else "warn",
        )

    def _refresh_async(self) -> None:
        if self._running:
            return
        self.status_label.configure(text="Checking environment...")

        def worker() -> None:
            report = inspect_environment(db_path=self.db_path)

            def _ui() -> None:
                self._apply_report(report)
                self._log_report_summary(report)
                if self._auto_start and not report.all_ready:
                    self._auto_start = False
                    self._run_install()

            _safe_after(self, _ui)

        threading.Thread(target=worker, daemon=True).start()

    def _run_install(self) -> None:
        if self._running:
            return
        self._running = True
        self._auto_start = False
        self.install_btn.state(["disabled"])
        self.recheck_btn.state(["disabled"])
        self.progress.configure(mode="indeterminate", value=0)
        self.progress.start(12)
        self._log_terminal("$ local-notebook setup --auto", "cmd")

        def on_progress(event: Dict[str, Any]) -> None:
            _safe_after(self, lambda e=event: self._on_progress(e))

        def worker() -> None:
            report = run_auto_setup(db_path=self.db_path, on_progress=on_progress)
            _safe_after(self, lambda r=report: self._finish_install(r))

        threading.Thread(target=worker, daemon=True).start()

    def _on_progress(self, event: Dict[str, Any]) -> None:
        detail = event.get("detail", "Installing...")
        pct = event.get("percent")
        log_msg = event.get("log")
        level = event.get("level", "info")
        self.status_label.configure(text=detail)
        if log_msg:
            self._log_terminal(log_msg, level=level)
        if pct is not None:
            self.progress.stop()
            self.progress.configure(mode="determinate", maximum=100, value=float(pct))

    def _finish_install(self, report: SetupReport) -> None:
        self._running = False
        self.progress.stop()
        self.install_btn.state(["!disabled"])
        self.recheck_btn.state(["!disabled"])
        self._apply_report(report)
        self.on_complete()
        if report.errors:
            messagebox.showwarning("Setup Warnings", "\n".join(report.errors), parent=self)

    def _load_sample(self) -> None:
        self.on_seed_sample()
        self._refresh_async()

    def _apply_report(self, report: SetupReport) -> None:
        def _set(key: str, ok: bool, text: str) -> None:
            icon = "✓" if ok else "✕"
            fg = self.colors["success"] if ok else self.colors["danger"]
            self.rows[key].configure(text=f"{icon}  {text}", fg=fg)

        _set(
            "db",
            report.db_ready,
            f"SQLite Database ready ({report.notebook_count} notebooks, {report.chunk_count} chunks)",
        )
        _set(
            "ollama_bin",
            report.ollama_installed,
            f"Ollama Runtime: {report.ollama_path}" if report.ollama_installed else "Ollama Runtime: Not installed",
        )
        _set(
            "ollama_srv",
            report.ollama_running,
            "Ollama Service: Running on localhost:11434" if report.ollama_running else "Ollama Service: Not running",
        )
        _set(
            "embed",
            report.embed_ready,
            f"Embedding Model ({report.embed_model}): Installed" if report.embed_ready else f"Embedding Model ({report.embed_model}): Missing",
        )
        _set(
            "llm",
            report.llm_ready,
            f"Local LLM ({report.llm_model}): Installed" if report.llm_ready else f"Local LLM ({report.llm_model}): Missing",
        )

        if report.all_ready:
            self.status_label.configure(text="All checks passed — Local Notebook is ready!", fg=self.colors["success"])
            self.progress.configure(mode="determinate", maximum=100, value=100)
            self.install_btn.state(["disabled"])
        else:
            self.status_label.configure(
                text="Missing components detected. Click 'Auto-Install Missing' to set up automatically.",
                fg=self.colors["warning"],
            )
            self.progress.configure(mode="determinate", maximum=100, value=0)
            self.install_btn.state(["!disabled"])


class LocalNotebookDesktop(tk.Tk):
    """A modern, keyboard-friendly desktop workspace around HybridClient."""

    COLORS = {
        "canvas": "#FAF5FF",
        "surface": "#FFFFFF",
        "sidebar": "#211A35",
        "sidebar_muted": "#B9B0CA",
        "text": "#171323",
        "muted": "#6B6478",
        "border": "#E8E0F2",
        "primary": "#7C3AED",
        "primary_dark": "#5B21B6",
        "accent": "#EC4899",
        "success": "#15803D",
        "warning": "#B45309",
        "danger": "#B91C1C",
    }

    def __init__(self, client: Optional[HybridClient] = None) -> None:
        super().__init__()
        self.client = client or HybridClient()
        self.notebooks: list[Notebook] = []
        self.selected_notebook: Optional[Notebook] = None
        self.chat_history: list[ChatTurn] = []

        self._busy_query = False
        self._busy_index = False
        self._anim_running = False
        self._anim_frame = 0
        self._active_research_card: Optional[_ResearchCard] = None
        self._research_cards: List[_ResearchCard] = []
        self._active_stream_active = False
        self._stream_raw_buffer: list[str] = []
        self._indexing_active = False
        self._indexing_text = ""

        self.title("Local Notebook")
        self.geometry("1220x790")
        self.minsize(940, 640)
        self.configure(bg=self.COLORS["canvas"])
        _apply_window_icon(self)
        self._configure_theme()
        self._build_layout()
        self._refresh_notebooks()
        self.after(200, self._run_startup_check_async)

    def _configure_theme(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(
            "App.TButton",
            background=self.COLORS["primary"],
            foreground="#FFFFFF",
            borderwidth=0,
            padding=(14, 9),
            font=("Segoe UI", 10, "bold"),
        )
        style.map("App.TButton", background=[("active", self.COLORS["primary_dark"])])
        style.configure(
            "Secondary.TButton",
            background=self.COLORS["surface"],
            foreground=self.COLORS["text"],
            bordercolor=self.COLORS["border"],
            padding=(12, 7),
            font=("Segoe UI", 9),
        )
        style.map("Secondary.TButton", background=[("active", "#F1EAFE")])
        style.configure(
            "Index.Horizontal.TProgressbar",
            troughcolor="#EDE9FE",
            background=self.COLORS["primary"],
            bordercolor="#EDE9FE",
            lightcolor=self.COLORS["primary"],
            darkcolor=self.COLORS["primary"],
        )

    def _build_layout(self) -> None:
        self.sidebar = tk.Frame(self, bg=self.COLORS["sidebar"], width=270)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)

        brand = tk.Frame(self.sidebar, bg=self.COLORS["sidebar"])
        brand.pack(fill="x", padx=22, pady=(26, 20))
        tk.Label(
            brand,
            text="LOCAL NOTEBOOK",
            bg=self.COLORS["sidebar"],
            fg="#FFFFFF",
            font=("Segoe UI", 11, "bold"),
        ).pack(anchor="w")
        tk.Label(
            brand,
            text="Private grounded research",
            bg=self.COLORS["sidebar"],
            fg=self.COLORS["sidebar_muted"],
            font=("Segoe UI", 9),
        ).pack(anchor="w", pady=(4, 0))

        ttk.Button(
            self.sidebar,
            text="+  New notebook",
            style="App.TButton",
            command=self._create_notebook,
        ).pack(fill="x", padx=18, pady=(0, 18))

        tk.Label(
            self.sidebar,
            text="NOTEBOOKS",
            bg=self.COLORS["sidebar"],
            fg=self.COLORS["sidebar_muted"],
            font=("Segoe UI", 9, "bold"),
        ).pack(anchor="w", padx=22, pady=(0, 8))

        self.notebook_list = tk.Listbox(
            self.sidebar,
            bg=self.COLORS["sidebar"],
            fg="#FFFFFF",
            selectbackground=self.COLORS["primary"],
            selectforeground="#FFFFFF",
            relief="flat",
            highlightthickness=0,
            activestyle="none",
            font=("Segoe UI", 10),
            height=12,
        )
        self.notebook_list.pack(fill="both", expand=True, padx=14)
        self.notebook_list.bind("<<ListboxSelect>>", self._on_notebook_selected)

        tk.Label(
            self.sidebar,
            text="LOCAL  •  PRIVATE  •  GROUNDED",
            bg=self.COLORS["sidebar"],
            fg=self.COLORS["sidebar_muted"],
            font=("Segoe UI", 8),
        ).pack(anchor="w", padx=22, pady=20)

        self.main = tk.Frame(self, bg=self.COLORS["canvas"])
        self.main.pack(side="left", fill="both", expand=True)
        self._build_header()
        self._build_content()

    def _build_header(self) -> None:
        header = tk.Frame(self.main, bg=self.COLORS["canvas"])
        header.pack(fill="x", padx=32, pady=(24, 14))
        self.title_label = tk.Label(
            header,
            text="Select a notebook",
            bg=self.COLORS["canvas"],
            fg=self.COLORS["text"],
            font=("Segoe UI", 22, "bold"),
        )
        self.title_label.pack(side="left")

        right_pills = tk.Frame(header, bg=self.COLORS["canvas"])
        right_pills.pack(side="right", pady=4)

        self.ollama_pill = tk.Label(
            right_pills,
            text="Checking Ollama...",
            bg="#F3F4F6",
            fg=self.COLORS["muted"],
            padx=10,
            pady=4,
            font=("Segoe UI", 8, "bold"),
            cursor="hand2",
        )
        self.ollama_pill.pack(side="left", padx=(0, 8))
        self.ollama_pill.bind("<Button-1>", lambda _e: self._open_setup_dialog())

        self.setup_button = ttk.Button(
            right_pills,
            text="System Setup",
            style="Secondary.TButton",
            command=self._open_setup_dialog,
        )
        self.setup_button.pack(side="left", padx=(0, 8))

        self.backend_label = tk.Label(
            right_pills,
            text="LOCAL",
            bg="#EDE9FE",
            fg=self.COLORS["primary_dark"],
            padx=9,
            pady=4,
            font=("Segoe UI", 8, "bold"),
        )
        self.backend_label.pack(side="left")

    def _build_content(self) -> None:
        body = tk.Frame(self.main, bg=self.COLORS["canvas"])
        body.pack(fill="both", expand=True, padx=32, pady=(0, 24))

        self.toolbar = tk.Frame(body, bg=self.COLORS["canvas"])
        self.toolbar.pack(fill="x", pady=(0, 10))
        self.add_source_button = ttk.Button(
            self.toolbar,
            text="+ Add file",
            style="Secondary.TButton",
            command=self._add_source,
        )
        self.add_source_button.pack(side="left")

        self.add_url_button = ttk.Button(
            self.toolbar,
            text="+ Add URL",
            style="Secondary.TButton",
            command=self._add_url_source,
        )
        self.add_url_button.pack(side="left", padx=(8, 0))

        self.source_count_label = tk.Label(
            self.toolbar,
            text="No notebook selected",
            bg=self.COLORS["canvas"],
            fg=self.COLORS["muted"],
            font=("Segoe UI", 9),
        )
        self.source_count_label.pack(side="left", padx=14)

        self.clear_chat_button = ttk.Button(
            self.toolbar,
            text="Clear chat",
            style="Secondary.TButton",
            command=self._clear_chat,
        )
        self.clear_chat_button.pack(side="right")

        # Live indexing banner (hidden when idle so chat window stays clean)
        self.index_banner = tk.Frame(
            body,
            bg="#F5F3FF",
            highlightbackground="#DDD6FE",
            highlightthickness=1,
            padx=14,
            pady=8,
        )
        self.index_stage_label = tk.Label(
            self.index_banner,
            text="Indexing...",
            bg="#F5F3FF",
            fg=self.COLORS["primary_dark"],
            font=("Segoe UI", 9, "bold"),
            anchor="w",
        )
        self.index_stage_label.pack(fill="x")
        self.index_progress = ttk.Progressbar(
            self.index_banner,
            style="Index.Horizontal.TProgressbar",
            mode="indeterminate",
            maximum=100,
        )
        self.index_progress.pack(fill="x", pady=(5, 0))

        self.content = tk.Frame(body, bg=self.COLORS["canvas"])
        self.content.pack(fill="both", expand=True)

        source_card = tk.Frame(
            self.content,
            bg=self.COLORS["surface"],
            highlightbackground=self.COLORS["border"],
            highlightthickness=1,
        )
        source_card.pack(side="left", fill="both", expand=False, ipadx=6)
        source_card.configure(width=255)
        source_card.pack_propagate(False)
        tk.Label(
            source_card,
            text="Sources",
            bg=self.COLORS["surface"],
            fg=self.COLORS["text"],
            font=("Segoe UI", 12, "bold"),
        ).pack(anchor="w", padx=14, pady=(14, 8))
        self.source_list = tk.Listbox(
            source_card,
            bg=self.COLORS["surface"],
            fg=self.COLORS["text"],
            selectbackground="#EDE9FE",
            selectforeground=self.COLORS["primary_dark"],
            relief="flat",
            highlightthickness=0,
            activestyle="none",
            font=("Segoe UI", 9),
        )
        self.source_list.pack(fill="both", expand=True, padx=10, pady=(0, 12))

        chat_card = tk.Frame(
            self.content,
            bg=self.COLORS["surface"],
            highlightbackground=self.COLORS["border"],
            highlightthickness=1,
        )
        chat_card.pack(side="left", fill="both", expand=True, padx=(14, 0))

        chat_header = tk.Frame(chat_card, bg=self.COLORS["surface"])
        chat_header.pack(fill="x", padx=20, pady=(14, 6))
        tk.Label(
            chat_header,
            text="Ask your notebook",
            bg=self.COLORS["surface"],
            fg=self.COLORS["text"],
            font=("Segoe UI", 14, "bold"),
        ).pack(side="left")
        self.chat_status_label = tk.Label(
            chat_header,
            text="Grounded answers with citations",
            bg=self.COLORS["surface"],
            fg=self.COLORS["muted"],
            font=("Segoe UI", 9),
        )
        self.chat_status_label.pack(side="right", pady=3)

        transcript_frame = tk.Frame(chat_card, bg=self.COLORS["surface"])
        transcript_frame.pack(fill="both", expand=True, padx=(16, 6), pady=(4, 4))

        self.chat_scrollbar = ttk.Scrollbar(transcript_frame, orient="vertical")
        self.chat_scrollbar.pack(side="right", fill="y")

        self.answer_text = tk.Text(
            transcript_frame,
            bg=self.COLORS["surface"],
            fg=self.COLORS["text"],
            relief="flat",
            wrap="word",
            state="disabled",
            font=("Segoe UI", 10),
            padx=10,
            pady=10,
            yscrollcommand=self.chat_scrollbar.set,
            cursor="arrow",
        )
        self.answer_text.pack(side="left", fill="both", expand=True)
        self.answer_text.bind("<Configure>", self._on_chat_resize)
        self.chat_scrollbar.configure(command=self.answer_text.yview)
        self._configure_chat_tags()

        question_row = tk.Frame(chat_card, bg=self.COLORS["surface"])
        question_row.pack(fill="x", padx=18, pady=(8, 16))
        self.question_entry = ttk.Entry(question_row, font=("Segoe UI", 11))
        self.question_entry.pack(side="left", fill="x", expand=True, ipady=8)
        self.question_entry.bind("<Return>", lambda _event: self._ask_question())
        self.ask_button = ttk.Button(
            question_row,
            text="Ask",
            style="App.TButton",
            command=self._ask_question,
        )
        self.ask_button.pack(side="left", padx=(10, 0))

    def _configure_chat_tags(self) -> None:
        configure_markdown_tags(self.answer_text, self.COLORS)
        self.answer_text.tag_configure(
            "welcome_title",
            font=("Segoe UI", 13, "bold"),
            foreground=self.COLORS["text"],
            lmargin1=BASE_LEFT_MARGIN,
            lmargin2=BASE_LEFT_MARGIN,
            rmargin=BASE_RIGHT_MARGIN,
            spacing1=6,
            spacing3=4,
        )
        self.answer_text.tag_configure(
            "welcome_body",
            font=("Segoe UI", 10),
            foreground=self.COLORS["muted"],
            lmargin1=BASE_LEFT_MARGIN,
            lmargin2=BASE_LEFT_MARGIN,
            rmargin=BASE_RIGHT_MARGIN,
            spacing3=8,
        )
        self.answer_text.tag_configure(
            "user_badge",
            font=("Segoe UI", 8, "bold"),
            foreground=self.COLORS["primary_dark"],
            background="#EDE9FE",
            justify="right",
            lmargin1=96,
            lmargin2=96,
            rmargin=BASE_RIGHT_MARGIN,
            spacing1=10,
        )
        self.answer_text.tag_configure(
            "user_bubble",
            font=("Segoe UI", 10, "bold"),
            foreground=self.COLORS["text"],
            justify="right",
            lmargin1=96,
            lmargin2=96,
            rmargin=BASE_RIGHT_MARGIN,
            spacing1=3,
            spacing3=6,
        )
        self.answer_text.tag_configure(
            "assistant_badge",
            font=("Segoe UI", 8, "bold"),
            foreground="#FFFFFF",
            background=self.COLORS["sidebar"],
            lmargin1=BASE_LEFT_MARGIN,
            lmargin2=BASE_LEFT_MARGIN,
            rmargin=BASE_RIGHT_MARGIN,
            spacing1=10,
        )
        self.answer_text.tag_configure(
            "assistant_meta",
            font=("Segoe UI", 8),
            foreground=self.COLORS["muted"],
            spacing1=10,
        )
        self.answer_text.tag_configure(
            "assistant_card_line",
            lmargin1=BASE_LEFT_MARGIN,
            lmargin2=BASE_LEFT_MARGIN,
            rmargin=BASE_RIGHT_MARGIN,
        )
        self.answer_text.tag_configure(
            "stream_cursor",
            font=("Segoe UI", 10, "bold"),
            foreground=self.COLORS["primary"],
        )
        self.answer_text.tag_configure(
            "sources_header",
            font=("Segoe UI", 9, "bold"),
            foreground=self.COLORS["primary_dark"],
            lmargin1=BASE_LEFT_MARGIN,
            lmargin2=BASE_LEFT_MARGIN,
            rmargin=BASE_RIGHT_MARGIN,
            spacing1=6,
            spacing3=2,
        )
        self.answer_text.tag_configure(
            "source_item",
            font=("Segoe UI", 9),
            foreground=self.COLORS["muted"],
            lmargin1=BASE_LEFT_MARGIN,
            lmargin2=BASE_LEFT_MARGIN + 22,
            rmargin=BASE_RIGHT_MARGIN,
            spacing3=2,
        )
        self.answer_text.tag_configure(
            "turn_divider",
            font=("Segoe UI", 6),
            foreground=self.COLORS["border"],
            lmargin1=BASE_LEFT_MARGIN,
            lmargin2=BASE_LEFT_MARGIN,
            rmargin=BASE_RIGHT_MARGIN,
            spacing1=8,
            spacing3=4,
        )

    def _on_chat_resize(self, event: Any) -> None:
        target_width = max(320, int(getattr(event, "width", 600)) - 48)
        for card in self._research_cards:
            if card.winfo_exists():
                card.set_width(target_width)

    def _forward_chat_scroll(self, event: Any) -> None:
        delta = getattr(event, "delta", 0)
        if delta:
            self.answer_text.yview_scroll(int(-1 * (delta / 120)) or (-1 if delta > 0 else 1), "units")

    def _run_startup_check_async(self) -> None:
        notebook_id = self.selected_notebook.id if self.selected_notebook else None

        def worker() -> None:
            report = inspect_environment(db_path=self.client.local.storage.db_path)
            if report.ollama_installed and not report.ollama_running:
                start_ollama_server(ollama_path=report.ollama_path)
                report = inspect_environment(db_path=self.client.local.storage.db_path)

            status = self.client.local.get_local_status(notebook_id)
            _safe_after(self, lambda s=status, r=report: self._on_startup_checked(s, r))

        threading.Thread(target=worker, daemon=True).start()

    def _on_startup_checked(self, status: Dict[str, Any], report: SetupReport) -> None:
        self._apply_status(status)
        if not report.all_ready and self.winfo_exists():
            self._open_setup_dialog(initial_report=report, auto_start=True)

    def _open_setup_dialog(
        self,
        initial_report: Optional[SetupReport] = None,
        auto_start: bool = False,
    ) -> None:
        _SetupDialog(
            parent=self,
            colors=self.COLORS,
            db_path=self.client.local.storage.db_path,
            initial_report=initial_report,
            on_complete=self._on_setup_finished,
            on_seed_sample=self._seed_sample_notebook,
            auto_start=auto_start,
        )

    def _on_setup_finished(self) -> None:
        self._refresh_notebooks()
        self._refresh_status_async()

    def _seed_sample_notebook(self) -> None:
        if self._busy_index:
            return
        nb = self.client.local.seed_sample_notebook()
        if nb:
            self._refresh_notebooks()
            for idx, item in enumerate(self.notebooks):
                if item.id == nb.id:
                    self.notebook_list.selection_clear(0, tk.END)
                    self.notebook_list.selection_set(idx)
                    self._select_notebook(idx)
                    break
            self._refresh_status_async()

    def _refresh_status_async(self) -> None:
        notebook_id = self.selected_notebook.id if self.selected_notebook else None

        def worker() -> None:
            status = self.client.local.get_local_status(notebook_id)
            _safe_after(self, lambda s=status: self._apply_status(s))

        threading.Thread(target=worker, daemon=True).start()

    def _apply_status(self, status: Dict[str, Any]) -> None:
        if status.get("llm_ready") and status.get("embed_ready"):
            self.ollama_pill.configure(
                text=f"● Ollama: {status['llm_model']} • {status['embed_model']}",
                bg="#DCFCE7",
                fg=self.COLORS["success"],
            )
        elif status.get("ollama_online"):
            self.ollama_pill.configure(
                text=f"● Ollama online ({status['llm_model']})",
                bg="#FEF3C7",
                fg=self.COLORS["warning"],
            )
        else:
            self.ollama_pill.configure(
                text="○ Offline: TF-IDF fallback",
                bg="#FEF3C7",
                fg=self.COLORS["warning"],
            )

        if self.selected_notebook:
            sources = self.client.local.list_sources(self.selected_notebook.id)
            chunks = status.get("chunk_count", 0)
            embedded = status.get("embedded_count", 0)
            src_label = f"{len(sources)} source{'s' if len(sources) != 1 else ''}"
            if chunks:
                self.source_count_label.configure(
                    text=f"{src_label}  •  {embedded}/{chunks} chunks indexed"
                )
            else:
                self.source_count_label.configure(text=src_label)

    def _refresh_notebooks(self) -> None:
        self.notebooks = self.client.list_notebooks(backend="local")
        self.notebook_list.delete(0, tk.END)
        for notebook in self.notebooks:
            self.notebook_list.insert(tk.END, notebook.title)
        if self.notebooks and self.selected_notebook is None:
            self.notebook_list.selection_set(0)
            self._select_notebook(0)

    def _on_notebook_selected(self, _event: object) -> None:
        selection = self.notebook_list.curselection()
        if selection and not self._busy_query:
            self._select_notebook(selection[0])

    def _select_notebook(self, index: int) -> None:
        self.selected_notebook = self.notebooks[index]
        notebook = self.selected_notebook
        self.chat_history = []
        self.title_label.configure(text=notebook.title)
        self.backend_label.configure(text=notebook.backend.upper())
        self._refresh_sources()
        self._show_welcome(
            notebook.title,
            "Add a file or URL, then ask a question. Live research steps and citations will appear below.",
        )
        self._refresh_status_async()

    def _show_welcome(self, title: str, subtitle: str) -> None:
        self._research_cards.clear()
        self.answer_text.configure(state="normal")
        self.answer_text.delete("1.0", tk.END)
        self.answer_text.insert(tk.END, f"{title}\n", ("welcome_title",))
        self.answer_text.insert(tk.END, f"{subtitle}\n", ("welcome_body",))
        self.answer_text.configure(state="disabled")

    def _clear_chat(self) -> None:
        if self._busy_query:
            return
        self.chat_history = []
        if self.selected_notebook:
            self._show_welcome(
                self.selected_notebook.title,
                "Chat cleared. Ask a new question to start a fresh grounded conversation.",
            )
        else:
            self._show_welcome("Local Notebook", "Select a notebook to begin.")

    def _refresh_sources(self) -> None:
        self.source_list.delete(0, tk.END)
        if not self.selected_notebook:
            self.source_count_label.configure(text="No notebook selected")
            return
        sources = self.client.local.list_sources(self.selected_notebook.id)
        self.source_count_label.configure(text=f"{len(sources)} source{'s' if len(sources) != 1 else ''}")
        for source in sources:
            self.source_list.insert(tk.END, f"{source.title}  [{source.source_type.upper()}]")

    def _create_notebook(self) -> None:
        title = simpledialog.askstring("New notebook", "Notebook name:", parent=self)
        if not title or not title.strip():
            return
        try:
            nb = self.client.create_notebook(title.strip())
            self._refresh_notebooks()
            for idx, item in enumerate(self.notebooks):
                if item.id == nb.id:
                    self.notebook_list.selection_clear(0, tk.END)
                    self.notebook_list.selection_set(idx)
                    self._select_notebook(idx)
                    break
        except Exception as exc:
            messagebox.showerror("Could not create notebook", str(exc), parent=self)

    def _add_source(self) -> None:
        if not self.selected_notebook:
            messagebox.showinfo("Select a notebook", "Choose a notebook before adding a source.", parent=self)
            return
        if self._busy_index:
            return
        path = filedialog.askopenfilename(
            parent=self,
            title="Choose a source",
            filetypes=[("Supported documents", "*.pdf *.md *.txt"), ("All files", "*.*")],
        )
        if path:
            self._start_indexing(self.selected_notebook.id, path)

    def _add_url_source(self) -> None:
        if not self.selected_notebook:
            messagebox.showinfo("Select a notebook", "Choose a notebook before adding a source.", parent=self)
            return
        if self._busy_index:
            return
        url = simpledialog.askstring("Add web URL", "Enter http:// or https:// URL:", parent=self)
        if url and url.strip():
            self._start_indexing(self.selected_notebook.id, url.strip())

    def _start_indexing(self, notebook_id: str, path_or_url: str) -> None:
        self._busy_index = True
        self._indexing_active = True
        self._indexing_text = "Starting source ingestion..."
        self.index_banner.pack(fill="x", pady=(0, 12), before=self.content)
        self.index_progress.configure(mode="indeterminate", value=0)
        self.index_progress.start(12)
        self._ensure_animation_loop()

        def on_progress(event: Dict[str, Any]) -> None:
            self.after(0, lambda e=event: self._handle_index_event(e))

        def worker() -> None:
            try:
                source = self.client.add_source(notebook_id, path_or_url, on_progress=on_progress)
            except Exception as exc:
                err_msg = str(exc)
                self.after(0, lambda m=err_msg: self._finish_indexing_error(m))
            else:
                self.after(0, lambda s=source: self._finish_indexing_success(s.title))

        threading.Thread(target=worker, daemon=True).start()

    def _handle_index_event(self, event: Dict[str, Any]) -> None:
        stage = event.get("stage", "")
        detail = event.get("detail", "Indexing...")
        self._indexing_text = detail

        if stage == "embedding":
            self.index_progress.stop()
            total = max(1, int(event.get("total", 1)))
            done = int(event.get("done", 0))
            self.index_progress.configure(mode="determinate", maximum=total, value=done)
        elif stage == "indexed":
            self.index_progress.stop()
            self.index_progress.configure(mode="determinate", maximum=100, value=100)

    def _finish_indexing_success(self, title: str) -> None:
        self._busy_index = False
        self._indexing_active = False
        self.index_progress.stop()
        self.index_progress.configure(mode="determinate", maximum=100, value=100)
        self.index_stage_label.configure(text=f"✓  Indexed '{title}' — ready for questions", fg=self.COLORS["success"])
        self._refresh_sources()
        self._refresh_status_async()
        self.after(1800, self._hide_index_banner)

    def _finish_indexing_error(self, message: str) -> None:
        self._busy_index = False
        self._indexing_active = False
        self.index_progress.stop()
        self._hide_index_banner()
        messagebox.showerror("Indexing failed", message, parent=self)

    def _hide_index_banner(self) -> None:
        if not self._indexing_active:
            self.index_stage_label.configure(fg=self.COLORS["primary_dark"])
            self.index_banner.pack_forget()

    def _ask_question(self) -> None:
        if not self.selected_notebook:
            messagebox.showinfo("Select a notebook", "Choose a notebook before asking a question.", parent=self)
            return
        question = self.question_entry.get().strip()
        if not question or self._busy_query:
            return

        self.question_entry.delete(0, tk.END)
        notebook_id = self.selected_notebook.id
        history_snapshot = list(self.chat_history)

        self._busy_query = True
        self.ask_button.state(["disabled"])
        self._stream_raw_buffer = []
        self._begin_chat_turn(question)
        self._ensure_animation_loop()

        def on_event(event: Dict[str, Any]) -> None:
            self.after(0, lambda e=event: self._handle_research_event(e))

        def worker() -> None:
            try:
                answer = self.client.query(
                    notebook_id,
                    question,
                    history=history_snapshot,
                    on_event=on_event,
                )
            except Exception as exc:
                err_msg = str(exc)
                self.after(0, lambda m=err_msg: self._finish_chat_error(m))
            else:
                self.after(0, lambda q=question, a=answer: self._finish_chat_turn(q, a))

        threading.Thread(target=worker, daemon=True).start()

    def _begin_chat_turn(self, question: str) -> None:
        self.answer_text.configure(state="normal")
        if not self.chat_history:
            self.answer_text.delete("1.0", tk.END)
        else:
            self.answer_text.insert(tk.END, "─" * 58 + "\n", ("turn_divider",))

        self.answer_text.insert(tk.END, " YOU ", ("user_badge",))
        self.answer_text.insert(tk.END, "\n", ("user_bubble",))
        self.answer_text.insert(tk.END, f"{question}\n\n", ("user_bubble",))

        self.answer_text.insert(tk.END, " LOCAL NOTEBOOK ", ("assistant_badge",))
        self.answer_text.insert(tk.END, "  Copilot Grounded RAG\n", ("assistant_meta",))

        raw_w = self.answer_text.winfo_width()
        card_width = max(320, (raw_w if raw_w > 100 else 640) - 48)
        research_card = _ResearchCard(
            self.answer_text,
            self.COLORS,
            width=card_width,
            scroll_handler=self._forward_chat_scroll,
        )
        self._active_research_card = research_card
        self._research_cards.append(research_card)
        self.answer_text.window_create(tk.END, window=research_card, pady=6)
        self.answer_text.insert(tk.END, "\n", ("assistant_card_line",))

        # Anchor stream marks at the true end of the buffer ("end-1c"), never tk.INSERT.
        self.answer_text.mark_set("stream_start", "end-1c")
        self.answer_text.mark_gravity("stream_start", "left")
        self.answer_text.mark_set("stream_end", "end-1c")
        self.answer_text.mark_gravity("stream_end", "right")
        self.answer_text.mark_set("cursor_mark", "stream_end")
        self.answer_text.mark_gravity("cursor_mark", "right")

        self._active_stream_active = True
        self.chat_status_label.configure(text="Researching sources...")
        self.answer_text.see(tk.END)
        self.answer_text.configure(state="disabled")

    def _handle_research_event(self, event: Dict[str, Any]) -> None:
        if not self._active_stream_active:
            return
        etype = event.get("type")
        if etype == "step" and self._active_research_card is not None:
            step = event.get("step", "")
            status = event.get("status", "running")
            detail = event.get("detail", "")
            matches = event.get("matches")
            self._active_research_card.update_step(step, status, detail, matches=matches)
            if detail:
                self.chat_status_label.configure(text=detail)
            self.answer_text.see(tk.END)
        elif etype == "token":
            delta = event.get("delta", "")
            if delta:
                self._append_stream_token(delta)

    def _append_stream_token(self, delta: str) -> None:
        if not self._active_stream_active:
            return
        self._stream_raw_buffer.append(delta)
        self.answer_text.configure(state="normal")
        self._remove_cursor_if_present()
        self.answer_text.insert("stream_end", delta, ("md_body",))
        self.answer_text.mark_set("cursor_mark", "stream_end")
        self.answer_text.see(tk.END)
        self.answer_text.configure(state="disabled")

    def _remove_cursor_if_present(self) -> None:
        ranges = self.answer_text.tag_ranges("stream_cursor")
        if ranges:
            self.answer_text.delete(ranges[0], ranges[1])

    def _finish_chat_turn(self, question: str, answer: Answer) -> None:
        self._active_stream_active = False
        self._busy_query = False
        self.ask_button.state(["!disabled"])
        self.chat_status_label.configure(text="Grounded answers with citations")

        if self._active_research_card is not None:
            passages = len(self._active_research_card.steps.get("searching", {}).get("matches", []))
            cite_count = len(answer.citations)
            self._active_research_card.finish(
                f"Researched {passages} passage(s)  •  {cite_count} citation(s)"
            )
            self._active_research_card = None

        self.answer_text.configure(state="normal")
        self._remove_cursor_if_present()
        self.answer_text.delete("stream_start", "stream_end")
        # Insert into right-gravity "stream_end" so Markdown blocks appear in forward order.
        insert_markdown(self.answer_text, answer.content, index="stream_end")

        if answer.citations:
            self.answer_text.insert("stream_end", "\nSources\n", ("sources_header",))
            for cite in answer.citations:
                page_str = f" (Page {cite.page_number})" if cite.page_number else ""
                self.answer_text.insert("stream_end", f"[{cite.number}]", ("source_item", "md_citation"))
                self.answer_text.insert(
                    "stream_end",
                    f" {cite.source_title}{page_str}: {cite.snippet.strip()}\n",
                    ("source_item",),
                )

        self.answer_text.insert("stream_end", "\n", ("md_body",))
        self.answer_text.mark_unset("stream_start", "stream_end", "cursor_mark")
        self.answer_text.see(tk.END)
        self.answer_text.configure(state="disabled")

        self.chat_history.append(ChatTurn(role="user", content=question))
        self.chat_history.append(ChatTurn(role="assistant", content=answer.content))

    def _finish_chat_error(self, message: str) -> None:
        self._active_stream_active = False
        self._busy_query = False
        self.ask_button.state(["!disabled"])
        self.chat_status_label.configure(text="Grounded answers with citations")
        if self._active_research_card is not None:
            self._active_research_card.finish("Research interrupted")
            self._active_research_card = None
        self.answer_text.configure(state="normal")
        self._remove_cursor_if_present()
        self.answer_text.mark_unset("stream_start", "stream_end", "cursor_mark")
        self.answer_text.configure(state="disabled")
        messagebox.showerror("Action failed", message, parent=self)

    def _ensure_animation_loop(self) -> None:
        if not self._anim_running:
            self._anim_running = True
            self.after(120, self._tick_animations)

    def _tick_animations(self) -> None:
        if not self._indexing_active and not self._active_stream_active:
            self._anim_running = False
            return

        self._anim_frame += 1
        spinner = _SPINNER_FRAMES[self._anim_frame % len(_SPINNER_FRAMES)]

        if self._indexing_active:
            self.index_stage_label.configure(text=f"{spinner}  {self._indexing_text}")

        if self._active_research_card is not None:
            self._active_research_card.tick(self._anim_frame)

        if self._active_stream_active and "stream_end" in self.answer_text.mark_names():
            self.answer_text.configure(state="normal")
            self._remove_cursor_if_present()
            if (self._anim_frame // 3) % 2 == 0:
                self.answer_text.insert("stream_end", "▍", ("stream_cursor",))
            self.answer_text.configure(state="disabled")

        self.after(120, self._tick_animations)


def main() -> None:
    """Launch the Local Notebook desktop app."""
    app = LocalNotebookDesktop()
    app.mainloop()


if __name__ == "__main__":
    main()
