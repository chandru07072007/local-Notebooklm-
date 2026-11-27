"""Lightweight Markdown parser and Tkinter text renderer for LLM-style answers."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Tuple

BlockToken = Tuple[str, Any]
InlineToken = Tuple[str, str]

_INLINE_PATTERN = re.compile(
    r"(`[^`\n]+`|\*\*[^*\n]+\*\*|\*[^*\n]+\*|\[\d+(?:\s*,\s*\d+)*\])"
)
_NUMBERED_PATTERN = re.compile(r"^(\d+\.)\s+(.*)$")


def parse_markdown_blocks(text: str) -> List[BlockToken]:
    """Parses Markdown text into structured block tokens."""
    blocks: List[BlockToken] = []
    lines = text.replace("\r\n", "\n").split("\n")
    in_code = False
    code_lang = ""
    code_lines: List[str] = []

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            if in_code:
                blocks.append(("code_block", (code_lang, "\n".join(code_lines))))
                in_code = False
                code_lang = ""
                code_lines = []
            else:
                in_code = True
                code_lang = stripped[3:].strip()
            continue

        if in_code:
            code_lines.append(line)
            continue

        if not stripped:
            blocks.append(("blank", ""))
        elif stripped.startswith("### "):
            blocks.append(("h3", stripped[4:].strip()))
        elif stripped.startswith("## "):
            blocks.append(("h2", stripped[3:].strip()))
        elif stripped.startswith("# "):
            blocks.append(("h2", stripped[2:].strip()))
        elif stripped in ("---", "***", "___"):
            blocks.append(("hr", ""))
        elif stripped.startswith(("- ", "* ")):
            blocks.append(("bullet", stripped[2:].strip()))
        else:
            num_match = _NUMBERED_PATTERN.match(stripped)
            if num_match:
                blocks.append(("numbered", (num_match.group(1), num_match.group(2).strip())))
            else:
                blocks.append(("paragraph", stripped))

    if in_code and code_lines:
        blocks.append(("code_block", (code_lang, "\n".join(code_lines))))

    return blocks


def tokenize_inline(text: str) -> List[InlineToken]:
    """Splits inline Markdown into bold, italic, code, citation, and plain text tokens."""
    tokens: List[InlineToken] = []
    pos = 0
    for match in _INLINE_PATTERN.finditer(text):
        if match.start() > pos:
            tokens.append(("text", text[pos:match.start()]))
        raw = match.group(0)
        if raw.startswith("`") and raw.endswith("`"):
            tokens.append(("inline_code", raw[1:-1]))
        elif raw.startswith("**") and raw.endswith("**"):
            tokens.append(("bold", raw[2:-2]))
        elif raw.startswith("*") and raw.endswith("*"):
            tokens.append(("italic", raw[1:-1]))
        else:
            tokens.append(("citation", raw))
        pos = match.end()
    if pos < len(text):
        tokens.append(("text", text[pos:]))
    return tokens


def configure_markdown_tags(widget: Any, colors: Dict[str, str]) -> None:
    """Configures LLM-style typography and citation tags on a tk.Text widget."""
    text_fg = colors.get("text", "#171323")
    muted_fg = colors.get("muted", "#6B6478")
    primary = colors.get("primary", "#7C3AED")
    primary_dark = colors.get("primary_dark", "#5B21B6")

    widget.tag_configure("md_body", font=("Segoe UI", 10), foreground=text_fg, spacing3=4)
    widget.tag_configure("md_h2", font=("Segoe UI", 13, "bold"), foreground=text_fg, spacing1=8, spacing3=4)
    widget.tag_configure("md_h3", font=("Segoe UI", 11, "bold"), foreground=primary_dark, spacing1=6, spacing3=3)
    widget.tag_configure("md_bold", font=("Segoe UI", 10, "bold"), foreground=text_fg)
    widget.tag_configure("md_italic", font=("Segoe UI", 10, "italic"), foreground=text_fg)
    widget.tag_configure(
        "md_inline_code",
        font=("Consolas", 9),
        foreground=primary_dark,
        background="#F3EEFF",
    )
    widget.tag_configure(
        "md_code_block",
        font=("Consolas", 9),
        foreground="#1E1B2E",
        background="#F5F3FA",
        lmargin1=16,
        lmargin2=16,
        rmargin=16,
        spacing1=4,
        spacing3=6,
    )
    widget.tag_configure("md_bullet", lmargin1=18, lmargin2=30, spacing3=3)
    widget.tag_configure("md_numbered", lmargin1=18, lmargin2=34, spacing3=3)
    widget.tag_configure(
        "md_citation",
        font=("Segoe UI", 8, "bold"),
        foreground="#FFFFFF",
        background=primary,
    )
    widget.tag_configure("md_hr", font=("Segoe UI", 6), foreground=muted_fg, spacing1=4, spacing3=4)


def _insert_inline(widget: Any, index: str, text: str, base_tags: Tuple[str, ...]) -> None:
    inline_tag_map = {
        "bold": ("md_bold",),
        "italic": ("md_italic",),
        "inline_code": ("md_inline_code",),
        "citation": ("md_citation",),
        "text": (),
    }
    for kind, value in tokenize_inline(text):
        tags = base_tags + inline_tag_map.get(kind, ())
        widget.insert(index, value, tags)


def insert_markdown(widget: Any, markdown_text: str, index: str = "end") -> None:
    """Renders formatted Markdown into a tk.Text widget at the given mark or index."""
    blocks = parse_markdown_blocks(markdown_text)
    last_was_blank = False

    for kind, payload in blocks:
        if kind == "blank":
            if not last_was_blank:
                widget.insert(index, "\n", ("md_body",))
            last_was_blank = True
            continue
        last_was_blank = False

        if kind == "h2":
            _insert_inline(widget, index, payload, ("md_h2",))
            widget.insert(index, "\n", ("md_h2",))
        elif kind == "h3":
            _insert_inline(widget, index, payload, ("md_h3",))
            widget.insert(index, "\n", ("md_h3",))
        elif kind == "hr":
            widget.insert(index, "─" * 44 + "\n", ("md_hr",))
        elif kind == "code_block":
            lang, code = payload
            header = f"[{lang}]\n" if lang else ""
            widget.insert(index, f"{header}{code}\n", ("md_code_block",))
        elif kind == "bullet":
            widget.insert(index, "•  ", ("md_body", "md_bullet", "md_bold"))
            _insert_inline(widget, index, payload, ("md_body", "md_bullet"))
            widget.insert(index, "\n", ("md_body", "md_bullet"))
        elif kind == "numbered":
            num_str, content = payload
            widget.insert(index, f"{num_str} ", ("md_body", "md_numbered", "md_bold"))
            _insert_inline(widget, index, content, ("md_body", "md_numbered"))
            widget.insert(index, "\n", ("md_body", "md_numbered"))
        else:
            _insert_inline(widget, index, payload, ("md_body",))
            widget.insert(index, "\n", ("md_body",))
