"""Native desktop interface for Local Notebook with live research, indexing, and Markdown chat."""
from __future__ import annotations

import os
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Any, Callable, Dict, List, Optional

from local_notebook import config as app_config
from local_notebook.config import (
    ASSETS_DIR,
    LIGHT_LOCAL_MODEL,
    RUNTIME_MODE,
    load_user_settings,
    save_user_settings,
)
from local_notebook.hybrid import HybridClient
from local_notebook.study_ui import StudyWindow
from local_notebook.learning_ui import FeedbackBar, LearningSettings
from local_notebook.local.bootstrap import (
    SetupReport,
    ensure_docker_ollama_container,
    format_recommended_model_label,
    get_recommended_models,
    inspect_environment,
    model_matches,
    recommended_local_model,
    resolve_installed_model,
    run_auto_setup,
    start_docker_desktop_windows,
    start_ollama_server,
)
from local_notebook.local.brand_themes import BrandTheme, get_brand_theme, list_brand_themes
from local_notebook.local.slide_deck import SlideDeckGenerator, deck_word_stats
from local_notebook.local.studio import StudioNoteGenerator
from local_notebook.models import (
    Answer,
    ChatTurn,
    Notebook,
    Podcast,
    ResearchReport,
    SlideDeck,
    SlideDiagram,
    SlideItem,
    Source,
    StoryboardAngle,
    StudioNote,
)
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
    """4-Step visual setup & system-model reuse wizard for everyday users."""

    def __init__(
        self,
        parent: tk.Tk,
        colors: Dict[str, str],
        db_path: Any,
        initial_report: Optional[SetupReport],
        on_complete: Callable[[], None],
        on_seed_sample: Callable[[], None],
        auto_start: bool = False,
        runtime_mode: str = RUNTIME_MODE,
        on_runtime_change: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__(parent)
        self.colors = colors
        self.db_path = db_path
        self.on_complete = on_complete
        self.on_seed_sample = on_seed_sample
        self.on_runtime_change = on_runtime_change
        self._running = False
        self._auto_start = auto_start
        self._details_visible = False
        self._recommended_visible = False
        self._ready_to_finish = False
        self._user_picked_model = False
        self._detected_llms: List[str] = []
        self._model_display_to_id: Dict[str, str] = {}
        self._download_vars: Dict[str, tk.BooleanVar] = {}

        saved = load_user_settings()
        rec_model, rec_reason = recommended_local_model()
        detected_init = list(initial_report.detected_llms) if initial_report else []
        saved_llm = saved.get("llm_model")
        if detected_init:
            if saved_llm and model_matches(detected_init, str(saved_llm)):
                initial_model = resolve_installed_model(detected_init, str(saved_llm)) or str(saved_llm)
            else:
                initial_model = initial_report.llm_model
            app_config.set_local_model(initial_model)
        elif saved_llm:
            initial_model = str(saved_llm)
        else:
            initial_model = rec_model
            app_config.set_local_model(initial_model)

        self.runtime_var = tk.StringVar(
            master=self,
            value=initial_report.runtime_mode if initial_report else runtime_mode,
        )
        self.model_var = tk.StringVar(master=self, value=initial_model)
        self.model_display_var = tk.StringVar(master=self, value=initial_model)

        self.title("Local Notebook — Easy 4-Step Setup")
        self.geometry("720x560")
        self.resizable(False, False)
        self.configure(bg=colors["canvas"])
        self.transient(parent)
        _apply_window_icon(self)

        container = tk.Frame(
            self,
            bg=colors["surface"],
            highlightbackground=colors["border"],
            highlightthickness=1,
            padx=22,
            pady=18,
        )
        container.pack(fill="both", expand=True, padx=16, pady=16)

        tk.Label(
            container,
            text="Welcome to Local Notebook — Easy Setup",
            bg=colors["surface"],
            fg=colors["text"],
            font=("Segoe UI", 14, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            container,
            text=rec_reason,
            bg=colors["surface"],
            fg=colors["muted"],
            font=("Segoe UI", 9),
            anchor="w",
        ).pack(fill="x", pady=(2, 10))

        # 4-Step Visual Stepper Strip
        stepper_frame = tk.Frame(container, bg=colors["surface"])
        stepper_frame.pack(fill="x", pady=(0, 12))
        self.step_badges: List[tk.Label] = []
        step_titles = ("1. Check PC", "2. AI Models", "3. Auto-Install", "4. Ready")
        for idx, title in enumerate(step_titles):
            stepper_frame.columnconfigure(idx, weight=1)
            badge = tk.Label(
                stepper_frame,
                text=title,
                bg="#F3F4F6",
                fg=colors["muted"],
                font=("Segoe UI", 8, "bold"),
                pady=6,
                padx=8,
            )
            badge.grid(row=0, column=idx, padx=(0 if idx == 0 else 6, 0), sticky="ew")
            self.step_badges.append(badge)

        # System Model Auto-Detection Banner + Friendly Dropdown
        self.detected_banner = tk.Label(
            container,
            text="Scanning your PC for installed Ollama AI models...",
            bg="#FAF8FF",
            fg=colors["primary_dark"],
            highlightbackground=colors["border"],
            highlightthickness=1,
            font=("Segoe UI", 8, "bold"),
            anchor="w",
            padx=10,
            pady=6,
        )
        self.detected_banner.pack(fill="x", pady=(0, 8))

        model_row = tk.Frame(container, bg=colors["surface"])
        model_row.pack(fill="x", pady=(0, 6))
        self.model_label = tk.Label(
            model_row,
            text="AI Brain Model:",
            bg=colors["surface"],
            fg=colors["text"],
            font=("Segoe UI", 9, "bold"),
        )
        self.model_label.pack(side="left", padx=(0, 8))
        self.model_combo = ttk.Combobox(
            model_row,
            textvariable=self.model_display_var,
            state="readonly",
            width=48,
        )
        self.model_combo.pack(side="left", fill="x", expand=True)
        self.model_combo.bind("<<ComboboxSelected>>", self._on_model_combo_selected)
        self.more_models_btn = ttk.Button(
            model_row,
            text="Download Models",
            style="Secondary.TButton",
            command=self._toggle_recommended_panel,
        )
        self.more_models_btn.pack(side="right", padx=(6, 0))

        self.recommended_frame = tk.Frame(
            container,
            bg="#FAF8FF",
            highlightbackground=colors["border"],
            highlightthickness=1,
            padx=10,
            pady=8,
        )
        tk.Label(
            self.recommended_frame,
            text="Recommended Starter Models (select 1 or more to auto-download):",
            bg="#FAF8FF",
            fg=colors["primary_dark"],
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 4))
        rec_grid = tk.Frame(self.recommended_frame, bg="#FAF8FF")
        rec_grid.pack(fill="x")
        rec_grid.columnconfigure((0, 1), weight=1, uniform="rec")
        for idx, item in enumerate(get_recommended_models()):
            checked = (not detected_init) and (item.ollama_tag == rec_model)
            var = tk.BooleanVar(master=self, value=checked)
            self._download_vars[item.ollama_tag] = var
            cb = tk.Checkbutton(
                rec_grid,
                text=f"{item.name} ({item.size_label}, {item.speed_label})",
                variable=var,
                bg="#FAF8FF",
                activebackground="#FAF8FF",
                fg=colors["text"],
                font=("Segoe UI", 8),
                anchor="w",
                command=lambda tag=item.ollama_tag: self._on_recommended_toggled(tag),
            )
            cb.grid(row=idx // 2, column=idx % 2, sticky="ew", padx=(0, 6), pady=1)

        self.status_anchor = tk.Frame(container, bg=colors["surface"])
        self.status_anchor.pack(fill="x")
        self._populate_model_choices(initial_report)

        self.rows: Dict[str, tk.Label] = {}
        for key, label_text in (
            ("db", "1. Local Library & Database"),
            ("runtime", "2. AI Engine (Ollama)"),
            ("service", "3. Background AI Service"),
            ("embed", "4. Search Memory (Embeddings)"),
            ("llm", "5. AI Brain Model"),
        ):
            lbl = tk.Label(
                container,
                text=f"○  {label_text}: checking...",
                bg=colors["surface"],
                fg=colors["text"],
                font=("Segoe UI", 9),
                anchor="w",
                justify="left",
                wraplength=620,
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

        self.btn_row = tk.Frame(container, bg=colors["surface"])
        self.btn_row.pack(fill="x")

        self.install_btn = ttk.Button(
            self.btn_row,
            text="Auto-Install & Set Up (1 Click)",
            style="App.TButton",
            command=self._on_primary_clicked,
        )
        self.install_btn.pack(side="left")

        self.offline_btn = ttk.Button(
            self.btn_row,
            text="Use Offline Lite Mode",
            style="Secondary.TButton",
            command=self._use_offline_lite,
        )
        self.offline_btn.pack(side="left", padx=(8, 0))

        self.details_btn = ttk.Button(
            self.btn_row,
            text="Show Details",
            style="Secondary.TButton",
            command=self._toggle_details,
        )
        self.details_btn.pack(side="left", padx=(8, 0))

        ttk.Button(
            self.btn_row,
            text="Close",
            style="Secondary.TButton",
            command=self.destroy,
        ).pack(side="right")

        # Advanced / Details pane (collapsed by default for normal users)
        self.details_frame = tk.Frame(container, bg=colors["surface"])

        mode_row = tk.Frame(self.details_frame, bg=colors["surface"])
        mode_row.pack(fill="x", pady=(10, 6))
        tk.Label(
            mode_row,
            text="Advanced Runtime:",
            bg=colors["surface"],
            fg=colors["muted"],
            font=("Segoe UI", 8, "bold"),
        ).pack(side="left", padx=(0, 8))
        ttk.Radiobutton(
            mode_row,
            text="Native Ollama",
            value="native",
            variable=self.runtime_var,
            command=self._on_runtime_toggled,
        ).pack(side="left", padx=(0, 10))
        ttk.Radiobutton(
            mode_row,
            text="Docker Container",
            value="docker",
            variable=self.runtime_var,
            command=self._on_runtime_toggled,
        ).pack(side="left")

        self.recheck_btn = ttk.Button(
            mode_row,
            text="Re-check",
            style="Secondary.TButton",
            command=self._refresh_async,
        )
        self.recheck_btn.pack(side="right")

        self.sample_btn = ttk.Button(
            mode_row,
            text="Load Sample",
            style="Secondary.TButton",
            command=self._load_sample,
        )
        self.sample_btn.pack(side="right", padx=(0, 6))

        term_frame = tk.Frame(
            self.details_frame,
            bg="#14111D",
            highlightbackground="#2E2642",
            highlightthickness=1,
        )
        term_frame.pack(fill="both", expand=True)

        term_scroll = ttk.Scrollbar(term_frame, orient="vertical")
        term_scroll.pack(side="right", fill="y")

        self.terminal_text = tk.Text(
            term_frame,
            bg="#14111D",
            fg="#E2DCF5",
            font=("Consolas", 9),
            relief="flat",
            wrap="word",
            height=8,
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

        self._set_wizard_step(1)
        if initial_report is not None:
            self._apply_report(initial_report)
            self._log_report_summary(initial_report)
            if initial_report.llm_model != initial_model and not initial_report.reused_existing_llm:
                self._refresh_async()
            elif self._auto_start and not initial_report.all_ready:
                self.after(150, self._run_install)
        else:
            self._refresh_async()

    def _set_wizard_step(self, active_step: int) -> None:
        """Highlights steps 1..4 (pass 5 when all 4 steps are complete)."""
        titles = ("1. Check PC", "2. AI Models", "3. Auto-Install", "4. Ready")
        for idx, badge in enumerate(self.step_badges, start=1):
            if idx < active_step:
                badge.configure(text=f"✓ {titles[idx - 1]}", bg="#DCFCE7", fg=self.colors["success"])
            elif idx == active_step:
                badge.configure(text=titles[idx - 1], bg=self.colors["primary"], fg="#FFFFFF")
            else:
                badge.configure(text=titles[idx - 1], bg="#F3F4F6", fg=self.colors["muted"])

    def _sync_dialog_geometry(self) -> None:
        height = 560
        if self._recommended_visible:
            height += 110
        if self._details_visible:
            height += 180
        width = 740 if self._details_visible else 720
        self.geometry(f"{width}x{height}")

    def _set_recommended_visible(self, visible: bool) -> None:
        self._recommended_visible = visible
        if visible:
            self.recommended_frame.pack(fill="x", pady=(0, 8), before=self.status_anchor)
            self.more_models_btn.configure(text="Hide Models")
        else:
            self.recommended_frame.pack_forget()
            self.more_models_btn.configure(text="Download Models")
        self._sync_dialog_geometry()

    def _toggle_recommended_panel(self) -> None:
        self._set_recommended_visible(not self._recommended_visible)

    def _on_recommended_toggled(self, toggled_tag: str) -> None:
        var = self._download_vars.get(toggled_tag)
        if var is not None and var.get():
            self._user_picked_model = True
            self.model_var.set(toggled_tag)
            matched_disp = next((d for d, m in self._model_display_to_id.items() if m.lower() == toggled_tag.lower()), None)
            if matched_disp:
                self.model_display_var.set(matched_disp)
        else:
            checked_tags = [tag for tag, v in self._download_vars.items() if v.get()]
            if checked_tags and self.model_var.get().lower() == toggled_tag.lower():
                self.model_var.set(checked_tags[0])

    def _populate_model_choices(self, report: Optional[SetupReport]) -> None:
        detected_llms = list(report.detected_llms) if report else []
        self._detected_llms = detected_llms
        self._model_display_to_id.clear()
        options: List[str] = []

        for model_name in detected_llms:
            disp = f"{model_name}  (Found on your PC — 0 MB download)"
            options.append(disp)
            self._model_display_to_id[disp] = model_name

        for item in get_recommended_models():
            if not model_matches(detected_llms, item.ollama_tag):
                disp = format_recommended_model_label(item)
                options.append(disp)
                self._model_display_to_id[disp] = item.ollama_tag

        cur_id = self.model_var.get()
        if cur_id and not any(m.lower() == cur_id.lower() for m in self._model_display_to_id.values()):
            disp = f"{cur_id}  (Selected)"
            options.append(disp)
            self._model_display_to_id[disp] = cur_id

        self.model_combo.configure(values=options)
        matched_disp = next(
            (d for d, m in self._model_display_to_id.items() if m.lower() == cur_id.lower()),
            None,
        )
        if not matched_disp:
            matched_disp = options[0]
            self.model_var.set(self._model_display_to_id[matched_disp])
        self.model_display_var.set(matched_disp)

        if len(detected_llms) >= 2:
            self.model_label.configure(text="Active AI Model:")
            self.detected_banner.configure(
                text=f"✓ Found {len(detected_llms)} AI models on your PC — active model selected below (0 MB download):",
                bg="#DCFCE7",
                fg=self.colors["success"],
            )
            if not self._user_picked_model:
                for var in self._download_vars.values():
                    var.set(False)
                if hasattr(self, "recommended_frame"):
                    self._set_recommended_visible(False)
        elif detected_llms:
            self.model_label.configure(text="AI Brain Model:")
            self.detected_banner.configure(
                text=f"✓ Found {len(detected_llms)} AI model(s) already on your PC: {detected_llms[0]} — reuse with 0 MB download!",
                bg="#DCFCE7",
                fg=self.colors["success"],
            )
            if not self._user_picked_model:
                for var in self._download_vars.values():
                    var.set(False)
                if hasattr(self, "recommended_frame"):
                    self._set_recommended_visible(False)
        else:
            self.model_label.configure(text="AI Brain Model:")
            self.detected_banner.configure(
                text="No existing Ollama chat model found — pick from the 6 recommended models below to auto-download:",
                bg="#FAF8FF",
                fg=self.colors["primary_dark"],
            )
            if not self._user_picked_model and not any(v.get() for v in self._download_vars.values()):
                rec_tag, _ = recommended_local_model()
                if rec_tag in self._download_vars:
                    self._download_vars[rec_tag].set(True)
            if hasattr(self, "recommended_frame"):
                self._set_recommended_visible(True)

    def _on_model_combo_selected(self, _event: object = None) -> None:
        disp = self.model_display_var.get()
        chosen_id = self._model_display_to_id.get(disp, disp.split("  ")[0].strip())
        self._user_picked_model = True
        self.model_var.set(chosen_id)
        if chosen_id in self._download_vars:
            self._download_vars[chosen_id].set(True)
        self._on_model_toggled()

    def _on_primary_clicked(self) -> None:
        selected = self.model_var.get()
        selected_is_installed = model_matches(self._detected_llms, selected)
        has_extra_downloads = any(
            var.get() and not model_matches(self._detected_llms, tag)
            for tag, var in self._download_vars.items()
        )
        if self._ready_to_finish and selected_is_installed and not has_extra_downloads:
            app_config.set_local_model(selected)
            save_user_settings({
                "llm_model": selected,
                "embed_model": app_config.get_embedding_model(),
                "runtime_mode": self.runtime_var.get(),
                "offline_lite": False,
                "setup_completed": True,
            })
            self.on_complete()
            self.destroy()
            return
        self._run_install()

    def _toggle_details(self) -> None:
        self._details_visible = not self._details_visible
        if self._details_visible:
            self.details_frame.pack(fill="both", expand=True, pady=(6, 0))
            self.details_btn.configure(text="Hide Details")
        else:
            self.details_frame.pack_forget()
            self.details_btn.configure(text="Show Details")
        self._sync_dialog_geometry()

    def _use_offline_lite(self) -> None:
        save_user_settings({"offline_lite": True})
        self.on_complete()
        self.destroy()

    def _on_model_toggled(self) -> None:
        selected = self.model_var.get()
        app_config.set_local_model(selected)
        save_user_settings({"llm_model": selected, "offline_lite": False})
        self._refresh_async()

    def _on_runtime_toggled(self) -> None:
        mode = self.runtime_var.get()
        save_user_settings({"runtime_mode": mode, "offline_lite": False})
        if self.on_runtime_change is not None:
            self.on_runtime_change(mode)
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
        self._log_terminal(f"$ inspect environment --mode {report.runtime_mode} --db \"{report.db_path}\"", "cmd")
        self._log_terminal(
            f"[{'OK' if report.db_ready else 'ERR'}] Database file: {report.db_path}",
            "ok" if report.db_ready else "err",
        )
        if report.runtime_mode == "docker":
            self._log_terminal(
                f"[{'OK' if report.docker_installed else 'WARN'}] Docker CLI: {report.docker_path or 'Not found'}",
                "ok" if report.docker_installed else "warn",
            )
            self._log_terminal(
                f"[{'OK' if report.docker_running else 'WARN'}] Docker daemon: {'Running' if report.docker_running else 'Stopped'}",
                "ok" if report.docker_running else "warn",
            )
            self._log_terminal(
                f"[{'OK' if report.container_running else 'WARN'}] Container '{report.container_name}': {report.ollama_url}",
                "ok" if report.container_running else "warn",
            )
        else:
            self._log_terminal(
                f"[{'OK' if report.ollama_installed else 'WARN'}] Ollama binary: {report.ollama_path or 'Not found'}",
                "ok" if report.ollama_installed else "warn",
            )
            self._log_terminal(
                f"[{'OK' if report.ollama_running else 'WARN'}] Ollama service: {report.ollama_url}",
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
        self.status_label.configure(text="Checking your system...")
        mode = self.runtime_var.get()
        user_picked = self._user_picked_model
        model = self.model_var.get() if user_picked else None

        def worker() -> None:
            try:
                report = inspect_environment(
                    db_path=self.db_path,
                    runtime_mode=mode,
                    llm_model=model,
                    adopt_existing_models=not user_picked,
                )
            except Exception as exc:
                err_msg = str(exc)
                _safe_after(
                    self,
                    lambda msg=err_msg: self.status_label.configure(
                        text=f"System check error: {msg}", fg=self.colors["danger"]
                    ),
                )
                return

            def _ui() -> None:
                if not self._user_picked_model and report.llm_model:
                    self.model_var.set(report.llm_model)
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
        self._ready_to_finish = False
        self._auto_start = False
        self._set_wizard_step(3)
        mode = self.runtime_var.get()
        selected_model = self.model_var.get()
        extra_llms = [
            tag
            for tag, var in self._download_vars.items()
            if var.get() and not model_matches(self._detected_llms, tag)
        ]
        if self._user_picked_model:
            primary_llm: Optional[str] = selected_model
            preferred_after: Optional[str] = selected_model
        elif self._detected_llms and not extra_llms:
            primary_llm = None
            preferred_after = None
        elif extra_llms:
            primary_llm = extra_llms[0]
            preferred_after = extra_llms[0]
        else:
            primary_llm = selected_model
            preferred_after = selected_model

        if primary_llm:
            save_user_settings({"llm_model": primary_llm, "runtime_mode": mode, "offline_lite": False})
        else:
            save_user_settings({"runtime_mode": mode, "offline_lite": False})

        self.install_btn.state(["disabled"])
        self.recheck_btn.state(["disabled"])
        self.progress.configure(mode="indeterminate", value=0)
        self.progress.start(12)
        self._log_terminal(f"$ local-notebook setup --runtime {mode} --model {primary_llm or 'auto'}", "cmd")

        def on_progress(event: Dict[str, Any]) -> None:
            _safe_after(self, lambda e=event: self._on_progress(e))

        def worker() -> None:
            try:
                report = run_auto_setup(
                    db_path=self.db_path,
                    runtime_mode=mode,
                    llm_model=primary_llm,
                    extra_llm_models=extra_llms,
                    selected_llm_model=preferred_after,
                    adopt_existing_models=not self._user_picked_model,
                    on_progress=on_progress,
                )
            except Exception as exc:
                report = SetupReport(
                    runtime_mode=mode,
                    db_path=str(self.db_path),
                    llm_model=selected_model,
                    errors=[str(exc)],
                )
            _safe_after(self, lambda r=report: self._finish_install(r))

        threading.Thread(target=worker, daemon=True).start()

    def _on_progress(self, event: Dict[str, Any]) -> None:
        detail = event.get("detail", "Setting up...")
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
        if report.llm_model:
            self._user_picked_model = False
            self.model_var.set(report.llm_model)
            app_config.set_local_model(report.llm_model)
            for tag, var in self._download_vars.items():
                if model_matches(report.detected_llms, tag):
                    var.set(False)
        self._apply_report(report)
        self.on_complete()
        if report.errors:
            for err in report.errors:
                self._log_terminal(f"[ERR] {err}", level="err")
            if not self._details_visible:
                self._toggle_details()
            messagebox.showwarning("Setup Needs Attention", "\n".join(report.errors), parent=self)

    def _load_sample(self) -> None:
        self.on_seed_sample()
        self._refresh_async()

    def _apply_report(self, report: SetupReport) -> None:
        def _set(key: str, ok: bool, text: str) -> None:
            icon = "✓" if ok else "○"
            fg = self.colors["success"] if ok else self.colors["warning"]
            self.rows[key].configure(text=f"{icon}  {text}", fg=fg)

        _set(
            "db",
            report.db_ready,
            f"Local Library & Database ready ({report.notebook_count} notebooks)",
        )
        if report.runtime_mode == "docker":
            if report.docker_running:
                rt_ok, rt_txt = True, "Docker Desktop: Running"
            elif report.docker_installed:
                rt_ok, rt_txt = False, "Docker Desktop: Stopped (click Install & Start AI)"
            else:
                rt_ok, rt_txt = False, "Docker Desktop: Not installed yet"
            _set("runtime", rt_ok, rt_txt)

            svc_ok = report.container_running and report.ollama_running
            _set(
                "service",
                svc_ok,
                f"Docker AI Service: Active ({report.ollama_url})" if svc_ok else "Docker AI Service: Waiting to start",
            )
        else:
            _set(
                "runtime",
                report.ollama_installed,
                "AI Engine (Ollama): Installed" if report.ollama_installed else "AI Engine (Ollama): Ready to install (~300 MB)",
            )
            _set(
                "service",
                report.ollama_running,
                "Background AI Service: Running" if report.ollama_running else "Background AI Service: Stopped (starts automatically)",
            )
        self._populate_model_choices(report)
        _set(
            "embed",
            report.embed_ready,
            f"Search Memory ({report.embed_model}): Ready"
            + (" (existing model reused!)" if report.reused_existing_embed else "")
            if report.embed_ready
            else f"Search Memory ({report.embed_model}): Needs download (~275 MB)",
        )
        _set(
            "llm",
            report.llm_ready,
            f"AI Brain ({report.llm_model}): Ready"
            + (" (existing model reused!)" if report.reused_existing_llm else "")
            if report.llm_ready
            else f"AI Brain ({report.llm_model}): Needs download",
        )

        if report.all_ready:
            self._ready_to_finish = True
            self._set_wizard_step(5)
            if report.has_multiple_llms:
                ready_msg = (
                    f"Ready! {len(report.detected_llms)} models installed — "
                    f"active: {report.llm_model} (switch anytime above)."
                )
            else:
                ready_msg = "All 4 steps complete! Your AI models are ready — click below to start."
            self.status_label.configure(
                text=ready_msg,
                fg=self.colors["success"],
            )
            self.progress.configure(mode="determinate", maximum=100, value=100)
            self.install_btn.configure(text="✓ Ready — Start App")
            self.install_btn.state(["!disabled"])
        else:
            self._ready_to_finish = False
            self._set_wizard_step(2 if report.db_ready else 1)
            self.status_label.configure(
                text="Step 2: Confirm your model above, then click 'Auto-Install & Set Up' to finish automatically.",
                fg=self.colors["primary_dark"],
            )
            self.progress.configure(mode="determinate", maximum=100, value=0)
            btn_txt = (
                "Auto-Finish Setup (Uses Existing Model)"
                if report.ollama_installed and report.detected_llms
                else "Auto-Install & Set Up (1 Click)"
            )
            self.install_btn.configure(text=btn_txt)
            self.install_btn.state(["!disabled"])


class _SourcePreviewDialog(tk.Toplevel):
    """Modal viewer displaying parsed text of a notebook source."""

    def __init__(self, parent: tk.Tk, colors: Dict[str, str], source: Source) -> None:
        super().__init__(parent)
        self.title(f"{source.title} — Source Preview")
        self.geometry("680x520")
        self.configure(bg=colors["canvas"])
        self.transient(parent)
        _apply_window_icon(self)

        card = tk.Frame(
            self,
            bg=colors["surface"],
            highlightbackground=colors["border"],
            highlightthickness=1,
            padx=18,
            pady=14,
        )
        card.pack(fill="both", expand=True, padx=16, pady=16)

        header = tk.Frame(card, bg=colors["surface"])
        header.pack(fill="x", pady=(0, 10))
        tk.Label(
            header,
            text=source.title,
            bg=colors["surface"],
            fg=colors["text"],
            font=("Segoe UI", 13, "bold"),
            anchor="w",
        ).pack(side="left")
        tk.Label(
            header,
            text=f"{source.source_type.upper()} • {source.char_count:,} chars",
            bg="#EDE9FE",
            fg=colors["primary_dark"],
            padx=8,
            pady=3,
            font=("Segoe UI", 8, "bold"),
        ).pack(side="right")

        body = tk.Frame(card, bg=colors["surface"])
        body.pack(fill="both", expand=True)
        scroll = ttk.Scrollbar(body, orient="vertical")
        scroll.pack(side="right", fill="y")
        text = tk.Text(
            body,
            bg="#FAF8FF",
            fg=colors["text"],
            font=("Segoe UI", 10),
            relief="flat",
            wrap="word",
            padx=12,
            pady=10,
            yscrollcommand=scroll.set,
        )
        text.pack(side="left", fill="both", expand=True)
        scroll.configure(command=text.yview)
        text.insert("1.0", source.raw_text or "(Empty source)")
        text.configure(state="disabled")

        ttk.Button(card, text="Close", style="Secondary.TButton", command=self.destroy).pack(
            anchor="e", pady=(10, 0)
        )


def _draw_vector_icon(
    canvas: tk.Canvas,
    icon_key: str,
    color: str,
    size: int = 22,
    ox: int = 0,
    oy: int = 0,
) -> None:
    """Draws crisp geometric vector icons directly on a Tkinter Canvas."""
    s = size / 24.0
    x = lambda v: ox + v * s
    y = lambda v: oy + v * s

    if icon_key == "flow":
        canvas.create_rectangle(x(2), y(4), x(9), y(10), outline=color, width=2)
        canvas.create_rectangle(x(15), y(14), x(22), y(20), outline=color, width=2)
        canvas.create_line(x(9), y(7), x(13), y(7), x(13), y(17), x(15), y(17), fill=color, width=2, arrow=tk.LAST)
    elif icon_key == "layers":
        canvas.create_polygon(x(12), y(2), x(21), y(7), x(12), y(12), x(3), y(7), outline=color, fill="", width=2)
        canvas.create_line(x(3), y(13), x(12), y(18), x(21), y(13), fill=color, width=2)
        canvas.create_line(x(3), y(17), x(12), y(22), x(21), y(17), fill=color, width=2)
    elif icon_key == "cpu":
        canvas.create_rectangle(x(5), y(5), x(19), y(19), outline=color, width=2)
        canvas.create_rectangle(x(9), y(9), x(15), y(15), outline=color, width=1.8)
        for p in (9, 15):
            canvas.create_line(x(p), y(2), x(p), y(5), fill=color, width=2)
            canvas.create_line(x(p), y(19), x(p), y(22), fill=color, width=2)
            canvas.create_line(x(2), y(p), x(5), y(p), fill=color, width=2)
            canvas.create_line(x(19), y(p), x(22), y(p), fill=color, width=2)
    elif icon_key == "database":
        canvas.create_oval(x(4), y(3), x(20), y(9), outline=color, width=2)
        canvas.create_line(x(4), y(6), x(4), y(18), fill=color, width=2)
        canvas.create_line(x(20), y(6), x(20), y(18), fill=color, width=2)
        canvas.create_arc(x(4), y(10), x(20), y(15), start=180, extent=180, style="arc", outline=color, width=2)
        canvas.create_arc(x(4), y(15), x(20), y(21), start=180, extent=180, style="arc", outline=color, width=2)
    elif icon_key == "shield":
        canvas.create_polygon(x(12), y(2), x(20), y(6), x(19), y(14), x(12), y(22), x(5), y(14), x(4), y(6), outline=color, fill="", width=2)
    elif icon_key == "search":
        canvas.create_oval(x(4), y(4), x(16), y(16), outline=color, width=2)
        canvas.create_line(x(14.5), y(14.5), x(21), y(21), fill=color, width=2.5)
    elif icon_key == "chart":
        canvas.create_line(x(3), y(3), x(3), y(20), x(21), y(20), fill=color, width=2)
        canvas.create_rectangle(x(6), y(11), x(9), y(20), fill=color, outline=color)
        canvas.create_rectangle(x(11), y(6), x(14), y(20), fill=color, outline=color)
        canvas.create_rectangle(x(16), y(13), x(19), y(20), fill=color, outline=color)
    else:  # spark
        canvas.create_polygon(
            x(12), y(2), x(14.5), y(9.5), x(22), y(12), x(14.5), y(14.5),
            x(12), y(22), x(9.5), y(14.5), x(2), y(12), x(9.5), y(9.5),
            outline=color, fill=color,
        )


def _draw_flowchart_canvas(
    canvas: tk.Canvas,
    diagram: SlideDiagram,
    theme: BrandTheme,
) -> None:
    """Renders aligned flowchart boxes, vector icons, and directional arrows on a Tk Canvas."""
    canvas.delete("all")
    nodes = diagram.nodes[:5]
    if not nodes:
        return

    w = max(360, int(canvas.winfo_width() or 420))
    h = max(210, int(canvas.winfo_height() or 240))
    cols = 2 if len(nodes) > 3 else len(nodes)
    rows = (len(nodes) + cols - 1) // cols

    pad_x, pad_y = 14, 18
    gap_x = 24
    gap_y = 26
    box_w = max(110, int((w - pad_x * 2 - gap_x * (cols - 1)) / cols))
    box_h = max(62, min(86, int((h - pad_y * 2 - gap_y * max(0, rows - 1)) / rows)))

    positions: Dict[str, tuple[int, int, int, int]] = {}
    for idx, node in enumerate(nodes):
        r = idx // cols
        c = idx % cols
        x1 = pad_x + c * (box_w + gap_x)
        y1 = pad_y + r * (box_h + gap_y)
        x2 = x1 + box_w
        y2 = y1 + box_h
        positions[node.id] = (x1, y1, x2, y2)

        canvas.create_rectangle(
            x1, y1, x2, y2,
            fill=theme.accent_soft,
            outline=theme.border,
            width=1,
        )
        canvas.create_oval(x1 + 10, y1 + 10, x1 + 34, y1 + 34, fill=theme.accent, outline=theme.accent)
        _draw_vector_icon(canvas, node.icon, "#FFFFFF", size=14, ox=x1 + 15, oy=y1 + 15)
        canvas.create_text(
            x1 + 42, y1 + 22,
            text=f"STEP {idx + 1}",
            anchor="w",
            fill=theme.badge_fg,
            font=("Segoe UI", 7, "bold"),
        )
        canvas.create_text(
            x1 + 12, y1 + 46,
            text=node.label[:22],
            anchor="w",
            fill=theme.text_primary,
            font=("Segoe UI", 9, "bold"),
            width=box_w - 20,
        )
        if node.note and box_h >= 66:
            canvas.create_text(
                x1 + 12, y2 - 12,
                text=node.note[:26],
                anchor="w",
                fill=theme.text_muted,
                font=("Segoe UI", 7),
            )

    for edge in diagram.edges:
        if edge.source not in positions or edge.target not in positions:
            continue
        sx1, sy1, sx2, sy2 = positions[edge.source]
        tx1, ty1, tx2, ty2 = positions[edge.target]
        scx, scy = (sx1 + sx2) // 2, (sy1 + sy2) // 2
        tcx, tcy = (tx1 + tx2) // 2, (ty1 + ty2) // 2
        if abs(scy - tcy) < 12 and sx2 < tx1:
            canvas.create_line(sx2 + 2, scy, tx1 - 2, tcy, fill=theme.accent, width=2.2, arrow=tk.LAST)
        elif sy2 < ty1:
            canvas.create_line(scx, sy2 + 2, tcx, ty1 - 2, fill=theme.accent, width=2.2, arrow=tk.LAST)
        else:
            canvas.create_line(sx2 + 2, scy, tx1 - 2, tcy, fill=theme.accent, width=2.0, arrow=tk.LAST)


class _SlideDeckOptionsDialog(tk.Toplevel):
    """Storyboarding + Brand Theme + Executive Editing options dialog before generating slides."""

    def __init__(
        self,
        parent: tk.Tk,
        colors: Dict[str, str],
        notebook_title: str,
        on_storyboard: Optional[Callable[[str], List[StoryboardAngle]]] = None,
    ) -> None:
        super().__init__(parent)
        self.colors = colors
        self.notebook_title = notebook_title
        self.on_storyboard = on_storyboard
        self.angles: List[StoryboardAngle] = []
        self.selected_angle: Optional[StoryboardAngle] = None
        self._busy_storyboard = False

        self.title("AI Slide Deck & Storyboard Studio")
        self.geometry("760x560")
        self.minsize(660, 480)
        self.configure(bg=colors["canvas"])
        self.transient(parent)
        self.grab_set()
        _apply_window_icon(self)

        self.result: Optional[Dict[str, Any]] = None
        self._saved = load_user_settings()
        self._themes = list_brand_themes()

        self._build_ui()
        self.bind("<Escape>", lambda _e: self.destroy())

    def _build_ui(self) -> None:
        card = tk.Frame(
            self,
            bg=self.colors["surface"],
            highlightbackground=self.colors["border"],
            highlightthickness=1,
            padx=20,
            pady=16,
        )
        card.pack(fill="both", expand=True, padx=14, pady=14)

        tk.Label(
            card,
            text="🎞  AI Presentation Architect",
            bg=self.colors["surface"],
            fg=self.colors["text"],
            font=("Segoe UI", 14, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            card,
            text=f"Storyboard narrative angles, lock your Brand Master, and synthesize grounded slides for '{self.notebook_title}'",
            bg=self.colors["surface"],
            fg=self.colors["muted"],
            font=("Segoe UI", 9),
            anchor="w",
        ).pack(fill="x", pady=(2, 12))

        # Controls Row 1: Slide count + Focus topic
        row1 = tk.Frame(card, bg=self.colors["surface"])
        row1.pack(fill="x", pady=(0, 8))

        tk.Label(row1, text="Slides:", bg=self.colors["surface"], fg=self.colors["text"], font=("Segoe UI", 9, "bold")).pack(side="left")
        self.count_var = tk.IntVar(value=7)
        for n in (5, 7, 10):
            ttk.Radiobutton(row1, text=f"{n}", value=n, variable=self.count_var).pack(side="left", padx=(8, 4))

        tk.Label(row1, text="   Focus:", bg=self.colors["surface"], fg=self.colors["text"], font=("Segoe UI", 9, "bold")).pack(side="left", padx=(8, 4))
        self.topic_entry = ttk.Entry(row1, font=("Segoe UI", 10))
        self.topic_entry.pack(side="left", fill="x", expand=True)
        self.topic_entry.focus_set()

        # Controls Row 2: Locked Brand Theme + Brand Label + 6-word condensation
        row2 = tk.Frame(card, bg=self.colors["surface"])
        row2.pack(fill="x", pady=(0, 10))

        tk.Label(row2, text="Brand Theme:", bg=self.colors["surface"], fg=self.colors["text"], font=("Segoe UI", 9, "bold")).pack(side="left")
        theme_names = [t.name for t in self._themes]
        default_tid = str(self._saved.get("brand_theme_id", "midnight_plum"))
        default_name = next((t.name for t in self._themes if t.id == default_tid), theme_names[0])
        self.theme_var = tk.StringVar(value=default_name)
        self.theme_combo = ttk.Combobox(row2, textvariable=self.theme_var, values=theme_names, state="readonly", width=18)
        self.theme_combo.pack(side="left", padx=(6, 12))

        tk.Label(row2, text="Brand Footer:", bg=self.colors["surface"], fg=self.colors["text"], font=("Segoe UI", 9, "bold")).pack(side="left")
        self.brand_entry = ttk.Entry(row2, width=18, font=("Segoe UI", 9))
        self.brand_entry.insert(0, str(self._saved.get("brand_label", "LOCAL NOTEBOOK")))
        self.brand_entry.pack(side="left", padx=(6, 12))

        self.concise_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            row2,
            text="✂ Condense to ≤6-word bullets",
            variable=self.concise_var,
        ).pack(side="left")

        # Storyboarding Section
        sb_bar = tk.Frame(card, bg="#FAF8FF", highlightbackground=self.colors["border"], highlightthickness=1, padx=12, pady=8)
        sb_bar.pack(fill="x", pady=(2, 8))
        tk.Label(
            sb_bar,
            text="1. Storyboarding: Brainstorm & Critique 3 Narrative Angles before building slides",
            bg="#FAF8FF",
            fg=self.colors["primary_dark"],
            font=("Segoe UI", 9, "bold"),
            anchor="w",
        ).pack(side="left", fill="x", expand=True)

        if self.on_storyboard is not None:
            self.sb_btn = ttk.Button(
                sb_bar,
                text="✨ Storyboard 3 Angles",
                style="Secondary.TButton",
                command=self._run_storyboard,
            )
            self.sb_btn.pack(side="right")

        self.storyboard_status = tk.Label(
            card,
            text="Optional: Click '✨ Storyboard 3 Angles' to pick the strongest narrative, or click 'Generate Deck' directly.",
            bg=self.colors["surface"],
            fg=self.colors["muted"],
            font=("Segoe UI", 8),
            anchor="w",
        )
        self.storyboard_status.pack(fill="x", pady=(0, 6))

        self.angles_frame = tk.Frame(card, bg=self.colors["surface"])
        self.angles_frame.pack(fill="both", expand=True)

        btns = tk.Frame(card, bg=self.colors["surface"])
        btns.pack(fill="x", pady=(10, 0))
        ttk.Button(btns, text="Cancel", style="Secondary.TButton", command=self.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(btns, text="Generate Slide Deck", style="App.TButton", command=self._submit).pack(side="right")

    def _run_storyboard(self) -> None:
        if self._busy_storyboard or not self.on_storyboard:
            return
        self._busy_storyboard = True
        self.sb_btn.state(["disabled"])
        self.storyboard_status.configure(text="⏳ LLM is drafting & critiquing 3 narrative angles...")
        topic = self.topic_entry.get().strip()

        def worker() -> None:
            try:
                angles = self.on_storyboard(topic)
            except Exception as exc:
                _safe_after(self, lambda m=str(exc): self._on_storyboard_error(m))
            else:
                _safe_after(self, lambda a=angles: self._on_storyboard_done(a))

        threading.Thread(target=worker, daemon=True).start()

    def _on_storyboard_error(self, msg: str) -> None:
        self._busy_storyboard = False
        if getattr(self, "sb_btn", None) is not None:
            self.sb_btn.state(["!disabled"])
        self.storyboard_status.configure(text=f"Storyboarding note: {msg}")

    def _on_storyboard_done(self, angles: List[StoryboardAngle]) -> None:
        self._busy_storyboard = False
        if getattr(self, "sb_btn", None) is not None:
            self.sb_btn.state(["!disabled"])
        self.angles = angles
        rec = next((a for a in angles if a.recommended), angles[0] if angles else None)
        self.selected_angle = rec
        self.storyboard_status.configure(text="Select a narrative angle below (recommended angle pre-selected):")
        self._render_angle_cards()

    def _render_angle_cards(self) -> None:
        for child in self.angles_frame.winfo_children():
            child.destroy()

        if not self.angles:
            return
        for c in range(len(self.angles)):
            self.angles_frame.columnconfigure(c, weight=1)

        for idx, angle in enumerate(self.angles):
            is_sel = self.selected_angle is not None and self.selected_angle.id == angle.id
            bg = "#F3EEFF" if is_sel else "#FAF8FF"
            border = self.colors["primary"] if is_sel else self.colors["border"]
            tile = tk.Frame(
                self.angles_frame,
                bg=bg,
                highlightbackground=border,
                highlightthickness=2 if is_sel else 1,
                padx=10,
                pady=10,
                cursor="hand2",
            )
            tile.grid(row=0, column=idx, padx=4, pady=2, sticky="nsew")

            hdr = tk.Frame(tile, bg=bg)
            hdr.pack(fill="x")
            title_lbl = tk.Label(
                hdr,
                text=angle.title,
                bg=bg,
                fg=self.colors["primary_dark"] if is_sel else self.colors["text"],
                font=("Segoe UI", 9, "bold"),
                wraplength=190,
                justify="left",
                anchor="w",
                cursor="hand2",
            )
            title_lbl.pack(side="left", fill="x", expand=True)
            if angle.recommended:
                tk.Label(
                    hdr,
                    text="★ BEST",
                    bg="#DCFCE7",
                    fg=self.colors["success"],
                    font=("Segoe UI", 7, "bold"),
                    padx=5,
                    pady=1,
                ).pack(side="right", anchor="n")

            hook_lbl = tk.Label(
                tile,
                text=angle.hook,
                bg=bg,
                fg=self.colors["text"],
                font=("Segoe UI", 8),
                wraplength=200,
                justify="left",
                anchor="w",
                cursor="hand2",
            )
            hook_lbl.pack(fill="x", pady=(6, 6))

            arc_text = "\n".join(f"{i}. {b}" for i, b in enumerate(angle.arc[:4], start=1))
            arc_lbl = tk.Label(
                tile,
                text=arc_text,
                bg=bg,
                fg=self.colors["muted"],
                font=("Segoe UI", 8),
                wraplength=200,
                justify="left",
                anchor="w",
                cursor="hand2",
            )
            arc_lbl.pack(fill="x", pady=(0, 6))

            critique_lbl = tk.Label(
                tile,
                text=f"✓ {angle.strength}\n⚠ {angle.risk}",
                bg=bg,
                fg=self.colors["muted"],
                font=("Segoe UI", 7),
                wraplength=200,
                justify="left",
                anchor="w",
                cursor="hand2",
            )
            critique_lbl.pack(fill="x")

            for w in (tile, hdr, title_lbl, hook_lbl, arc_lbl, critique_lbl):
                w.bind("<Button-1>", lambda _e, a=angle: self._pick_angle(a))

    def _pick_angle(self, angle: StoryboardAngle) -> None:
        self.selected_angle = angle
        self._render_angle_cards()

    def _submit(self) -> None:
        selected_name = self.theme_var.get()
        theme_obj = next((t for t in self._themes if t.name == selected_name), self._themes[0])
        brand_lbl = self.brand_entry.get().strip() or "LOCAL NOTEBOOK"
        save_user_settings({"brand_theme_id": theme_obj.id, "brand_label": brand_lbl})
        self.result = {
            "slide_count": int(self.count_var.get()),
            "topic": self.topic_entry.get().strip(),
            "theme_id": theme_obj.id,
            "brand_label": brand_lbl,
            "concise_bullets": bool(self.concise_var.get()),
            "angle": self.selected_angle,
        }
        self.destroy()


class _SlideDeckViewerDialog(tk.Toplevel):
    """Interactive built-in Slide Master viewer with flowcharts, vector icons, theme lock, and 6-word editing."""

    def __init__(
        self,
        parent: tk.Tk,
        colors: Dict[str, str],
        deck: SlideDeck,
        on_export_html: Optional[Callable[[SlideDeck], Any]] = None,
        on_export_md: Optional[Callable[[SlideDeck], Any]] = None,
        on_export_pptx: Optional[Callable[[SlideDeck, Optional[Path]], Any]] = None,
        on_export_pdf: Optional[Callable[[SlideDeck, Optional[Path]], Any]] = None,
        on_condense_deck: Optional[Callable[[SlideDeck, Optional[int]], SlideDeck]] = None,
        on_theme_change: Optional[Callable[[SlideDeck, str], SlideDeck]] = None,
    ) -> None:
        super().__init__(parent)
        self.colors = colors
        self.deck = deck
        self.on_export_html = on_export_html
        self.on_export_md = on_export_md
        self.on_export_pptx = on_export_pptx
        self.on_export_pdf = on_export_pdf
        self.on_condense_deck = on_condense_deck
        self.on_theme_change = on_theme_change
        self.current_index = 0
        self._themes = list_brand_themes()

        self.title(f"{deck.title} — AI Slide Deck")
        self.geometry("1120x740")
        self.minsize(880, 580)
        self.configure(bg=colors["canvas"])
        self.transient(parent)
        _apply_window_icon(self)

        self._build_ui()
        self.bind("<Left>", lambda _e: self.prev_slide())
        self.bind("<Right>", lambda _e: self.next_slide())
        self.bind("<Escape>", lambda _e: self.destroy())
        self._render_current_slide()

    def _build_ui(self) -> None:
        top = tk.Frame(self, bg=self.colors["surface"], highlightbackground=self.colors["border"], highlightthickness=1)
        top.pack(fill="x")
        top_inner = tk.Frame(top, bg=self.colors["surface"], padx=16, pady=10)
        top_inner.pack(fill="x")

        left_t = tk.Frame(top_inner, bg=self.colors["surface"])
        left_t.pack(side="left", fill="x", expand=True)
        tk.Label(
            left_t,
            text=f"🎞  {self.deck.title}",
            bg=self.colors["surface"],
            fg=self.colors["text"],
            font=("Segoe UI", 12, "bold"),
            anchor="w",
        ).pack(anchor="w")
        self.counter_label = tk.Label(
            left_t,
            text="",
            bg=self.colors["surface"],
            fg=self.colors["muted"],
            font=("Segoe UI", 8),
            anchor="w",
        )
        self.counter_label.pack(anchor="w")

        actions = tk.Frame(top_inner, bg=self.colors["surface"])
        actions.pack(side="right")

        # Brand Theme lock selector
        active_theme = get_brand_theme(self.deck.theme_id, self.deck.brand_label)
        self.theme_var = tk.StringVar(value=active_theme.name)
        self.theme_combo = ttk.Combobox(
            actions,
            textvariable=self.theme_var,
            values=[t.name for t in self._themes],
            state="readonly",
            width=15,
        )
        self.theme_combo.pack(side="left", padx=(0, 8))
        self.theme_combo.bind("<<ComboboxSelected>>", self._handle_theme_selected)

        # Executive 6-word bullet tightening controls
        self.tight_slide_btn = ttk.Button(
            actions,
            text="✂ Tighten Slide",
            style="Secondary.TButton",
            command=self._handle_condense_slide,
        )
        self.tight_slide_btn.pack(side="left", padx=(0, 4))
        self.tight_all_btn = ttk.Button(
            actions,
            text="✂ Tighten All",
            style="Secondary.TButton",
            command=self._handle_condense_all,
        )
        self.tight_all_btn.pack(side="left", padx=(0, 10))

        self.prev_btn = ttk.Button(actions, text="←", style="Secondary.TButton", width=3, command=self.prev_slide)
        self.prev_btn.pack(side="left", padx=(0, 4))
        self.next_btn = ttk.Button(actions, text="→", style="App.TButton", width=3, command=self.next_slide)
        self.next_btn.pack(side="left", padx=(0, 10))

        self.pptx_btn = ttk.Button(
            actions,
            text="📊 PPTX",
            style="Secondary.TButton",
            command=self._handle_export_pptx,
        )
        self.pptx_btn.pack(side="left", padx=(0, 4))
        self.pdf_btn = ttk.Button(
            actions,
            text="📄 PDF",
            style="Secondary.TButton",
            command=self._handle_export_pdf,
        )
        self.pdf_btn.pack(side="left", padx=(0, 4))

        if self.on_export_html is not None:
            ttk.Button(
                actions,
                text="🌐 HTML",
                style="Secondary.TButton",
                command=self._handle_export_html,
            ).pack(side="left", padx=(0, 4))
        if self.on_export_md is not None:
            ttk.Button(
                actions,
                text="📝 MD",
                style="Secondary.TButton",
                command=self._handle_export_md,
            ).pack(side="left")

        body = tk.Frame(self, bg=self.colors["canvas"])
        body.pack(fill="both", expand=True, padx=16, pady=12)

        # Left slide filmstrip
        strip_card = tk.Frame(
            body,
            bg=self.colors["surface"],
            highlightbackground=self.colors["border"],
            highlightthickness=1,
            width=215,
        )
        strip_card.pack(side="left", fill="y", padx=(0, 14))
        strip_card.pack_propagate(False)

        tk.Label(
            strip_card,
            text="SLIDES",
            bg=self.colors["surface"],
            fg=self.colors["muted"],
            font=("Segoe UI", 8, "bold"),
            padx=12,
            pady=9,
            anchor="w",
        ).pack(fill="x")
        tk.Frame(strip_card, bg=self.colors["border"], height=1).pack(fill="x")

        strip_canvas = tk.Canvas(strip_card, bg=self.colors["surface"], highlightthickness=0, bd=0)
        strip_scroll = ttk.Scrollbar(strip_card, orient="vertical", command=strip_canvas.yview)
        strip_canvas.configure(yscrollcommand=strip_scroll.set)
        strip_scroll.pack(side="right", fill="y")
        strip_canvas.pack(side="left", fill="both", expand=True, padx=6, pady=6)

        self.filmstrip_frame = tk.Frame(strip_canvas, bg=self.colors["surface"])
        win = strip_canvas.create_window((0, 0), window=self.filmstrip_frame, anchor="nw")
        self.filmstrip_frame.bind(
            "<Configure>", lambda _e: strip_canvas.configure(scrollregion=strip_canvas.bbox("all"))
        )
        strip_canvas.bind("<Configure>", lambda e: strip_canvas.itemconfigure(win, width=e.width))

        # Right Slide Master Stage + Speaker Notes
        right_col = tk.Frame(body, bg=self.colors["canvas"])
        right_col.pack(side="left", fill="both", expand=True)

        self.slide_stage = tk.Frame(
            right_col,
            bg="#FFFFFF",
            highlightbackground=self.colors["border"],
            highlightthickness=1,
        )
        self.slide_stage.pack(fill="both", expand=True)

        self.slide_inner = tk.Frame(
            self.slide_stage,
            bg="#FFFFFF",
            padx=active_theme.margin_x,
            pady=active_theme.margin_y,
        )
        self.slide_inner.pack(fill="both", expand=True)

        self.master_footer = tk.Frame(self.slide_stage, bg="#FFFFFF", padx=active_theme.margin_x, pady=8)
        self.master_footer.pack(fill="x", side="bottom")
        self.footer_left = tk.Label(
            self.master_footer,
            text=active_theme.brand_label,
            bg="#FFFFFF",
            fg=self.colors["muted"],
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        )
        self.footer_left.pack(side="left")
        self.footer_right = tk.Label(
            self.master_footer,
            text="",
            bg="#FFFFFF",
            fg=self.colors["muted"],
            font=("Segoe UI", 8),
            anchor="e",
        )
        self.footer_right.pack(side="right")

        notes_card = tk.Frame(
            right_col,
            bg="#FAF8FF",
            highlightbackground=self.colors["border"],
            highlightthickness=1,
            padx=16,
            pady=10,
        )
        notes_card.pack(fill="x", pady=(10, 0))
        tk.Label(
            notes_card,
            text="🎤 SPEAKER NOTES",
            bg="#FAF8FF",
            fg=self.colors["primary_dark"],
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        ).pack(fill="x")
        self.notes_label = tk.Label(
            notes_card,
            text="",
            bg="#FAF8FF",
            fg=self.colors["text"],
            font=("Segoe UI", 9),
            wraplength=760,
            justify="left",
            anchor="w",
        )
        self.notes_label.pack(fill="x", pady=(3, 0))

    def select_slide(self, index: int) -> None:
        if not self.deck.slides:
            return
        self.current_index = max(0, min(len(self.deck.slides) - 1, index))
        self._render_current_slide()

    def prev_slide(self) -> None:
        if self.current_index > 0:
            self.select_slide(self.current_index - 1)

    def next_slide(self) -> None:
        if self.current_index < len(self.deck.slides) - 1:
            self.select_slide(self.current_index + 1)

    def _render_current_slide(self) -> None:
        for child in self.filmstrip_frame.winfo_children():
            child.destroy()
        for child in self.slide_inner.winfo_children():
            child.destroy()

        theme = get_brand_theme(self.deck.theme_id, brand_label=self.deck.brand_label)
        slides = self.deck.slides
        if not slides:
            self.counter_label.configure(text="0 slides")
            return

        for idx, item in enumerate(slides):
            active = idx == self.current_index
            bg = theme.badge_bg if active else "#FAF8FF"
            border = theme.accent if active else theme.border
            diag_badge = " ⬡" if (item.diagram and item.diagram.nodes) else ""
            tile = tk.Frame(
                self.filmstrip_frame,
                bg=bg,
                highlightbackground=border,
                highlightthickness=1,
                padx=8,
                pady=7,
                cursor="hand2",
            )
            tile.pack(fill="x", pady=3)
            lbl = tk.Label(
                tile,
                text=f"{item.index}. {item.title}{diag_badge}",
                bg=bg,
                fg=theme.badge_fg if active else theme.text_primary,
                font=("Segoe UI", 8, "bold" if active else "normal"),
                wraplength=172,
                justify="left",
                anchor="w",
                cursor="hand2",
            )
            lbl.pack(fill="x")
            for w in (tile, lbl):
                w.bind("<Button-1>", lambda _e, i=idx: self.select_slide(i))

        slide: SlideItem = slides[self.current_index]
        stats = deck_word_stats(self.deck)
        angle_note = f"  •  Angle: {self.deck.angle_title}" if self.deck.angle_title else ""
        self.counter_label.configure(
            text=(
                f"Slide {slide.index} of {len(slides)}  •  {theme.name} Master  •  "
                f"{stats['words']} bullet words (~{stats['avg_per_bullet']}/bullet){angle_note}"
            )
        )

        is_dark = slide.layout in ("title", "takeaways")
        stage_bg = theme.title_bg if is_dark else theme.surface_bg
        fg_main = theme.title_fg if is_dark else theme.text_primary
        fg_sub = theme.secondary if is_dark else theme.text_muted
        clean_title = slide.title.strip().rstrip(".")

        self.slide_stage.configure(bg=stage_bg, highlightbackground=theme.border)
        self.slide_inner.configure(bg=stage_bg, padx=theme.margin_x, pady=theme.margin_y)
        self.master_footer.configure(bg=stage_bg, padx=theme.margin_x)
        self.footer_left.configure(text=theme.brand_label, bg=stage_bg, fg=fg_sub)
        self.footer_right.configure(text=f"{theme.name}  •  {slide.index}/{len(slides)}", bg=stage_bg, fg=fg_sub)

        meta_row = tk.Frame(self.slide_inner, bg=stage_bg)
        meta_row.pack(fill="x", pady=(0, 12))

        icon_canvas = tk.Canvas(
            meta_row,
            width=32,
            height=32,
            bg=stage_bg,
            highlightthickness=0,
            bd=0,
        )
        icon_canvas.pack(side="left", padx=(0, 8))
        circ_fill = theme.dark_card_bg if is_dark else theme.accent_soft
        icon_fg = theme.secondary if is_dark else theme.accent
        icon_canvas.create_oval(2, 2, 30, 30, fill=circ_fill, outline=circ_fill)
        _draw_vector_icon(icon_canvas, slide.icon, icon_fg, size=18, ox=7, oy=7)

        tk.Label(
            meta_row,
            text=slide.layout.upper(),
            bg=theme.dark_card_bg if is_dark else theme.badge_bg,
            fg=theme.secondary if is_dark else theme.badge_fg,
            font=(theme.body_font, 8, "bold"),
            padx=9,
            pady=3,
        ).pack(side="left")

        if slide.key_stat:
            tk.Label(
                meta_row,
                text=f"★  {slide.key_stat}",
                bg="#DCFCE7" if not is_dark else theme.dark_card_bg,
                fg=self.colors["success"] if not is_dark else theme.secondary,
                font=(theme.body_font, 8, "bold"),
                padx=9,
                pady=3,
            ).pack(side="left", padx=(8, 0))

        tk.Label(
            self.slide_inner,
            text=clean_title,
            bg=stage_bg,
            fg=fg_main,
            font=(theme.header_font, 23 if slide.layout == "title" else 20, "bold"),
            wraplength=760,
            justify="left",
            anchor="w",
        ).pack(fill="x")

        if slide.subtitle:
            tk.Label(
                self.slide_inner,
                text=slide.subtitle,
                bg=stage_bg,
                fg=fg_sub,
                font=(theme.body_font, 11),
                wraplength=760,
                justify="left",
                anchor="w",
            ).pack(fill="x", pady=(4, 14))
        else:
            tk.Frame(self.slide_inner, bg=stage_bg, height=10).pack()

        has_diagram = bool(slide.diagram and slide.diagram.nodes)
        content_grid = tk.Frame(self.slide_inner, bg=stage_bg)
        content_grid.pack(fill="both", expand=True)

        if slide.layout == "title":
            chips_row = tk.Frame(content_grid, bg=stage_bg)
            chips_row.pack(anchor="w", pady=(14, 0))
            for chip in slide.bullets[:3]:
                tk.Label(
                    chips_row,
                    text=chip,
                    bg=theme.dark_card_bg,
                    fg=theme.secondary,
                    font=(theme.body_font, 10, "bold"),
                    padx=14,
                    pady=9,
                ).pack(side="left", padx=(0, 10))
        elif slide.layout == "stat" or (slide.layout == "content" and slide.key_stat and not has_diagram):
            spot = tk.Frame(content_grid, bg=theme.title_bg, padx=22, pady=20, width=290)
            spot.pack(side="left", fill="y", padx=(0, 16))
            spot.pack_propagate(False)
            tk.Label(
                spot,
                text=slide.key_stat or f"{len(slide.bullets)} Insights",
                bg=theme.title_bg,
                fg=theme.secondary,
                font=(theme.header_font, 28, "bold"),
                wraplength=245,
                justify="left",
                anchor="w",
            ).pack(anchor="w", pady=(24, 8))
            tk.Label(
                spot,
                text=slide.subtitle or clean_title,
                bg=theme.title_bg,
                fg=theme.title_fg,
                font=(theme.body_font, 10),
                wraplength=245,
                justify="left",
                anchor="w",
            ).pack(anchor="w")

            stack = tk.Frame(content_grid, bg=stage_bg)
            stack.pack(side="left", fill="both", expand=True)
            for bi, bullet in enumerate(slide.bullets[:4]):
                card = tk.Frame(stack, bg=theme.accent_soft, padx=12, pady=10)
                card.pack(fill="x", pady=4)
                tk.Label(
                    card,
                    text=f" {bi + 1} ",
                    bg=theme.accent,
                    fg="#FFFFFF",
                    font=(theme.body_font, 9, "bold"),
                    padx=4,
                    pady=2,
                ).pack(side="left", padx=(0, 10))
                tk.Label(
                    card,
                    text=bullet,
                    bg=theme.accent_soft,
                    fg=theme.text_primary,
                    font=(theme.body_font, 11, "bold" if len(bullet.split()) <= 6 else "normal"),
                    wraplength=390,
                    justify="left",
                    anchor="w",
                ).pack(side="left", fill="x", expand=True)
        elif slide.layout == "comparison":
            content_grid.columnconfigure(0, weight=1)
            content_grid.columnconfigure(1, weight=1)
            mid = max(1, (len(slide.bullets) + 1) // 2)
            cols = [
                ("Core Strengths & Drivers", slide.bullets[:mid], theme.accent_soft, "A"),
                ("Trade-offs & Implications", slide.bullets[mid:] or ["Grounded technical context"], "#F1F5F9", "B"),
            ]
            for ci, (col_title, items, col_bg, tag) in enumerate(cols):
                col_card = tk.Frame(content_grid, bg=col_bg, padx=16, pady=14)
                col_card.grid(row=0, column=ci, padx=(0 if ci == 0 else 8, 8 if ci == 0 else 0), sticky="nsew")
                hdr_f = tk.Frame(col_card, bg=col_bg)
                hdr_f.pack(fill="x", pady=(0, 10))
                tk.Label(hdr_f, text=f" {tag} ", bg=theme.accent, fg="#FFFFFF", font=(theme.body_font, 9, "bold"), padx=4, pady=2).pack(side="left", padx=(0, 8))
                tk.Label(hdr_f, text=col_title, bg=col_bg, fg=theme.text_primary, font=(theme.body_font, 11, "bold"), anchor="w").pack(side="left")
                for item in items[:4]:
                    tk.Label(
                        col_card,
                        text=f"•  {item}",
                        bg=col_bg,
                        fg=theme.text_primary,
                        font=(theme.body_font, 10),
                        wraplength=320,
                        justify="left",
                        anchor="w",
                    ).pack(fill="x", pady=4)
        elif has_diagram and slide.diagram is not None:
            bullets_frame = tk.Frame(content_grid, bg=stage_bg)
            bullets_frame.pack(side="left", fill="both", expand=True, padx=(0, 14))
            for bi, bullet in enumerate(slide.bullets[:4]):
                card = tk.Frame(bullets_frame, bg=theme.accent_soft, padx=10, pady=8)
                card.pack(fill="x", pady=4)
                tk.Label(card, text=f" {bi + 1} ", bg=theme.accent, fg="#FFFFFF", font=(theme.body_font, 8, "bold"), padx=3, pady=1).pack(side="left", padx=(0, 8))
                tk.Label(
                    card,
                    text=bullet,
                    bg=theme.accent_soft,
                    fg=theme.text_primary,
                    font=(theme.body_font, 11, "bold" if len(bullet.split()) <= 6 else "normal"),
                    wraplength=310,
                    justify="left",
                    anchor="w",
                ).pack(side="left", fill="x", expand=True)

            diag_wrap = tk.Frame(
                content_grid,
                bg="#FFFFFF",
                highlightbackground=theme.border,
                highlightthickness=1,
                padx=10,
                pady=8,
            )
            diag_wrap.pack(side="right", fill="both", expand=True)
            tk.Label(
                diag_wrap,
                text=f"⬡  {slide.diagram.title or slide.diagram.kind.upper()}",
                bg="#FFFFFF",
                fg=theme.badge_fg,
                font=(theme.body_font, 8, "bold"),
                anchor="w",
            ).pack(fill="x", pady=(0, 4))
            diag_canvas = tk.Canvas(
                diag_wrap,
                bg="#FFFFFF",
                highlightthickness=0,
                bd=0,
                width=420,
                height=240,
            )
            diag_canvas.pack(fill="both", expand=True)
            diag_ref = slide.diagram
            diag_canvas.bind(
                "<Configure>",
                lambda _e, c=diag_canvas, d=diag_ref, t=theme: _draw_flowchart_canvas(c, d, t),
            )
            _draw_flowchart_canvas(diag_canvas, diag_ref, theme)
        elif slide.layout in ("agenda", "takeaways"):
            card_bg = theme.dark_card_bg if is_dark else theme.accent_soft
            num_bg = theme.secondary if is_dark else theme.accent
            num_fg = theme.title_bg if is_dark else "#FFFFFF"
            for bi, bullet in enumerate(slide.bullets[:5]):
                card = tk.Frame(content_grid, bg=card_bg, padx=14, pady=9)
                card.pack(fill="x", pady=4)
                tk.Label(
                    card,
                    text=f" {bi + 1:02d} ",
                    bg=num_bg,
                    fg=num_fg,
                    font=(theme.body_font, 9, "bold"),
                    padx=5,
                    pady=2,
                ).pack(side="left", padx=(0, 12))
                tk.Label(
                    card,
                    text=bullet,
                    bg=card_bg,
                    fg=fg_main,
                    font=(theme.body_font, 11, "bold"),
                    wraplength=680,
                    justify="left",
                    anchor="w",
                ).pack(side="left", fill="x", expand=True)
        else:
            # 2x2 Soft Tinted Card Grid
            content_grid.columnconfigure(0, weight=1)
            content_grid.columnconfigure(1, weight=1)
            for bi, bullet in enumerate(slide.bullets[:4]):
                r, c_col = divmod(bi, 2)
                card = tk.Frame(content_grid, bg=theme.accent_soft, padx=14, pady=12)
                card.grid(row=r, column=c_col, padx=6, pady=6, sticky="nsew")
                tk.Label(
                    card,
                    text=f" {bi + 1} ",
                    bg=theme.accent,
                    fg="#FFFFFF",
                    font=(theme.body_font, 9, "bold"),
                    padx=4,
                    pady=2,
                ).pack(side="left", anchor="n", padx=(0, 10))
                tk.Label(
                    card,
                    text=bullet,
                    bg=theme.accent_soft,
                    fg=theme.text_primary,
                    font=(theme.body_font, 11, "bold" if len(bullet.split()) <= 6 else "normal"),
                    wraplength=300,
                    justify="left",
                    anchor="w",
                ).pack(side="left", fill="x", expand=True)

        if slide.citations:
            cites_row = tk.Frame(self.slide_inner, bg=stage_bg)
            cites_row.pack(fill="x", pady=(10, 0))
            for cite in slide.citations:
                tk.Label(
                    cites_row,
                    text=f"📄 {cite}",
                    bg=theme.dark_card_bg if is_dark else theme.accent_soft,
                    fg=theme.secondary if is_dark else theme.badge_fg,
                    font=(theme.body_font, 8, "bold"),
                    padx=8,
                    pady=3,
                ).pack(side="left", padx=(0, 6))

        self.notes_label.configure(text=slide.speaker_notes or "No speaker notes for this slide.")
        self.prev_btn.state(["disabled"] if self.current_index == 0 else ["!disabled"])
        self.next_btn.state(["disabled"] if self.current_index >= len(slides) - 1 else ["!disabled"])

    def _handle_theme_selected(self, _event: object = None) -> None:
        chosen_name = self.theme_var.get()
        theme_obj = next((t for t in self._themes if t.name == chosen_name), self._themes[0])
        if self.on_theme_change is not None:
            self.deck = self.on_theme_change(self.deck, theme_obj.id)
        else:
            self.deck = self.deck.model_copy(update={"theme_id": theme_obj.id})
        self._render_current_slide()

    def _apply_condense(self, slide_index: Optional[int]) -> None:
        before_words = deck_word_stats(self.deck)["words"]
        if self.on_condense_deck is not None:
            self.deck = self.on_condense_deck(self.deck, slide_index)
        else:
            self.deck = SlideDeckGenerator().condense_deck_bullets(
                self.deck,
                slide_index=slide_index,
                max_words=6,
                use_llm=False,
            )
        after_words = deck_word_stats(self.deck)["words"]
        self._render_current_slide()
        if after_words < before_words:
            self.counter_label.configure(
                text=self.counter_label.cget("text") + f"  •  Condensed {before_words} → {after_words} words"
            )

    def _handle_condense_slide(self) -> None:
        if not self.deck.slides:
            return
        slide = self.deck.slides[self.current_index]
        self._apply_condense(slide.index)

    def _handle_condense_all(self) -> None:
        if not self.deck.slides:
            return
        self._apply_condense(None)

    def _handle_export_html(self) -> None:
        if not self.on_export_html:
            return
        path = self.on_export_html(self.deck)
        if path and messagebox.askyesno(
            "HTML Presentation Exported",
            f"Saved standalone HTML slide deck:\n{path}\n\nOpen it in your browser now?",
            parent=self,
        ):
            webbrowser.open(Path(path).resolve().as_uri())

    def _handle_export_md(self) -> None:
        if not self.on_export_md:
            return
        path = self.on_export_md(self.deck)
        if path:
            messagebox.showinfo("Markdown Exported", f"Saved Markdown slide deck:\n{path}", parent=self)

    def _open_exported_file(self, path: Path) -> None:
        resolved = Path(path).resolve()
        if hasattr(os, "startfile"):
            os.startfile(str(resolved))  # type: ignore[attr-defined]
        else:
            webbrowser.open(resolved.as_uri())

    def _handle_export_pptx(self, save_path: Optional[str] = None) -> Optional[Path]:
        chosen = save_path or filedialog.asksaveasfilename(
            parent=self,
            title="Download PowerPoint Slide Deck (.pptx)",
            initialfile=f"{self.deck.title[:40].strip() or 'slide_deck'}.pptx",
            defaultextension=".pptx",
            filetypes=[("PowerPoint Presentation", "*.pptx"), ("All files", "*.*")],
        )
        if not chosen:
            return None
        target = Path(chosen)
        try:
            saved = (
                self.on_export_pptx(self.deck, target)
                if self.on_export_pptx is not None
                else SlideDeckGenerator().export_pptx(self.deck, output_path=target)
            )
            if not save_path and messagebox.askyesno(
                "PowerPoint Exported",
                f"Saved .pptx presentation:\n{saved}\n\nOpen it now?",
                parent=self,
            ):
                self._open_exported_file(saved)
            return Path(saved)
        except Exception as exc:
            messagebox.showerror("PPTX Export Failed", str(exc), parent=self)
            return None

    def _handle_export_pdf(self, save_path: Optional[str] = None) -> Optional[Path]:
        chosen = save_path or filedialog.asksaveasfilename(
            parent=self,
            title="Download Slide Deck as PDF (.pdf)",
            initialfile=f"{self.deck.title[:40].strip() or 'slide_deck'}.pdf",
            defaultextension=".pdf",
            filetypes=[("PDF Document", "*.pdf"), ("All files", "*.*")],
        )
        if not chosen:
            return None
        target = Path(chosen)
        try:
            saved = (
                self.on_export_pdf(self.deck, target)
                if self.on_export_pdf is not None
                else SlideDeckGenerator().export_pdf(self.deck, output_path=target)
            )
            if not save_path and messagebox.askyesno(
                "PDF Exported",
                f"Saved PDF slide deck:\n{saved}\n\nOpen it now?",
                parent=self,
            ):
                self._open_exported_file(saved)
            return Path(saved)
        except Exception as exc:
            messagebox.showerror("PDF Export Failed", str(exc), parent=self)
            return None


class _DeepResearchDialog(tk.Toplevel):
    """Configures topic, depth, and optional web discovery for AI Deep Research."""

    def __init__(self, parent: tk.Tk, colors: Dict[str, str], default_topic: str = "") -> None:
        super().__init__(parent)
        self.result: Optional[Dict[str, Any]] = None
        self.title("AI Deep Research Agent")
        self.geometry("500x360")
        self.resizable(False, False)
        self.configure(bg=colors["canvas"])
        self.transient(parent)
        self.grab_set()
        _apply_window_icon(self)

        card = tk.Frame(
            self,
            bg=colors["surface"],
            highlightbackground=colors["border"],
            highlightthickness=1,
            padx=20,
            pady=16,
        )
        card.pack(fill="both", expand=True, padx=16, pady=16)

        tk.Label(
            card,
            text="AI Deep Research Agent",
            bg=colors["surface"],
            fg=colors["text"],
            font=("Segoe UI", 13, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            card,
            text="Plans sub-questions, runs multi-hop hybrid search, reflects on gaps, and synthesizes a cited dossier.",
            bg=colors["surface"],
            fg=colors["muted"],
            font=("Segoe UI", 9),
            wraplength=430,
            justify="left",
            anchor="w",
        ).pack(fill="x", pady=(3, 12))

        tk.Label(card, text="Research Topic / Objective", bg=colors["surface"], fg=colors["text"], font=("Segoe UI", 9, "bold"), anchor="w").pack(fill="x")
        self.topic_var = tk.StringVar(value=default_topic)
        self.topic_entry = ttk.Entry(card, textvariable=self.topic_var)
        self.topic_entry.pack(fill="x", pady=(4, 10))
        self.topic_entry.focus_set()

        row = tk.Frame(card, bg=colors["surface"])
        row.pack(fill="x", pady=(0, 10))
        tk.Label(row, text="Research Depth", bg=colors["surface"], fg=colors["text"], font=("Segoe UI", 9, "bold")).pack(side="left")
        self.depth_var = tk.StringVar(value="standard")
        ttk.Combobox(row, textvariable=self.depth_var, values=("quick", "standard", "deep"), state="readonly", width=12).pack(side="right")

        self.web_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            card,
            text="Include optional Web Discovery (auto-ingest top external URLs)",
            variable=self.web_var,
        ).pack(anchor="w", pady=(0, 8))

        tk.Label(card, text="Optional Seed URLs (comma-separated)", bg=colors["surface"], fg=colors["muted"], font=("Segoe UI", 8), anchor="w").pack(fill="x")
        self.urls_var = tk.StringVar(value="")
        ttk.Entry(card, textvariable=self.urls_var).pack(fill="x", pady=(3, 14))

        btns = tk.Frame(card, bg=colors["surface"])
        btns.pack(fill="x")
        ttk.Button(btns, text="Cancel", style="Secondary.TButton", command=self.destroy).pack(side="left")
        ttk.Button(btns, text="Start Deep Research", style="App.TButton", command=self._submit).pack(side="right")

    def _submit(self) -> None:
        topic = self.topic_var.get().strip()
        if not topic:
            messagebox.showinfo("Topic required", "Enter a research question or objective.", parent=self)
            return
        seed_urls = [u.strip() for u in self.urls_var.get().split(",") if u.strip()]
        self.result = {
            "topic": topic,
            "depth": self.depth_var.get(),
            "allow_web": bool(self.web_var.get()),
            "seed_urls": seed_urls,
        }
        self.destroy()


class _StudioNoteDialog(tk.Toplevel):
    """Renders a generated Study Guide / Executive Briefing / FAQ in Markdown with PDF download."""

    def __init__(
        self,
        parent: tk.Tk,
        colors: Dict[str, str],
        note: StudioNote,
        on_export_pdf: Optional[Callable[[StudioNote, Optional[Path]], Any]] = None,
    ) -> None:
        super().__init__(parent)
        self.note = note
        self.on_export_pdf = on_export_pdf
        self.title(note.title)
        self.geometry("780x620")
        self.configure(bg=colors["canvas"])
        self.transient(parent)
        _apply_window_icon(self)

        card = tk.Frame(
            self,
            bg=colors["surface"],
            highlightbackground=colors["border"],
            highlightthickness=1,
            padx=18,
            pady=14,
        )
        card.pack(fill="both", expand=True, padx=16, pady=16)

        hdr = tk.Frame(card, bg=colors["surface"])
        hdr.pack(fill="x", pady=(0, 8))
        tk.Label(
            hdr,
            text=note.title,
            bg=colors["surface"],
            fg=colors["text"],
            font=("Segoe UI", 13, "bold"),
            anchor="w",
        ).pack(side="left", fill="x", expand=True)
        self.download_pdf_btn = ttk.Button(
            hdr,
            text="📄 Download PDF",
            style="App.TButton",
            command=self._save_pdf,
        )
        self.download_pdf_btn.pack(side="right", padx=(6, 0))
        ttk.Button(hdr, text="Save .md", style="Secondary.TButton", command=self._save_markdown).pack(
            side="right"
        )

        body = tk.Frame(card, bg=colors["surface"])
        body.pack(fill="both", expand=True)
        scroll = ttk.Scrollbar(body, orient="vertical")
        scroll.pack(side="right", fill="y")
        text = tk.Text(
            body,
            bg=colors["surface"],
            fg=colors["text"],
            relief="flat",
            wrap="word",
            padx=10,
            pady=8,
            yscrollcommand=scroll.set,
        )
        text.pack(side="left", fill="both", expand=True)
        scroll.configure(command=text.yview)
        configure_markdown_tags(text, colors)
        insert_markdown(text, note.content_markdown)
        text.configure(state="disabled")

        ttk.Button(card, text="Close", style="Secondary.TButton", command=self.destroy).pack(
            anchor="e", pady=(10, 0)
        )

    def _save_markdown(self) -> None:
        path = filedialog.asksaveasfilename(
            parent=self,
            title="Save Markdown Note",
            defaultextension=".md",
            filetypes=[("Markdown", "*.md"), ("All files", "*.*")],
        )
        if path:
            Path(path).write_text(self.note.content_markdown, encoding="utf-8")
            messagebox.showinfo("Saved", f"Saved to {path}", parent=self)

    def _save_pdf(self, save_path: Optional[str] = None) -> Optional[Path]:
        chosen = save_path or filedialog.asksaveasfilename(
            parent=self,
            title="Download Studio Note as PDF (.pdf)",
            initialfile=f"{self.note.title[:40].strip() or 'study_guide'}.pdf",
            defaultextension=".pdf",
            filetypes=[("PDF Document", "*.pdf"), ("All files", "*.*")],
        )
        if not chosen:
            return None
        target = Path(chosen)
        try:
            saved = (
                self.on_export_pdf(self.note, target)
                if self.on_export_pdf is not None
                else StudioNoteGenerator().export_pdf(self.note, output_path=target)
            )
            if not save_path and messagebox.askyesno(
                "PDF Downloaded",
                f"Saved PDF:\n{saved}\n\nOpen it now?",
                parent=self,
            ):
                resolved = Path(saved).resolve()
                if hasattr(os, "startfile"):
                    os.startfile(str(resolved))  # type: ignore[attr-defined]
                else:
                    webbrowser.open(resolved.as_uri())
            return Path(saved)
        except Exception as exc:
            messagebox.showerror("PDF Export Failed", str(exc), parent=self)
            return None


class _AudioOverviewDialog(tk.Toplevel):
    """Displays a generated two-host Audio Overview script and lets the user play the MP3."""

    def __init__(self, parent: tk.Tk, colors: Dict[str, str], podcast: Podcast) -> None:
        super().__init__(parent)
        self.podcast = podcast
        self.title(podcast.title)
        self.geometry("700x560")
        self.configure(bg=colors["canvas"])
        self.transient(parent)
        _apply_window_icon(self)

        card = tk.Frame(
            self,
            bg=colors["surface"],
            highlightbackground=colors["border"],
            highlightthickness=1,
            padx=18,
            pady=14,
        )
        card.pack(fill="both", expand=True, padx=16, pady=16)

        hdr = tk.Frame(card, bg=colors["surface"])
        hdr.pack(fill="x", pady=(0, 8))
        tk.Label(
            hdr,
            text=f"🎙  {podcast.title}",
            bg=colors["surface"],
            fg=colors["text"],
            font=("Segoe UI", 13, "bold"),
            anchor="w",
        ).pack(side="left")

        if podcast.audio_path and Path(podcast.audio_path).exists():
            ttk.Button(
                hdr,
                text="▶ Play MP3",
                style="App.TButton",
                command=lambda: os.startfile(podcast.audio_path) if hasattr(os, "startfile") else webbrowser.open(Path(podcast.audio_path).resolve().as_uri()),
            ).pack(side="right")

        body = tk.Frame(card, bg=colors["surface"])
        body.pack(fill="both", expand=True)
        scroll = ttk.Scrollbar(body, orient="vertical")
        scroll.pack(side="right", fill="y")
        text = tk.Text(
            body,
            bg="#FAF8FF",
            fg=colors["text"],
            font=("Segoe UI", 10),
            relief="flat",
            wrap="word",
            padx=12,
            pady=10,
            yscrollcommand=scroll.set,
        )
        text.pack(side="left", fill="both", expand=True)
        scroll.configure(command=text.yview)
        text.tag_configure("speaker", font=("Segoe UI", 10, "bold"), foreground=colors["primary_dark"])
        for turn in podcast.transcript:
            text.insert(tk.END, f"{turn.speaker}: ", ("speaker",))
            text.insert(tk.END, f"{turn.text}\n\n")
        text.configure(state="disabled")

        if podcast.audio_path:
            tk.Label(
                card,
                text=f"Audio file: {podcast.audio_path}",
                bg=colors["surface"],
                fg=colors["muted"],
                font=("Segoe UI", 8),
                anchor="w",
            ).pack(fill="x", pady=(8, 0))

        ttk.Button(card, text="Close", style="Secondary.TButton", command=self.destroy).pack(
            anchor="e", pady=(8, 0)
        )


class LocalNotebookDesktop(tk.Tk):
    """A modern, keyboard-friendly desktop workspace around HybridClient."""

    COLORS = {
        "canvas": "#F1F5FA",
        "surface": "#FFFFFF",
        "sidebar": "#FFFFFF",
        "sidebar_hover": "#F1F5FA",
        "sidebar_active": "#DEEAFF",
        "sidebar_muted": "#52647F",
        "text": "#18243A",
        "muted": "#52647F",
        "border": "#D9E2EF",
        "primary": "#2859CA",
        "primary_dark": "#1B419E",
        "accent": "#C05621",
        "success": "#15803D",
        "warning": "#B45309",
        "danger": "#DC2626",
    }

    def __init__(self, client: Optional[HybridClient] = None) -> None:
        super().__init__()
        self.client = client or HybridClient()
        self.notebooks: list[Notebook] = []
        self.selected_notebook: Optional[Notebook] = None
        self.chat_history: list[ChatTurn] = []

        self._busy_query = False
        self._busy_index = False
        self._busy_studio = False
        self._studio_status_text = ""
        self._studio_visible = True
        self.runtime_mode = RUNTIME_MODE
        self._anim_running = False
        self._anim_frame = 0
        self._active_research_card: Optional[_ResearchCard] = None
        self._research_cards: List[_ResearchCard] = []
        self._active_stream_active = False
        self._stream_raw_buffer: list[str] = []
        self._indexing_active = False
        self._indexing_text = ""
        self._has_placeholder = False
        self._placeholder_text = "Ask about your sources…"
        self._active_source_count = 0

        self.title("Local Notebook")
        self.geometry(f"{min(1440, self.winfo_screenwidth()-48)}x{min(880, self.winfo_screenheight()-100)}")
        self.minsize(900, 600)
        self.configure(bg=self.COLORS["canvas"])
        _apply_window_icon(self)
        self._configure_theme()
        self._build_layout()
        self.bind("<Control-n>", lambda _e: self._create_notebook())
        self.bind("<Control-k>", lambda _e: self.question_entry.focus_set())
        self.question_entry.bind("<FocusIn>", lambda _e: self._hide_notebooks(), add="+")
        self.bind("<Control-f>", lambda _e: self._show_notebooks())
        self.bind("<Escape>", lambda _e: self._hide_notebooks())
        self.bind("<Button-1>", self._dismiss_notebooks)
        self.bind("<MouseWheel>", self._scroll_panel)
        self._refresh_notebooks()
        self._startup_timer = self.after(200, self._run_startup_check_async)

    def destroy(self) -> None:
        self.after_cancel(self._startup_timer)
        super().destroy()

    def _configure_theme(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(
            "App.TButton",
            background=self.COLORS["primary"],
            foreground="#FFFFFF",
            borderwidth=0,
            width=0, padding=(14, 8),
            font=("Segoe UI", 10, "bold"),
        )
        style.map("App.TButton", background=[("active", self.COLORS["primary_dark"])])
        style.configure(
            "Secondary.TButton",
            background=self.COLORS["surface"],
            foreground=self.COLORS["text"],
            bordercolor=self.COLORS["border"],
            width=0, padding=(11, 6),
            font=("Segoe UI", 9),
        )
        style.map("Secondary.TButton", background=[("active", "#EBF1FF")])
        style.configure("Rated.TButton", background=self.COLORS["primary"], foreground="white",
                        borderwidth=0, width=0, padding=(11, 6), font=("Segoe UI", 9))
        style.map("Rated.TButton", foreground=[("disabled", "white")],
                  background=[("disabled", self.COLORS["primary"])])
        style.configure("Menu.TButton", background=self.COLORS["canvas"], foreground=self.COLORS["text"],
                        width=0, borderwidth=0, padding=(6, 4), font=("Segoe UI", 11, "bold"))
        style.map("Menu.TButton", background=[("active", "#DFE9F9")])
        style.configure(
            "Index.Horizontal.TProgressbar",
            troughcolor="#ECEBFF",
            background=self.COLORS["primary"],
            bordercolor="#ECEBFF",
            lightcolor=self.COLORS["primary"],
            darkcolor=self.COLORS["primary"],
        )

    @staticmethod
    def _panel_scrollbar(canvas: tk.Canvas) -> None:
        bar = ttk.Scrollbar(canvas.master, orient="vertical", command=canvas.yview)

        def update(first: str, last: str) -> None:
            if float(first) <= 0 and float(last) >= 1:
                bar.pack_forget()
            elif not bar.winfo_manager():
                bar.pack(side="right", fill="y", before=canvas)
            bar.set(first, last)

        canvas.configure(yscrollcommand=update)

    def _scroll_panel(self, event: Any) -> None:
        widget = self.winfo_containing(event.x_root, event.y_root)
        while widget and widget is not self:
            if widget in (self.notebook_canvas, self.source_canvas, self.studio_canvas):
                if widget.yview() != (0.0, 1.0):
                    widget.yview_scroll(-1 if event.delta > 0 else 1, "units")
                return
            widget = widget.master

    def _show_notebooks(self) -> None:
        top = self.content.winfo_rooty() - self.winfo_rooty()
        self.sidebar.place(x=14, y=top, width=276, relheight=1, height=-top-12)
        self.sidebar.lift()
        self.search_entry.focus_set()

    def _hide_notebooks(self) -> None:
        if self.sidebar.winfo_manager():
            self.sidebar.place_forget()
            if self.focus_get() is not self.question_entry:
                self.library_button.focus_set()

    def _toggle_notebooks(self) -> None:
        if self.sidebar.winfo_manager():
            self._hide_notebooks()
        else:
            self._show_notebooks()

    def _dismiss_notebooks(self, event: Any) -> None:
        if event.widget is self.library_button:
            return
        widget = event.widget
        while widget is not None:
            if widget is self.sidebar:
                return
            widget = getattr(widget, "master", None)
        self._hide_notebooks()

    def _build_layout(self) -> None:
        c = self.COLORS
        self.sidebar = tk.Frame(self, bg=c["sidebar"], highlightthickness=1,
                                highlightbackground=c["border"], pady=14)
        ttk.Button(self.sidebar, text="+   New notebook", style="App.TButton",
                   command=self._create_notebook).pack(fill="x", padx=14)
        tk.Label(self.sidebar, text="NOTEBOOKS", bg=c["sidebar"], fg=c["sidebar_muted"],
                 font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=16, pady=(24, 8))
        search = tk.Frame(self.sidebar, bg=c["sidebar_hover"], padx=8, pady=6,
                          highlightthickness=1, highlightbackground=c["sidebar_active"])
        search.pack(fill="x", padx=14, pady=(0, 8))
        tk.Label(search, text="Find", bg=c["sidebar_hover"], fg=c["sidebar_muted"],
                 font=("Segoe UI", 9)).pack(side="left")
        self.search = tk.StringVar()
        self.search_entry = tk.Entry(search, textvariable=self.search, width=1, relief="flat",
                                     bg=c["sidebar_hover"], fg=c["text"], insertbackground=c["text"],
                                     font=("Segoe UI", 10))
        self.search_entry.pack(side="left", fill="x", expand=True, padx=4)
        tk.Button(search, text="×", command=lambda: self.search.set(""), bg=c["sidebar_hover"],
                  fg=c["sidebar_muted"], bd=0, font=("Segoe UI", 10), cursor="hand2",
                  activebackground=c["sidebar_active"], activeforeground=c["text"]).pack(side="right")
        self.search_entry.bind("<Escape>", lambda _e: self.search.set(""))
        self.search.trace_add("write", self._filter_notebooks)
        nb_scroll_wrap = tk.Frame(self.sidebar, bg=self.COLORS["sidebar"])
        nb_scroll_wrap.pack(fill="both", expand=True, padx=10)
        self.notebook_canvas = tk.Canvas(
            nb_scroll_wrap,
            bg=self.COLORS["sidebar"],
            highlightthickness=0,
            bd=0,
        )
        self.notebook_canvas.pack(side="left", fill="both", expand=True)
        self._panel_scrollbar(self.notebook_canvas)
        self.notebook_rows_frame = tk.Frame(self.notebook_canvas, bg=self.COLORS["sidebar"])
        self._nb_canvas_window = self.notebook_canvas.create_window(
            (0, 0), window=self.notebook_rows_frame, anchor="nw"
        )
        self.notebook_rows_frame.bind(
            "<Configure>",
            lambda _e: self.notebook_canvas.configure(scrollregion=self.notebook_canvas.bbox("all")),
        )
        self.notebook_canvas.bind(
            "<Configure>",
            lambda e: self.notebook_canvas.itemconfigure(self._nb_canvas_window, width=e.width),
        )

        self.main = tk.Frame(self, bg=self.COLORS["canvas"])
        self.main.pack(side="left", fill="both", expand=True)
        self._build_header()
        self._build_content()

    def _build_header(self) -> None:
        c = self.COLORS
        header = tk.Frame(self.main, bg=c["canvas"])
        header.pack(fill="x", padx=16, pady=16)
        self.library_button = ttk.Button(header, text="☰   Notebooks", style="Menu.TButton",
                                         command=self._toggle_notebooks)
        self.library_button.pack(side="left")
        tk.Label(header, text="/", font=("Segoe UI", 14), bg=c["canvas"],
                 fg="#8799B6").pack(side="left", padx=9)

        self.setup_button = ttk.Button(header, text="Settings", style="Secondary.TButton",
                                       width=9, command=self._open_settings)
        self.setup_button.pack(side="right")
        self.studio_toggle_btn = ttk.Button(header, text="Hide Studio", style="Secondary.TButton",
                                             command=self._toggle_studio_panel)
        self.studio_toggle_btn.pack(side="right", padx=10)
        self.ollama_pill = tk.Label(header, text="Checking Ollama…", bg=c["canvas"],
                                    fg=c["muted"], font=("Segoe UI", 9), padx=10,
                                    pady=5, cursor="hand2")
        self.ollama_pill.pack(side="right", padx=4)
        self.ollama_pill.bind("<Button-1>", lambda _e: self._open_setup_dialog())
        self.active_model_var = tk.StringVar(master=self, value=app_config.get_local_model())
        self.active_model_combo = ttk.Combobox(
            header,
            textvariable=self.active_model_var,
            state="readonly",
            width=26,
        )
        self.active_model_combo.bind("<<ComboboxSelected>>", self._on_header_model_selected)
        self.backend_label = tk.Label(header, text="LOCAL", bg=c["canvas"], fg=c["muted"],
                                      font=("Segoe UI", 8, "bold"), padx=10)
        self.backend_label.pack(side="right")
        self.notebook_menu = ttk.Button(header, text="•••", style="Menu.TButton")
        menu = tk.Menu(self.notebook_menu, tearoff=False)
        menu.add_command(label="Rename notebook", command=self._rename_selected_notebook)
        menu.add_separator()
        menu.add_command(label="Delete notebook…", command=self._delete_selected_notebook,
                         foreground=c["danger"])
        self.notebook_menu.configure(command=lambda: menu.tk_popup(
            self.notebook_menu.winfo_rootx(),
            self.notebook_menu.winfo_rooty() + self.notebook_menu.winfo_height()))
        self.notebook_menu.pack(side="right")
        self.title_label = tk.Label(header, bg=c["canvas"], fg=c["text"], anchor="w",
                                    font=("Segoe UI", 14))
        self.title_label.pack(side="left", fill="x", expand=True)

    def _build_content(self) -> None:
        body = tk.Frame(self.main, bg=self.COLORS["canvas"])
        body.pack(fill="both", expand=True, padx=14, pady=(0, 12))

        # Live indexing banner (hidden when idle so workspace stays clean)
        self.index_banner = tk.Frame(
            body,
            bg="#F0F5FF",
            highlightbackground="#C6D8FF",
            highlightthickness=1,
            padx=14,
            pady=8,
        )
        self.index_stage_label = tk.Label(
            self.index_banner,
            text="Indexing...",
            bg="#F0F5FF",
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

        # Left Sources Card
        source_card = tk.Frame(
            self.content,
            bg=self.COLORS["surface"],
            highlightbackground=self.COLORS["border"],
            highlightthickness=1,
        )
        self.source_card = source_card
        source_card.configure(width=246)
        source_card.pack_propagate(False)

        src_hdr = tk.Frame(source_card, bg=self.COLORS["surface"])
        src_hdr.pack(fill="x", padx=14, pady=(14, 10))
        src_titles = tk.Frame(src_hdr, bg=self.COLORS["surface"])
        src_titles.pack(side="left")
        self.sources_card_title = tk.Label(
            src_titles,
            text="Sources (0)",
            bg=self.COLORS["surface"],
            fg=self.COLORS["text"],
            font=("Segoe UI", 11, "bold"),
            anchor="w",
        )
        self.sources_card_title.pack(anchor="w")
        self.source_count_label = tk.Label(
            src_titles,
            text="Documents & links",
            bg=self.COLORS["surface"],
            fg=self.COLORS["muted"],
            font=("Segoe UI", 8),
            anchor="w",
        )
        self.source_count_label.pack(anchor="w")

        src_btns = tk.Frame(source_card, bg=self.COLORS["surface"])
        src_btns.pack(fill="x", padx=14, pady=(0, 12))
        self.add_source_button = ttk.Button(
            src_btns,
            text="+ Add file",
            style="App.TButton",
            command=self._add_source,
        )
        src_btns.columnconfigure((0, 1), weight=1, uniform="source")
        self.add_source_button.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        self.add_url_button = ttk.Button(
            src_btns,
            text="+ Add URL",
            style="Secondary.TButton",
            command=self._add_url_source,
        )
        self.add_url_button.grid(row=0, column=1, sticky="nsew", padx=(4, 0))
        tk.Label(source_card, text="PDF, Markdown, TXT or web links", fg=self.COLORS["muted"],
                 bg="white", font=("Segoe UI", 9)).pack(side="bottom", pady=12)

        tk.Frame(source_card, bg=self.COLORS["border"], height=1).pack(fill="x")

        src_scroll_wrap = tk.Frame(source_card, bg=self.COLORS["surface"])
        src_scroll_wrap.pack(fill="both", expand=True, padx=10, pady=10)
        self.source_canvas = tk.Canvas(
            src_scroll_wrap,
            bg=self.COLORS["surface"],
            highlightthickness=0,
            bd=0,
        )
        self.source_canvas.pack(side="left", fill="both", expand=True)
        self._panel_scrollbar(self.source_canvas)

        self.source_cards_frame = tk.Frame(self.source_canvas, bg=self.COLORS["surface"])
        self._src_canvas_window = self.source_canvas.create_window(
            (0, 0), window=self.source_cards_frame, anchor="nw"
        )
        self.source_cards_frame.bind(
            "<Configure>",
            lambda _e: self.source_canvas.configure(scrollregion=self.source_canvas.bbox("all")),
        )
        self.source_canvas.bind(
            "<Configure>",
            lambda e: self.source_canvas.itemconfigure(self._src_canvas_window, width=e.width),
        )

        # Center Ask & Grounded Chat Card
        self.chat_card = tk.Frame(
            self.content,
            bg=self.COLORS["surface"],
            highlightbackground=self.COLORS["border"],
            highlightthickness=1,
        )
        chat_card = self.chat_card
        chat_card.pack(side="left", fill="both", expand=True)

        chat_header = tk.Frame(chat_card, bg=self.COLORS["surface"])
        chat_header.pack(fill="x", padx=20, pady=(14, 10))
        tk.Label(
            chat_header,
            text="Chat",
            bg=self.COLORS["surface"],
            fg=self.COLORS["text"],
            font=("Segoe UI", 12, "bold"),
        ).pack(side="left")
        self.chat_status_label = tk.Label(
            chat_header,
            text="",
            bg=self.COLORS["surface"],
            fg=self.COLORS["muted"],
            font=("Segoe UI", 9),
        )
        self.clear_chat_button = ttk.Button(chat_header, text="Clear chat", style="Secondary.TButton",
                                            command=self._clear_chat)
        self.clear_chat_button.pack(side="right")
        self.chat_status_label.pack(side="left", fill="x", expand=True, padx=8)

        tk.Frame(chat_card, bg=self.COLORS["border"], height=1).pack(fill="x")

        self.chat_stage = tk.Frame(chat_card, bg=self.COLORS["surface"])
        self.chat_stage.pack(fill="both", expand=True, padx=(12, 6), pady=(4, 4))

        # Welcome / Suggested Prompts state
        self.welcome_frame = tk.Frame(self.chat_stage, bg=self.COLORS["surface"])
        welcome_inner = tk.Frame(self.welcome_frame, bg=self.COLORS["surface"])
        welcome_inner.place(relx=.5, rely=.50, anchor="center", relwidth=.88)
        layers = tk.Canvas(welcome_inner, width=68, height=52, highlightthickness=0, bg="white")
        layers.pack(pady=(0, 24))
        for y, color in [(1, "#B9D5FF"), (11, "#719DF8"), (21, self.COLORS["primary"])]:
            layers.create_polygon(0, y+15, 34, y, 68, y+15, 34, y+30,
                                  fill=color, outline="white", width=2)
        self.welcome_title_lbl = tk.Label(welcome_inner, bg="white", fg=self.COLORS["text"],
                                          font=("Segoe UI", 18, "bold"))
        self.welcome_title_lbl.pack(fill="x")
        self.welcome_sub_lbl = tk.Label(welcome_inner, bg="white", fg=self.COLORS["muted"],
                                        font=("Segoe UI", 10), justify="center")
        self.welcome_sub_lbl.pack(pady=(9, 18))
        self.prompts_grid = tk.Frame(welcome_inner, bg="white")
        self.prompts_grid.pack()
        welcome_inner.bind("<Configure>", lambda e: self.welcome_sub_lbl.configure(
            wraplength=max(120, e.width - 10)))

        # Transcript frame (swapped in automatically once a turn starts)
        self.transcript_frame = tk.Frame(self.chat_stage, bg=self.COLORS["surface"])
        self.chat_scrollbar = ttk.Scrollbar(self.transcript_frame, orient="vertical")
        self.chat_scrollbar.pack(side="right", fill="y")

        self.answer_text = tk.Text(
            self.transcript_frame,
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

        # Modern bordered composer bar
        composer_outer = tk.Frame(
            chat_card,
            bg="#FFFFFF",
            highlightbackground=self.COLORS["border"],
            highlightthickness=1,
            padx=10,
            pady=8,
        )
        composer_outer.pack(fill="x", padx=18, pady=(4, 14))
        tk.Button(composer_outer, text="＋", bg="white", fg=self.COLORS["muted"],
                  activebackground="#EBF1FF", relief="flat", bd=0, cursor="hand2",
                  command=self._add_source).pack(side="left", anchor="s")
        self.question_entry = tk.Text(
            composer_outer,
            bg="#FFFFFF",
            fg=self.COLORS["text"],
            relief="flat",
            font=("Segoe UI", 10),
            height=2,
            wrap="word",
            padx=8,
            pady=4,
        )
        self.question_entry.configure(width=1, insertbackground=self.COLORS["primary"])
        self.question_entry.pack(side="left", fill="x", expand=True)
        for event, color in (("<FocusIn>", "primary"), ("<FocusOut>", "border")):
            self.question_entry.bind(event, lambda _e, key=color: composer_outer.configure(
                highlightbackground=self.COLORS[key]))
        self.question_entry.bind("<FocusIn>", self._clear_placeholder, add="+")
        self.question_entry.bind("<FocusOut>", self._restore_placeholder, add="+")
        self.question_entry.bind("<Return>", self._on_composer_enter)
        self.question_entry.bind("<Shift-Return>", lambda _e: None)

        self.deep_research_var = tk.BooleanVar(value=False)
        self.deep_research_toggle = tk.Checkbutton(
            composer_outer,
            text="Deep Research",
            variable=self.deep_research_var,
            indicatoron=False,
            bg="#F5F3FF",
            fg=self.COLORS["primary_dark"],
            selectcolor="#7C3AED",
            activebackground="#EDE9FE",
            relief="flat",
            bd=0,
            padx=10,
            pady=4,
            font=("Segoe UI", 8, "bold"),
            cursor="hand2",
            command=self._sync_deep_research_toggle_style,
        )
        self.ask_button = ttk.Button(
            composer_outer,
            text="Ask  ↑",
            style="App.TButton",
            command=self._ask_question,
        )
        self.ask_button.pack(side="right", anchor="s", padx=(6, 0))
        self.deep_research_toggle.pack(side="right", anchor="s", padx=(6, 0))
        self._set_placeholder()
        self._build_studio_panel()
        self._compact = False
        self._layout_panels()
        self.content.bind("<Configure>", self._resize_workspace)

    @staticmethod
    def _studio_tile(parent: tk.Frame, index: int, label: str, bg: str, fg: str,
                     command: Callable[[], None]) -> None:
        tile = tk.Canvas(parent, width=1, height=82, bg="white", highlightthickness=0,
                         cursor="hand2", takefocus=True)
        tile.grid(row=index // 2, column=index % 2, sticky="ew", padx=4, pady=4)

        def draw(_event: Any) -> None:
            w, h = tile.winfo_width(), tile.winfo_height()
            tile.delete("all")
            tile.create_polygon(2, 9, 2, 2, 9, 2, w-9, 2, w-2, 2, w-2, 9,
                                w-2, h-9, w-2, h-2, w-9, h-2, 9, h-2, 2, h-2, 2, h-9,
                                smooth=True, fill=bg, outline=bg, width=2, tags="box")
            if index == 0:
                tile.create_rectangle(13, 16, 31, 27, outline=fg, width=1.5)
                tile.create_line(22, 27, 22, 30, fill=fg)
                tile.create_line(18, 30, 26, 30, fill=fg)
            elif index == 1:
                tile.create_arc(13, 14, 29, 31, start=0, extent=180, style="arc", outline=fg, width=1.5)
                for x in (13, 26):
                    tile.create_rectangle(x, 22, x+3, 29, outline=fg)
            elif index == 3:
                tile.create_rectangle(17, 13, 32, 27, outline=fg, width=1.5)
                tile.create_rectangle(13, 17, 28, 31, fill=bg, outline=fg, width=1.5)
            elif index == 4:
                tile.create_oval(12, 12, 32, 32, outline=fg, width=1.5)
                tile.create_text(22, 22, text="?", fill=fg, font=("Segoe UI", 10, "bold"))
            elif index == 2:
                tile.create_rectangle(14, 14, 29, 33, outline=fg, width=1.5)
                tile.create_rectangle(17, 18, 26, 21, outline=fg)
                tile.create_line(14, 29, 29, 29, fill=fg)
            else:
                tile.create_polygon(14, 17, 17, 14, 28, 14, 28, 30, 25, 33, 14, 33,
                                    fill="", outline=fg, width=1.5)
            tile.create_text(w-18, 23, text="↗", fill=fg, font=("Segoe UI", 10))
            tile.create_text(12, h-24, text=label, anchor="w", fill=fg,
                             font=("Segoe UI", 10 if w >= 132 else 9, "bold"))

        def highlight(event: Any) -> None:
            active = tile.focus_get() is tile or event.type == tk.EventType.Enter
            tile.itemconfigure("box", outline=fg if active else bg)

        tile.bind("<Configure>", draw)
        for event in ("<Enter>", "<Leave>", "<FocusIn>", "<FocusOut>"):
            tile.bind(event, highlight)
        for event in ("<Button-1>", "<Return>", "<space>"):
            tile.bind(event, lambda _e: command())

    def _build_studio_panel(self) -> None:
        self.studio_card = tk.Frame(
            self.content,
            bg=self.COLORS["surface"],
            highlightbackground=self.COLORS["border"],
            highlightthickness=1,
            width=260,
        )
        self.studio_card.pack_propagate(False)

        studio_hdr = tk.Frame(self.studio_card, bg=self.COLORS["surface"])
        studio_hdr.pack(fill="x", padx=14, pady=(14, 10))
        title_col = tk.Frame(studio_hdr, bg=self.COLORS["surface"])
        title_col.pack(side="left")
        tk.Label(
            title_col,
            text="Studio",
            bg=self.COLORS["surface"],
            fg=self.COLORS["text"],
            font=("Segoe UI", 11, "bold"),
            anchor="w",
        ).pack(anchor="w")
        actions = tk.Frame(self.studio_card, bg="white")
        actions.pack(fill="x", padx=10, pady=(0, 14))
        actions.columnconfigure((0, 1), weight=1, uniform="tile")
        tiles = [
            ("Slide deck", "#E7E4FF", "#40358A", self._start_slide_deck_flow),
            ("Audio overview", "#DEEBFF", "#204F94", self._start_audio_overview_flow),
            ("Study guide", "#D8F4EA", "#0C6256", lambda: self._start_studio_note_flow("study_guide")),
            ("Flashcards", "#E0F3FA", "#135776", lambda: self._study(True)),
            ("Quiz", "#FCE3EF", "#883859", lambda: self._study(False)),
            ("Briefing", "#FFEBCF", "#90430F", lambda: self._start_studio_note_flow("briefing")),
            ("Deep Research", "#EDE9FE", "#4C1D95", self._start_deep_research_flow),
        ]
        for index, (label, bg, fg, command) in enumerate(tiles):
            self._studio_tile(actions, index, label, bg, fg, command)

        # Live Studio generation banner (packed dynamically during generation)
        self.studio_progress_banner = tk.Frame(
            self.studio_card,
            bg="#F0F5FF",
            highlightbackground="#C6D8FF",
            highlightthickness=1,
            padx=10,
            pady=7,
        )
        self.studio_progress_label = tk.Label(
            self.studio_progress_banner,
            text="Generating...",
            bg="#F0F5FF",
            fg=self.COLORS["primary_dark"],
            font=("Segoe UI", 8, "bold"),
            anchor="w",
            wraplength=255,
            justify="left",
        )
        self.studio_progress_label.pack(fill="x")

        tk.Frame(self.studio_card, bg=self.COLORS["border"], height=1).pack(fill="x")

        saved_hdr = tk.Frame(self.studio_card, bg=self.COLORS["surface"], padx=14, pady=8)
        saved_hdr.pack(fill="x")
        self.studio_outputs_title = tk.Label(
            saved_hdr,
            text="SAVED OUTPUTS (0)",
            bg=self.COLORS["surface"],
            fg=self.COLORS["muted"],
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        )
        self.studio_outputs_title.pack(side="left")

        out_wrap = tk.Frame(self.studio_card, bg=self.COLORS["surface"])
        out_wrap.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.studio_canvas = tk.Canvas(
            out_wrap,
            bg=self.COLORS["surface"],
            highlightthickness=0,
            bd=0,
        )
        self.studio_canvas.pack(side="left", fill="both", expand=True)
        self._panel_scrollbar(self.studio_canvas)

        self.studio_outputs_frame = tk.Frame(self.studio_canvas, bg=self.COLORS["surface"])
        self._studio_canvas_window = self.studio_canvas.create_window(
            (0, 0), window=self.studio_outputs_frame, anchor="nw"
        )
        self.studio_outputs_frame.bind(
            "<Configure>",
            lambda _e: self.studio_canvas.configure(scrollregion=self.studio_canvas.bbox("all")),
        )
        self.studio_canvas.bind(
            "<Configure>",
            lambda e: self.studio_canvas.itemconfigure(self._studio_canvas_window, width=e.width),
        )

    def _toggle_studio_panel(self) -> None:
        self._studio_visible = not self._studio_visible
        self._layout_panels()

    def _layout_panels(self) -> None:
        self.source_card.pack_forget()
        self.studio_card.pack_forget()
        if not self._compact or not self._studio_visible:
            self.source_card.pack(side="left", fill="y", before=self.chat_card)
        if self._studio_visible:
            self.studio_card.pack(side="right", fill="y", padx=(12, 0), before=self.chat_card)
        self.chat_card.pack_configure(padx=(0 if self._compact and self._studio_visible else 12, 0))
        self.studio_toggle_btn.configure(text=(
            "Show sources" if self._compact and self._studio_visible else
            "Hide Studio" if self._studio_visible else "Show Studio"))

    def _resize_workspace(self, event: Any) -> None:
        self.source_card.configure(width=max(254, round(event.width * .235)))
        self.studio_card.configure(width=max(286, round(event.width * .25)))
        compact = event.width < 940
        if compact != self._compact:
            self._compact = compact
            self._studio_visible = not compact
            self._layout_panels()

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
            background="#ECEBFF",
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
            report = inspect_environment(
                db_path=self.client.local.storage.db_path,
                runtime_mode=self.runtime_mode,
                adopt_existing_models=True,
            )
            seeded = False
            if report.db_ready and report.notebook_count == 0:
                if self.client.local.seed_sample_notebook() is not None:
                    seeded = True

            if report.runtime_mode == "docker":
                if report.docker_installed and not report.docker_running:
                    start_docker_desktop_windows(report.docker_path)
                    report = inspect_environment(
                        db_path=self.client.local.storage.db_path,
                        runtime_mode="docker",
                        adopt_existing_models=True,
                    )
                if report.docker_running and report.container_exists and not report.container_running:
                    ensure_docker_ollama_container(report.docker_path)
                    report = inspect_environment(
                        db_path=self.client.local.storage.db_path,
                        runtime_mode="docker",
                        adopt_existing_models=True,
                    )
            elif report.ollama_installed and not report.ollama_running:
                start_ollama_server(ollama_path=report.ollama_path)
                report = inspect_environment(
                    db_path=self.client.local.storage.db_path,
                    runtime_mode="native",
                    adopt_existing_models=True,
                )

            if report.all_ready and (report.reused_existing_llm or report.reused_existing_embed):
                save_user_settings({
                    "llm_model": report.llm_model,
                    "embed_model": report.embed_model,
                    "runtime_mode": report.runtime_mode,
                    "offline_lite": False,
                    "setup_completed": True,
                })

            status = self.client.local.get_local_status(notebook_id, runtime_mode=self.runtime_mode)
            _safe_after(self, lambda s=status, r=report, sd=seeded: self._on_startup_checked(s, r, sd))

        threading.Thread(target=worker, daemon=True).start()

    def _on_startup_checked(
        self,
        status: Dict[str, Any],
        report: SetupReport,
        seeded: bool = False,
    ) -> None:
        if seeded:
            self._refresh_notebooks()
        self._apply_status(status)
        if not report.all_ready and not load_user_settings().get("offline_lite") and self.winfo_exists():
            self._open_setup_dialog(initial_report=report, auto_start=True)

    def _on_runtime_changed(self, mode: str) -> None:
        self.runtime_mode = mode
        self._refresh_status_async()

    def _open_settings(self) -> None:
        if not self.selected_notebook:
            self._open_setup_dialog()
            return

        def refresh_feedback(enabled: bool, reset: bool) -> None:
            for child in self.answer_text.winfo_children():
                if isinstance(child, FeedbackBar):
                    child.refresh(enabled, reset)

        LearningSettings(self, self.client, self.selected_notebook, self.COLORS,
                         refresh_feedback, self._open_setup_dialog)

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
            runtime_mode=self.runtime_mode,
            on_runtime_change=self._on_runtime_changed,
        )

    def _on_setup_finished(self) -> None:
        self._refresh_notebooks()
        self._refresh_status_async()

    def _seed_sample_notebook(self) -> None:
        if self._busy_index:
            return
        nb = self.client.local.seed_sample_notebook()
        if nb:
            self._refresh_notebooks(select_id=nb.id, force_select=True)
            self._refresh_status_async()

    def _refresh_status_async(self) -> None:
        notebook_id = self.selected_notebook.id if self.selected_notebook else None
        mode = self.runtime_mode

        def worker() -> None:
            status = self.client.local.get_local_status(notebook_id, runtime_mode=mode)

            def apply_if_current() -> None:
                current = self.selected_notebook.id if self.selected_notebook else None
                if notebook_id == current and mode == self.runtime_mode:
                    self._apply_status(status)

            _safe_after(self, apply_if_current)

        threading.Thread(target=worker, daemon=True).start()

    def _on_header_model_selected(self, _event: object = None) -> None:
        chosen = self.active_model_var.get().strip()
        if not chosen:
            return
        app_config.set_local_model(chosen)
        save_user_settings({"llm_model": chosen, "offline_lite": False})
        self._refresh_status_async()

    def _apply_status(self, status: Dict[str, Any]) -> None:
        prefix = "Docker Ollama" if status.get("runtime_mode") == "docker" else "Ollama"
        detected_llms = list(status.get("detected_llms") or [])
        active_llm = str(status.get("llm_model") or app_config.get_local_model())
        if len(detected_llms) >= 2:
            self.active_model_combo.configure(values=detected_llms)
            self.active_model_var.set(
                resolve_installed_model(detected_llms, active_llm) or active_llm
            )
            if not self.active_model_combo.winfo_ismapped():
                self.active_model_combo.pack(side="right", padx=(0, 6), before=self.ollama_pill)
        elif self.active_model_combo.winfo_ismapped():
            self.active_model_combo.pack_forget()

        if status.get("llm_ready") and status.get("embed_ready"):
            self.ollama_pill.configure(
                text=f"● {prefix} ready",
                bg="#DCFCE7",
                fg=self.COLORS["success"],
            )
        elif status.get("ollama_online"):
            self.ollama_pill.configure(
                text=f"● {prefix} · Check models",
                bg="#FEF3C7",
                fg=self.COLORS["warning"],
            )
        else:
            self.ollama_pill.configure(
                text=f"○ {prefix} offline",
                bg="#FEF3C7",
                fg=self.COLORS["warning"],
            )

        if self.selected_notebook:
            chunks = status.get("chunk_count", 0)
            embedded = status.get("embedded_count", 0)
            if chunks:
                self.source_count_label.configure(text=f"{embedded}/{chunks} chunks indexed")
            else:
                self.source_count_label.configure(text="Documents & links")

    def _refresh_notebooks(
        self,
        select_id: Optional[str] = None,
        force_select: bool = False,
    ) -> None:
        self.notebooks = self.client.list_notebooks(backend="local")
        if not self.notebooks:
            self.selected_notebook = None
            self._filter_notebooks()
            self._clear_selected_notebook_ui()
            return

        target_idx: Optional[int] = None
        wanted_id = select_id or (self.selected_notebook.id if self.selected_notebook else None)
        if wanted_id:
            for idx, nb in enumerate(self.notebooks):
                if nb.id == wanted_id:
                    target_idx = idx
                    break
        if target_idx is None:
            target_idx = 0

        target_nb = self.notebooks[target_idx]
        changed = (
            force_select
            or self.selected_notebook is None
            or self.selected_notebook.id != target_nb.id
            or self.selected_notebook.title != target_nb.title
        )
        self.selected_notebook = target_nb

        self._filter_notebooks()
        if changed:
            self._load_selected_notebook()

    def _filter_notebooks(self, *_args: str) -> None:
        for child in self.notebook_rows_frame.winfo_children():
            child.destroy()
        query = self.search.get().strip().casefold()
        c = self.COLORS
        for index, notebook in enumerate(self.notebooks):
            if query not in notebook.title.casefold():
                continue
            selected = self.selected_notebook and self.selected_notebook.id == notebook.id
            tk.Button(self.notebook_rows_frame, text=notebook.title,
                      bg=c["sidebar_active" if selected else "sidebar"],
                      fg=c["primary_dark"] if selected else c["text"],
                      activebackground=c["sidebar_hover"], activeforeground=c["text"],
                      font=("Segoe UI", 10, "bold" if selected else "normal"),
                      bd=0, relief="flat", wraplength=173, anchor="w", justify="left",
                      padx=12, pady=9, cursor="hand2",
                      command=lambda i=index: self._on_notebook_row_click(i)).pack(fill="x", pady=2)
        if not self.notebook_rows_frame.winfo_children():
            tk.Label(self.notebook_rows_frame, text="No matches" if query else "No notebooks yet",
                     bg=c["sidebar"], fg=c["sidebar_muted"], pady=12).pack()
        if _args:
            self.notebook_canvas.yview_moveto(0)

    def _on_notebook_row_click(self, index: int) -> None:
        if not self._busy_query and 0 <= index < len(self.notebooks):
            self._hide_notebooks()
            if self.notebooks[index] != self.selected_notebook:
                self._select_notebook(index)

    def _select_notebook(self, index: int) -> None:
        if not (0 <= index < len(self.notebooks)):
            return
        nb = self.notebooks[index]
        self.selected_notebook = nb
        self._refresh_notebooks(select_id=nb.id, force_select=True)

    def _load_selected_notebook(self) -> None:
        notebook = self.selected_notebook
        if not notebook:
            self._clear_selected_notebook_ui()
            return
        self.chat_history = []
        self.title_label.configure(text=notebook.title)
        self.backend_label.configure(text=notebook.backend.upper())
        self.notebook_menu.state(["!disabled"])
        self._placeholder_text = "Ask about your sources…"
        if self._has_placeholder:
            self._set_placeholder()
        self._refresh_sources()
        self._refresh_studio_outputs()
        self._show_welcome()
        self._refresh_status_async()

    def _clear_selected_notebook_ui(self) -> None:
        self.chat_history = []
        self.title_label.configure(text="No notebooks")
        self.backend_label.configure(text="LOCAL")
        self.notebook_menu.state(["disabled"])
        self._placeholder_text = "Create a notebook first…"
        if self._has_placeholder:
            self._set_placeholder()
        self._refresh_sources()
        self._refresh_studio_outputs()
        self._show_welcome()

    def _show_welcome(self) -> None:
        self._research_cards.clear()
        self.answer_text.configure(state="normal")
        self.answer_text.delete("1.0", tk.END)
        self.answer_text.configure(state="disabled")
        self.transcript_frame.pack_forget()
        self.welcome_frame.pack(fill="both", expand=True)
        self._populate_suggested_prompts()

    def _show_transcript(self) -> None:
        self.welcome_frame.pack_forget()
        if not self.transcript_frame.winfo_ismapped():
            self.transcript_frame.pack(fill="both", expand=True)

    def _populate_suggested_prompts(self) -> None:
        for child in self.prompts_grid.winfo_children():
            child.destroy()
        actions: list[tuple[str, Callable[[], None]]]
        if not self.selected_notebook:
            title = "Start a notebook"
            subtitle = "Keep related files, links and questions together."
            actions = [("Create notebook", self._create_notebook)]
        elif not self._active_source_count:
            title = "Add your first source"
            subtitle = "Use a PDF, Markdown file, text file or web page to start asking questions."
            actions = [("Add a file", self._add_source), ("Add a web link", self._add_url_source)]
        else:
            title = self.selected_notebook.title
            subtitle = "Ask a question or choose a starting point."
            prompts = [
                ("Summarize", "Summarize the key ideas in my sources."),
                ("Key findings", "What are the key findings and supporting evidence?"),
                ("Explain terms", "Define the key terms in my sources with examples."),
                ("Compare ideas", "Compare the main ideas and explain where they differ."),
            ]
            actions = [(label, lambda p=prompt: self._use_suggested_prompt(p))
                       for label, prompt in prompts]
        self.welcome_title_lbl.configure(text=title)
        self.welcome_sub_lbl.configure(text=subtitle)
        for i, (label, action) in enumerate(actions):
            button = ttk.Button(self.prompts_grid, text=label, command=action, cursor="hand2",
                                style="Secondary.TButton", width=14)
            button.grid(row=i // 2, column=i % 2, padx=4, pady=4)

    def _use_suggested_prompt(self, prompt: str) -> None:
        if self._busy_query or not self.selected_notebook:
            return
        self._has_placeholder = False
        self.question_entry.configure(fg=self.COLORS["text"])
        self.question_entry.delete("1.0", tk.END)
        self.question_entry.insert("1.0", prompt)
        self._ask_question()

    def _set_placeholder(self) -> None:
        self._has_placeholder = True
        self.question_entry.delete("1.0", tk.END)
        self.question_entry.insert("1.0", self._placeholder_text)
        self.question_entry.configure(fg=self.COLORS["muted"])

    def _clear_placeholder(self, _event: object = None) -> None:
        if self._has_placeholder:
            self._has_placeholder = False
            self.question_entry.delete("1.0", tk.END)
            self.question_entry.configure(fg=self.COLORS["text"])

    def _restore_placeholder(self, _event: object = None) -> None:
        if not self.question_entry.get("1.0", "end-1c").strip():
            self._set_placeholder()

    def _on_composer_enter(self, _event: object = None) -> str:
        self._ask_question()
        return "break"

    def _read_composer_text(self) -> str:
        if self._has_placeholder:
            return ""
        return self.question_entry.get("1.0", "end-1c").strip()

    def _clear_composer(self) -> None:
        self._has_placeholder = False
        self.question_entry.delete("1.0", tk.END)
        self.question_entry.configure(fg=self.COLORS["text"])
        if self.focus_get() != self.question_entry:
            self._set_placeholder()

    def _clear_chat(self) -> None:
        if self._busy_query:
            return
        self.chat_history = []
        self._show_welcome()

    def _refresh_sources(self) -> None:
        for child in self.source_cards_frame.winfo_children():
            child.destroy()

        if not self.selected_notebook:
            self._active_source_count = 0
            self.sources_card_title.configure(text="Sources (0)")
            self.source_count_label.configure(text="No notebook selected")
            if not self._busy_query:
                self.chat_status_label.configure(text="")
            return

        sources = self.client.local.list_sources(self.selected_notebook.id)
        try:
            chunk_stats = self.client.local.get_source_chunk_stats(self.selected_notebook.id)
        except Exception:
            chunk_stats = {}

        self._active_source_count = len(sources)
        self.sources_card_title.configure(text=f"Sources ({len(sources)})")
        if not self._busy_query:
            suffix = f"{len(sources)} source{'s' if len(sources) != 1 else ''} active"
            self.chat_status_label.configure(text=suffix)
        if self.selected_notebook and self.welcome_frame.winfo_manager():
            self._populate_suggested_prompts()

        if not sources:
            self.source_count_label.configure(text="Documents & links")
            empty_card = tk.Frame(
                self.source_cards_frame,
                bg="#F6F8FC",
                highlightbackground=self.COLORS["border"],
                highlightthickness=1,
                padx=14,
                pady=18,
            )
            empty_card.pack(fill="x", padx=2, pady=4)
            tk.Label(
                empty_card,
                text="No sources indexed yet",
                bg="#F6F8FC",
                fg=self.COLORS["text"],
                font=("Segoe UI", 9, "bold"),
            ).pack()
            tk.Label(
                empty_card,
                text="PDF, Markdown, text and web links are supported.",
                bg="#F6F8FC",
                fg=self.COLORS["muted"],
                font=("Segoe UI", 8),
                wraplength=164,
                justify="center",
            ).pack(pady=(4, 0))
            return

        for source in sources:
            total_chunks, embedded_chunks = chunk_stats.get(source.id, (0, 0))
            self._render_source_card(source, total_chunks, embedded_chunks)

    def _render_source_card(self, source: Source, total_chunks: int, embedded_chunks: int) -> None:
        badge_map = {
            "markdown": ("MD", "#ECEBFF", self.COLORS["primary_dark"]),
            "md": ("MD", "#ECEBFF", self.COLORS["primary_dark"]),
            "pdf": ("PDF", "#FEE2E2", "#B91C1C"),
            "text": ("TXT", "#DBEAFE", "#1D4ED8"),
            "txt": ("TXT", "#DBEAFE", "#1D4ED8"),
            "url": ("URL", "#DCFCE7", "#15803D"),
        }
        stype = source.source_type.lower()
        badge_text, badge_bg, badge_fg = badge_map.get(stype, (stype[:4].upper(), "#F3F4F6", self.COLORS["text"]))

        card = tk.Frame(
            self.source_cards_frame,
            bg="#FFFFFF",
            highlightbackground=self.COLORS["border"],
            highlightthickness=1,
        )
        card.pack(fill="x", padx=2, pady=(0, 8))

        inner = tk.Frame(card, bg="#FFFFFF", padx=10, pady=9)
        inner.pack(side="left", fill="both", expand=True)

        top_row = tk.Frame(inner, bg="#FFFFFF")
        top_row.pack(fill="x")

        tk.Label(
            top_row,
            text=badge_text,
            bg=badge_bg,
            fg=badge_fg,
            font=("Segoe UI", 7, "bold"),
            padx=5,
            pady=2,
        ).pack(side="left", anchor="n")

        title_text = source.title if len(source.title) <= 28 else source.title[:26].rstrip() + "…"
        tk.Label(
            top_row,
            text=title_text,
            bg="#FFFFFF",
            fg=self.COLORS["text"],
            font=("Segoe UI", 9, "bold"),
            anchor="w",
            wraplength=130,
            justify="left",
        ).pack(side="left", fill="x", expand=True, padx=(8, 0))

        type_label = {"markdown": "Markdown", "pdf": "PDF", "text": "Text", "txt": "Text", "url": "Web URL"}.get(
            stype, source.source_type.title()
        )
        if total_chunks > 0:
            meta_text = f"{embedded_chunks}/{total_chunks} chunks indexed"
        else:
            meta_text = f"{type_label} document • {source.char_count:,} chars"

        tk.Label(
            inner,
            text=meta_text,
            bg="#FFFFFF",
            fg=self.COLORS["muted"],
            font=("Segoe UI", 8),
            anchor="w",
        ).pack(fill="x", pady=(4, 6))

        foot_row = tk.Frame(inner, bg="#FFFFFF")
        foot_row.pack(fill="x")

        for label, color, action in (("Open", "primary", self._preview_source),
                                     ("Remove", "muted", self._delete_source)):
            tk.Button(foot_row, text=label, bg="white", fg=self.COLORS[color],
                      font=("Segoe UI", 9), bd=0, relief="flat", cursor="hand2",
                      activebackground="#EBF1FF", command=lambda fn=action: fn(source)
                      ).pack(side="left", padx=(0, 8))

    def _preview_source(self, source: Source) -> None:
        _SourcePreviewDialog(self, self.COLORS, source)

    def _delete_source(self, source: Source) -> None:
        if self._busy_index or self._busy_query:
            messagebox.showinfo(
                "Operation in progress",
                "Please wait until indexing or answering finishes before deleting a source.",
                parent=self,
            )
            return
        if not messagebox.askyesno(
            "Delete source",
            f"Remove '{source.title}' and its indexed chunks? This also removes study sets citing this source.",
            icon="warning",
            parent=self,
        ):
            return
        try:
            self.client.delete_source(source.id)
            self._refresh_sources()
            self._refresh_status_async()
        except Exception as exc:
            messagebox.showerror("Could not delete source", str(exc), parent=self)

    def _create_notebook(self) -> None:
        title = simpledialog.askstring("New notebook", "Notebook name:", parent=self)
        if not title or not title.strip():
            return
        try:
            nb = self.client.create_notebook(title.strip())
            self._hide_notebooks()
            self.search.set("")
            self._refresh_notebooks(select_id=nb.id, force_select=True)
        except Exception as exc:
            messagebox.showerror("Could not create notebook", str(exc), parent=self)

    def _rename_selected_notebook(self) -> None:
        if not self.selected_notebook:
            return
        new_title = simpledialog.askstring(
            "Rename notebook",
            "New notebook name:",
            initialvalue=self.selected_notebook.title,
            parent=self,
        )
        if not new_title or not new_title.strip():
            return
        cleaned = new_title.strip()
        if cleaned == self.selected_notebook.title:
            return
        try:
            self.client.rename_notebook(self.selected_notebook.id, cleaned)
            self.selected_notebook = Notebook(
                id=self.selected_notebook.id,
                title=cleaned,
                backend=self.selected_notebook.backend,
                source_count=self.selected_notebook.source_count,
                created_at=self.selected_notebook.created_at,
                updated_at=self.selected_notebook.updated_at,
            )
            self.title_label.configure(text=cleaned)
            if self.welcome_frame.winfo_manager():
                self._populate_suggested_prompts()
            self.search.set("")
            self._refresh_notebooks(select_id=self.selected_notebook.id, force_select=False)
        except Exception as exc:
            messagebox.showerror("Could not rename notebook", str(exc), parent=self)

    def _delete_selected_notebook(self) -> None:
        if not self.selected_notebook:
            return
        self._delete_notebook_by_id(self.selected_notebook.id)

    def _delete_notebook_by_id(self, notebook_id: str) -> None:
        if self._busy_query or self._busy_index:
            messagebox.showinfo(
                "Operation in progress",
                "Please wait until the current task finishes before deleting a notebook.",
                parent=self,
            )
            return
        target = next((nb for nb in self.notebooks if nb.id == notebook_id), None)
        if not target:
            return
        confirmed = messagebox.askyesno(
            "Delete notebook",
            f"Delete '{target.title}' and all of its indexed sources, chunks, and embeddings?\n\nThis action cannot be undone.",
            icon="warning",
            parent=self,
        )
        if not confirmed:
            return
        try:
            self.client.delete_notebook(notebook_id)
            if self.selected_notebook and self.selected_notebook.id == notebook_id:
                self.selected_notebook = None
                self.chat_history = []
            self._refresh_notebooks(force_select=True)
            self._refresh_status_async()
        except Exception as exc:
            messagebox.showerror("Could not delete notebook", str(exc), parent=self)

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

    def _sync_deep_research_toggle_style(self) -> None:
        if getattr(self, "deep_research_var", None) and self.deep_research_var.get():
            self.deep_research_toggle.configure(bg="#7C3AED", fg="#FFFFFF")
            self.ask_button.configure(text="Research  ↑")
        else:
            self.deep_research_toggle.configure(bg="#F5F3FF", fg=self.COLORS["primary_dark"])
            self.ask_button.configure(text="Ask  ↑")

    def _ask_question(self) -> None:
        if not self.selected_notebook:
            messagebox.showinfo("Select a notebook", "Choose a notebook before asking a question.", parent=self)
            return
        question = self._read_composer_text()
        if not question or self._busy_query:
            return

        self._clear_composer()
        notebook_id = self.selected_notebook.id
        history_snapshot = list(self.chat_history)
        use_deep = bool(getattr(self, "deep_research_var", None) and self.deep_research_var.get())

        self._busy_query = True
        self.ask_button.state(["disabled"])
        self._stream_raw_buffer = []
        self._begin_chat_turn(question)
        self._ensure_animation_loop()

        def on_event(event: Dict[str, Any]) -> None:
            _safe_after(self, lambda e=event: self._handle_research_event(e))

        def worker() -> None:
            try:
                if use_deep:
                    report = self.client.run_deep_research(
                        notebook_id=notebook_id,
                        topic=question,
                        depth="standard",
                        on_event=on_event,
                    )
                    answer = Answer(
                        content=report.report_markdown,
                        citations=report.citations,
                        backend="local",
                        notebook_id=notebook_id,
                    )
                    _safe_after(self, self._refresh_studio_outputs)
                else:
                    answer = self.client.query(
                        notebook_id,
                        question,
                        history=history_snapshot,
                        on_event=on_event,
                    )
            except Exception as exc:
                err_msg = str(exc)
                _safe_after(self, lambda m=err_msg: self._finish_chat_error(m))
            else:
                _safe_after(self, lambda q=question, a=answer: self._finish_chat_turn(q, a))

        threading.Thread(target=worker, daemon=True).start()

    def _begin_chat_turn(self, question: str) -> None:
        self._show_transcript()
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
        self.chat_status_label.configure(text="")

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

        if answer.learning and answer.citations and answer.backend == "local":
            bar = FeedbackBar(self.answer_text, self.client, answer, self.COLORS)
            bar.refresh(self.client.learning_stats(answer.notebook_id)["enabled"])
            self.answer_text.insert("stream_end", "\n")
            self.answer_text.window_create("stream_end", window=bar, pady=5)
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
        self.chat_status_label.configure(text="")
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
        if not self._indexing_active and not self._active_stream_active and not self._busy_studio:
            self._anim_running = False
            return

        self._anim_frame += 1
        spinner = _SPINNER_FRAMES[self._anim_frame % len(_SPINNER_FRAMES)]

        if self._indexing_active:
            self.index_stage_label.configure(text=f"{spinner}  {self._indexing_text}")

        if self._busy_studio:
            self.studio_progress_label.configure(text=f"{spinner}  {self._studio_status_text}")

        if self._active_research_card is not None:
            self._active_research_card.tick(self._anim_frame)

        if self._active_stream_active and "stream_end" in self.answer_text.mark_names():
            self.answer_text.configure(state="normal")
            self._remove_cursor_if_present()
            if (self._anim_frame // 3) % 2 == 0:
                self.answer_text.insert("stream_end", "▍", ("stream_cursor",))
            self.answer_text.configure(state="disabled")

        self.after(120, self._tick_animations)

    # AI Studio Side Deck actions & saved output cards
    def _refresh_studio_outputs(self) -> None:
        for child in self.studio_outputs_frame.winfo_children():
            child.destroy()

        if not self.selected_notebook:
            self.studio_outputs_title.configure(text="SAVED OUTPUTS (0)")
            return

        nb_id = self.selected_notebook.id
        try:
            decks = self.client.list_slide_decks(nb_id)
            notes = self.client.list_studio_notes(nb_id)
            reports = self.client.list_research_reports(nb_id)
            podcasts = self.client.list_podcasts(nb_id)
        except Exception:
            decks, notes, reports, podcasts = [], [], [], []

        total = len(decks) + len(notes) + len(reports) + len(podcasts)
        self.studio_outputs_title.configure(text=f"SAVED OUTPUTS ({total})")

        if total == 0:
            tk.Label(
                self.studio_outputs_frame,
                text="Your saved work will appear here.",
                bg=self.COLORS["surface"],
                fg=self.COLORS["muted"],
                font=("Segoe UI", 8),
                wraplength=190,
                justify="center",
                padx=10,
                pady=18,
            ).pack(fill="x")
            return

        for report in reports:
            self._render_studio_item(
                icon="🔎",
                badge=f"RESEARCH • {report.depth.upper()}",
                badge_bg="#EDE9FE",
                badge_fg="#4C1D95",
                title=report.topic,
                subtitle=f"{len(report.steps)} steps • {len(report.citations)} cites",
                on_open=lambda r=report: self._open_research_report(r),
                on_delete=lambda rid=report.id: self._delete_research_report(rid),
            )

        for deck in decks:
            self._render_studio_item(
                icon="🎞",
                badge=f"{len(deck.slides)} SLIDES",
                badge_bg="#ECEBFF",
                badge_fg=self.COLORS["primary_dark"],
                title=deck.title,
                subtitle=deck.topic or "Presentation Deck",
                on_open=lambda d=deck: self._open_slide_deck(d),
                on_delete=lambda did=deck.id: self._delete_slide_deck(did),
            )

        for note in notes:
            is_brief = note.kind == "briefing"
            self._render_studio_item(
                icon="⚡" if is_brief else "📘",
                badge="BRIEFING" if is_brief else "STUDY GUIDE",
                badge_bg="#FEF3C7" if is_brief else "#DBEAFE",
                badge_fg="#B45309" if is_brief else "#1D4ED8",
                title=note.title,
                subtitle=note.created_at.strftime("%Y-%m-%d %H:%M"),
                on_open=lambda n=note: self._open_studio_note(n),
                on_delete=lambda nid=note.id: self._delete_studio_note(nid),
            )

        for pod in podcasts:
            self._render_studio_item(
                icon="🎙",
                badge="AUDIO",
                badge_bg="#DCFCE7",
                badge_fg=self.COLORS["success"],
                title=pod.title,
                subtitle=f"{len(pod.transcript)} turns",
                on_open=lambda p=pod: _AudioOverviewDialog(self, self.COLORS, p),
                on_delete=(lambda pid=pod.id: self._delete_podcast(pid)) if pod.id else None,
            )

    def _render_studio_item(
        self,
        icon: str,
        badge: str,
        badge_bg: str,
        badge_fg: str,
        title: str,
        subtitle: str,
        on_open: Callable[[], None],
        on_delete: Optional[Callable[[], None]] = None,
    ) -> None:
        card = tk.Frame(
            self.studio_outputs_frame,
            bg="#F6F8FC",
            highlightbackground=self.COLORS["border"],
            highlightthickness=1,
            padx=10,
            pady=8,
            cursor="hand2",
        )
        card.pack(fill="x", padx=2, pady=(0, 7))

        top = tk.Frame(card, bg="#F6F8FC")
        top.pack(fill="x")
        tk.Label(top, text=icon, bg="#F6F8FC", font=("Segoe UI", 10), cursor="hand2").pack(side="left")
        short_title = title if len(title) <= 28 else title[:26].rstrip() + "…"
        t_lbl = tk.Label(
            top,
            text=short_title,
            bg="#F6F8FC",
            fg=self.COLORS["text"],
            font=("Segoe UI", 9, "bold"),
            anchor="w",
            cursor="hand2",
        )
        t_lbl.pack(side="left", fill="x", expand=True, padx=(6, 0))

        if on_delete is not None:
            del_lbl = tk.Label(
                top,
                text="🗑",
                bg="#F6F8FC",
                fg=self.COLORS["muted"],
                font=("Segoe UI", 8),
                padx=4,
                cursor="hand2",
            )
            del_lbl.pack(side="right")
            del_lbl.bind("<Button-1>", lambda _e: on_delete())
            del_lbl.bind("<Enter>", lambda _e, w=del_lbl: w.configure(fg=self.COLORS["danger"]))
            del_lbl.bind("<Leave>", lambda _e, w=del_lbl: w.configure(fg=self.COLORS["muted"]))

        foot = tk.Frame(card, bg="#F6F8FC")
        foot.pack(fill="x", pady=(4, 0))
        b_lbl = tk.Label(
            foot,
            text=badge,
            bg=badge_bg,
            fg=badge_fg,
            font=("Segoe UI", 7, "bold"),
            padx=6,
            pady=1,
            cursor="hand2",
        )
        b_lbl.pack(side="left")
        s_lbl = tk.Label(
            foot,
            text=subtitle,
            bg="#F6F8FC",
            fg=self.COLORS["muted"],
            font=("Segoe UI", 8),
            anchor="w",
            cursor="hand2",
        )
        s_lbl.pack(side="left", padx=(6, 0))

        for w in (card, top, t_lbl, foot, b_lbl, s_lbl):
            w.bind("<Button-1>", lambda _e: on_open())

    def _require_studio_ready(self) -> Optional[Notebook]:
        if not self.selected_notebook:
            messagebox.showinfo("Select a notebook", "Choose a notebook first.", parent=self)
            return None
        if self._busy_studio:
            messagebox.showinfo("Studio busy", "Another AI Studio generation is already running.", parent=self)
            return None
        if self._active_source_count == 0:
            messagebox.showinfo(
                "Add a source first",
                "Please add at least one file or URL source before generating Studio artifacts.",
                parent=self,
            )
            return None
        return self.selected_notebook

    def _begin_studio_job(self, message: str) -> None:
        self._busy_studio = True
        self._studio_status_text = message
        self.studio_progress_banner.pack(fill="x", padx=12, pady=(0, 8), before=self.studio_outputs_title.master)
        self._ensure_animation_loop()

    def _end_studio_job(self) -> None:
        self._busy_studio = False
        self._studio_status_text = ""
        self.studio_progress_banner.pack_forget()

    def _start_slide_deck_flow(self) -> None:
        nb = self._require_studio_ready()
        if not nb:
            return
        dlg = _SlideDeckOptionsDialog(
            self,
            self.COLORS,
            nb.title,
            on_storyboard=lambda topic_val: self.client.generate_storyboards(nb.id, topic=topic_val),
        )
        self.wait_window(dlg)
        if dlg.result is None:
            return
        opts = dlg.result

        self._begin_studio_job(f"Designing {opts['slide_count']}-slide deck...")

        def on_progress(event: Dict[str, Any]) -> None:
            detail = event.get("detail")
            if detail:
                _safe_after(self, lambda d=detail: setattr(self, "_studio_status_text", d))

        def worker() -> None:
            try:
                deck = self.client.generate_slide_deck(
                    nb.id,
                    slide_count=opts["slide_count"],
                    topic=opts["topic"],
                    angle=opts["angle"],
                    theme_id=opts["theme_id"],
                    brand_label=opts["brand_label"],
                    concise_bullets=opts["concise_bullets"],
                    on_progress=on_progress,
                )
            except Exception as exc:
                _safe_after(self, lambda m=str(exc): self._on_studio_error(m))
            else:
                _safe_after(self, lambda d=deck: self._on_slide_deck_ready(d))

        threading.Thread(target=worker, daemon=True).start()

    def _on_slide_deck_ready(self, deck: SlideDeck) -> None:
        self._end_studio_job()
        self._refresh_studio_outputs()
        self._open_slide_deck(deck)

    def _open_slide_deck(self, deck: SlideDeck) -> None:
        _SlideDeckViewerDialog(
            self,
            self.COLORS,
            deck,
            on_export_html=lambda d: self.client.export_slide_deck_html(d),
            on_export_md=lambda d: self.client.export_slide_deck_markdown(d),
            on_export_pptx=lambda d, p=None: self.client.export_slide_deck_pptx(d, output_path=p),
            on_export_pdf=lambda d, p=None: self.client.export_slide_deck_pdf(d, output_path=p),
            on_condense_deck=lambda d, idx: self._condense_and_refresh(d, idx),
            on_theme_change=lambda d, tid: self._retheme_and_refresh(d, tid),
        )

    def _open_studio_note(self, note: StudioNote) -> None:
        _StudioNoteDialog(
            self,
            self.COLORS,
            note,
            on_export_pdf=lambda n, p=None: self.client.export_studio_note_pdf(n, output_path=p),
        )

    def _condense_and_refresh(self, deck: SlideDeck, slide_index: Optional[int]) -> SlideDeck:
        updated = self.client.condense_slide_deck(deck, slide_index=slide_index, max_words=6)
        self._refresh_studio_outputs()
        return updated

    def _retheme_and_refresh(self, deck: SlideDeck, theme_id: str) -> SlideDeck:
        updated = self.client.update_slide_deck_theme(deck, theme_id=theme_id)
        self._refresh_studio_outputs()
        return updated

    def _study(self, cards):
        notebook = self._require_studio_ready()
        if notebook:
            StudyWindow(self, self.client.study, notebook, cards)

    def _start_studio_note_flow(self, kind: str) -> None:
        nb = self._require_studio_ready()
        if not nb:
            return
        label = "Executive Briefing" if kind == "briefing" else "Study Guide"
        self._begin_studio_job(f"Creating {label}...")

        def on_progress(event: Dict[str, Any]) -> None:
            detail = event.get("detail")
            if detail:
                _safe_after(self, lambda d=detail: setattr(self, "_studio_status_text", d))

        def worker() -> None:
            try:
                note = self.client.generate_studio_note(nb.id, kind=kind, on_progress=on_progress)
            except Exception as exc:
                _safe_after(self, lambda m=str(exc): self._on_studio_error(m))
            else:
                _safe_after(self, lambda n=note: self._on_studio_note_ready(n))

        threading.Thread(target=worker, daemon=True).start()

    def _on_studio_note_ready(self, note: StudioNote) -> None:
        self._end_studio_job()
        self._refresh_studio_outputs()
        self._open_studio_note(note)

    def _start_audio_overview_flow(self) -> None:
        nb = self._require_studio_ready()
        if not nb:
            return
        self._begin_studio_job("Generating Audio Overview...")

        def worker() -> None:
            try:
                podcast = self.client.generate_podcast(nb.id)
            except Exception as exc:
                _safe_after(self, lambda m=str(exc): self._on_studio_error(m))
            else:
                _safe_after(self, lambda p=podcast: self._on_podcast_ready(p))

        threading.Thread(target=worker, daemon=True).start()

    def _on_podcast_ready(self, podcast: Any) -> None:
        self._end_studio_job()
        self._refresh_studio_outputs()
        if isinstance(podcast, Podcast):
            _AudioOverviewDialog(self, self.COLORS, podcast)

    def _on_studio_error(self, message: str) -> None:
        self._end_studio_job()
        messagebox.showerror("Studio generation failed", message, parent=self)

    def _delete_slide_deck(self, deck_id: str) -> None:
        if messagebox.askyesno("Delete slide deck", "Remove this saved Slide Deck?", parent=self):
            self.client.delete_slide_deck(deck_id)
            self._refresh_studio_outputs()

    def _delete_studio_note(self, note_id: str) -> None:
        if messagebox.askyesno("Delete output", "Remove this saved Studio document?", parent=self):
            self.client.delete_studio_note(note_id)
            self._refresh_studio_outputs()

    def _delete_podcast(self, podcast_id: str) -> None:
        if messagebox.askyesno("Delete audio overview", "Remove this saved Audio Overview?", parent=self):
            self.client.delete_podcast(podcast_id)
            self._refresh_studio_outputs()

    def _start_deep_research_flow(self) -> None:
        nb = self._require_studio_ready()
        if not nb:
            return
        dlg = _DeepResearchDialog(self, self.COLORS, default_topic=nb.title)
        self.wait_window(dlg)
        opts = dlg.result
        if not opts:
            return

        self._begin_studio_job(f"Deep Research ({opts['depth']})...")

        def on_event(event: Dict[str, Any]) -> None:
            detail = event.get("detail")
            if detail:
                _safe_after(self, lambda d=detail: setattr(self, "_studio_status_text", d))

        def worker() -> None:
            try:
                report = self.client.run_deep_research(
                    notebook_id=nb.id,
                    topic=opts["topic"],
                    depth=opts["depth"],
                    allow_web=opts["allow_web"],
                    seed_urls=opts["seed_urls"],
                    on_event=on_event,
                )
            except Exception as exc:
                _safe_after(self, lambda m=str(exc): self._on_studio_error(m))
            else:
                _safe_after(self, lambda r=report: self._on_deep_research_ready(r))

        threading.Thread(target=worker, daemon=True).start()

    def _on_deep_research_ready(self, report: ResearchReport) -> None:
        self._end_studio_job()
        self._refresh_studio_outputs()
        self._open_research_report(report)

    def _open_research_report(self, report: ResearchReport) -> None:
        full_md = self.client.local.deep_research_agent.format_full_markdown(report)
        adapter = StudioNote(
            id=report.id,
            notebook_id=report.notebook_id,
            kind="briefing",
            title=f"Deep Research: {report.topic}",
            content_markdown=full_md,
        )
        _StudioNoteDialog(
            self,
            self.COLORS,
            adapter,
            on_export_pdf=lambda _n, p=None, r=report: self.client.export_research_report_pdf(r, output_path=p),
        )

    def _delete_research_report(self, report_id: str) -> None:
        if messagebox.askyesno("Delete research report", "Remove this saved Deep Research dossier?", parent=self):
            self.client.delete_research_report(report_id)
            self._refresh_studio_outputs()


def main() -> None:
    """Launch the Local Notebook desktop app."""
    app = LocalNotebookDesktop()
    app.mainloop()


if __name__ == "__main__":
    main()
