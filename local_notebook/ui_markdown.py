"""Standard CommonMark/GFM Markdown renderer for Tkinter using markdown-it-py and Pygments."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from markdown_it import MarkdownIt
from markdown_it.token import Token
from pygments import lex
from pygments.lexers import TextLexer, get_lexer_by_name
from pygments.token import Token as PygToken
from pygments.util import ClassNotFound

_MD = MarkdownIt("commonmark").enable("table").enable("strikethrough")
_CITATION_PATTERN = re.compile(r"(\[\d+(?:\s*,\s*\d+)*\])")

BASE_LEFT_MARGIN = 12
BASE_RIGHT_MARGIN = 12


def parse_markdown_tokens(text: str) -> List[Token]:
    """Parses CommonMark + GFM text into markdown-it-py tokens."""
    normalized = text.replace("\r\n", "\n")
    return _MD.parse(normalized)


def tokenize_citations(text: str) -> List[Tuple[str, str]]:
    """Splits a plain text segment into citation badges and regular text."""
    parts: List[Tuple[str, str]] = []
    pos = 0
    for match in _CITATION_PATTERN.finditer(text):
        if match.start() > pos:
            parts.append(("text", text[pos:match.start()]))
        parts.append(("citation", match.group(1)))
        pos = match.end()
    if pos < len(text):
        parts.append(("text", text[pos:]))
    return parts


def format_table_lines(
    headers: List[str],
    rows: List[List[str]],
) -> Tuple[str, str, List[str]]:
    """Formats table headers and rows into column-aligned monospace lines."""
    col_count = max([len(headers)] + [len(r) for r in rows] + [1])
    padded_headers = headers + [""] * (col_count - len(headers))
    padded_rows = [r + [""] * (col_count - len(r)) for r in rows]

    widths = [len(h) for h in padded_headers]
    for row in padded_rows:
        for idx, cell in enumerate(row):
            widths[idx] = max(widths[idx], len(cell))
    widths = [max(3, w) for w in widths]

    def _fmt_row(cells: List[str]) -> str:
        return " │ ".join(cell.ljust(widths[idx]) for idx, cell in enumerate(cells))

    header_line = _fmt_row(padded_headers)
    sep_line = "─┼─".join("─" * w for w in widths)
    row_lines = [_fmt_row(r) for r in padded_rows]
    return header_line, sep_line, row_lines


def highlight_code(code: str, lang: str = "") -> List[Tuple[str, str]]:
    """Tokenizes code using Pygments and maps tokens to Tkinter tag names."""
    lexer = TextLexer()
    if lang.strip():
        try:
            lexer = get_lexer_by_name(lang.strip())
        except ClassNotFound:
            lexer = TextLexer()

    result: List[Tuple[str, str]] = []
    for ttype, value in lex(code, lexer):
        if ttype in PygToken.Keyword or ttype in PygToken.Name.Builtin:
            tag = "pyg_kw"
        elif ttype in PygToken.String:
            tag = "pyg_str"
        elif ttype in PygToken.Comment:
            tag = "pyg_com"
        elif ttype in PygToken.Number:
            tag = "pyg_num"
        elif ttype in PygToken.Name.Function or ttype in PygToken.Name.Class:
            tag = "pyg_fn"
        elif ttype in PygToken.Operator:
            tag = "pyg_op"
        else:
            tag = "pyg_plain"
        result.append((tag, value))
    return result


def _list_tag_for_depth(depth: int) -> str:
    return f"md_list_d{min(max(depth, 0), 4)}"


def configure_markdown_tags(widget: Any, colors: Dict[str, str]) -> None:
    """Configures aligned CommonMark/GFM, citation, and Pygments tags on tk.Text."""
    text_fg = colors.get("text", "#171323")
    muted_fg = colors.get("muted", "#6B6478")
    primary = colors.get("primary", "#7C3AED")
    primary_dark = colors.get("primary_dark", "#5B21B6")

    widget.tag_configure(
        "md_body",
        font=("Segoe UI", 10),
        foreground=text_fg,
        lmargin1=BASE_LEFT_MARGIN,
        lmargin2=BASE_LEFT_MARGIN,
        rmargin=BASE_RIGHT_MARGIN,
        spacing3=4,
    )
    widget.tag_configure(
        "md_h1",
        font=("Segoe UI", 14, "bold"),
        foreground=text_fg,
        lmargin1=BASE_LEFT_MARGIN,
        lmargin2=BASE_LEFT_MARGIN,
        rmargin=BASE_RIGHT_MARGIN,
        spacing1=10,
        spacing3=4,
    )
    widget.tag_configure(
        "md_h2",
        font=("Segoe UI", 13, "bold"),
        foreground=text_fg,
        lmargin1=BASE_LEFT_MARGIN,
        lmargin2=BASE_LEFT_MARGIN,
        rmargin=BASE_RIGHT_MARGIN,
        spacing1=8,
        spacing3=4,
    )
    widget.tag_configure(
        "md_h3",
        font=("Segoe UI", 11, "bold"),
        foreground=primary_dark,
        lmargin1=BASE_LEFT_MARGIN,
        lmargin2=BASE_LEFT_MARGIN,
        rmargin=BASE_RIGHT_MARGIN,
        spacing1=6,
        spacing3=3,
    )
    widget.tag_configure(
        "md_h4",
        font=("Segoe UI", 10, "bold"),
        foreground=primary_dark,
        lmargin1=BASE_LEFT_MARGIN,
        lmargin2=BASE_LEFT_MARGIN,
        rmargin=BASE_RIGHT_MARGIN,
        spacing1=4,
        spacing3=2,
    )
    widget.tag_configure("md_bold", font=("Segoe UI", 10, "bold"))
    widget.tag_configure("md_italic", font=("Segoe UI", 10, "italic"))
    widget.tag_configure("md_bold_italic", font=("Segoe UI", 10, "bold italic"))
    widget.tag_configure("md_strike", overstrike=True, foreground=muted_fg)
    widget.tag_configure("md_link", foreground=primary, underline=True)
    widget.tag_configure(
        "md_inline_code",
        font=("Consolas", 9),
        foreground=primary_dark,
        background="#F3EEFF",
    )
    widget.tag_configure(
        "md_blockquote",
        font=("Segoe UI", 10, "italic"),
        foreground=muted_fg,
        background="#FAF8FF",
        lmargin1=BASE_LEFT_MARGIN + 8,
        lmargin2=BASE_LEFT_MARGIN + 22,
        rmargin=BASE_RIGHT_MARGIN,
        spacing1=3,
        spacing3=4,
    )
    widget.tag_configure(
        "md_code_header",
        font=("Segoe UI", 8, "bold"),
        foreground=muted_fg,
        background="#EFEBF9",
        lmargin1=BASE_LEFT_MARGIN + 6,
        lmargin2=BASE_LEFT_MARGIN + 6,
        rmargin=BASE_RIGHT_MARGIN,
        spacing1=4,
    )
    widget.tag_configure(
        "md_code_block",
        font=("Consolas", 9),
        foreground="#1E1B2E",
        background="#F5F3FA",
        lmargin1=BASE_LEFT_MARGIN + 6,
        lmargin2=BASE_LEFT_MARGIN + 6,
        rmargin=BASE_RIGHT_MARGIN,
        spacing3=6,
    )
    widget.tag_configure("pyg_plain", foreground="#1E1B2E")
    widget.tag_configure("pyg_kw", foreground="#7C3AED", font=("Consolas", 9, "bold"))
    widget.tag_configure("pyg_str", foreground="#15803D")
    widget.tag_configure("pyg_com", foreground="#6B7280", font=("Consolas", 9, "italic"))
    widget.tag_configure("pyg_num", foreground="#B45309")
    widget.tag_configure("pyg_fn", foreground="#1D4ED8")
    widget.tag_configure("pyg_op", foreground="#9D174D")

    for depth in range(5):
        left = BASE_LEFT_MARGIN + 4 + depth * 18
        widget.tag_configure(
            _list_tag_for_depth(depth),
            font=("Segoe UI", 10),
            foreground=text_fg,
            lmargin1=left,
            lmargin2=left + 18,
            rmargin=BASE_RIGHT_MARGIN,
            spacing3=3,
        )

    widget.tag_configure(
        "md_table_header",
        font=("Consolas", 9, "bold"),
        foreground=text_fg,
        background="#F3EEFF",
        lmargin1=BASE_LEFT_MARGIN + 2,
        lmargin2=BASE_LEFT_MARGIN + 2,
        rmargin=BASE_RIGHT_MARGIN,
        spacing1=4,
    )
    widget.tag_configure(
        "md_table_sep",
        font=("Consolas", 9),
        foreground=muted_fg,
        background="#F8F5FF",
        lmargin1=BASE_LEFT_MARGIN + 2,
        lmargin2=BASE_LEFT_MARGIN + 2,
        rmargin=BASE_RIGHT_MARGIN,
    )
    widget.tag_configure(
        "md_table_row",
        font=("Consolas", 9),
        foreground=text_fg,
        background="#FAF8FF",
        lmargin1=BASE_LEFT_MARGIN + 2,
        lmargin2=BASE_LEFT_MARGIN + 2,
        rmargin=BASE_RIGHT_MARGIN,
        spacing3=2,
    )
    widget.tag_configure(
        "md_citation",
        font=("Segoe UI", 8, "bold"),
        foreground="#FFFFFF",
        background=primary,
    )
    widget.tag_configure(
        "md_hr",
        font=("Segoe UI", 6),
        foreground=muted_fg,
        lmargin1=BASE_LEFT_MARGIN,
        lmargin2=BASE_LEFT_MARGIN,
        rmargin=BASE_RIGHT_MARGIN,
        spacing1=4,
        spacing3=4,
    )


def _insert_inline_tokens(
    widget: Any,
    index: str,
    children: Optional[List[Token]],
    base_tags: Tuple[str, ...],
) -> None:
    if not children:
        return
    bold = False
    italic = False
    strike = False
    link = False

    for child in children:
        ctype = child.type
        if ctype == "strong_open":
            bold = True
        elif ctype == "strong_close":
            bold = False
        elif ctype == "em_open":
            italic = True
        elif ctype == "em_close":
            italic = False
        elif ctype == "s_open":
            strike = True
        elif ctype == "s_close":
            strike = False
        elif ctype == "link_open":
            link = True
        elif ctype == "link_close":
            link = False
        elif ctype == "softbreak":
            widget.insert(index, " ", base_tags)
        elif ctype == "hardbreak":
            widget.insert(index, "\n", base_tags)
        elif ctype == "code_inline":
            widget.insert(index, child.content, base_tags + ("md_inline_code",))
        elif ctype == "text":
            style_tags = list(base_tags)
            if bold and italic:
                style_tags.append("md_bold_italic")
            elif bold:
                style_tags.append("md_bold")
            elif italic:
                style_tags.append("md_italic")
            if strike:
                style_tags.append("md_strike")
            if link:
                style_tags.append("md_link")
            tag_tuple = tuple(style_tags)

            prev_was_citation = False
            for kind, value in tokenize_citations(child.content):
                if kind == "citation":
                    if prev_was_citation:
                        widget.insert(index, " ", tag_tuple)
                    widget.insert(index, value, tag_tuple + ("md_citation",))
                    prev_was_citation = True
                else:
                    widget.insert(index, value, tag_tuple)
                    prev_was_citation = False


def _extract_table(tokens: List[Token], start_idx: int) -> Tuple[List[str], List[List[str]], int]:
    """Consumes tokens from `table_open` to `table_close` and extracts cell text."""
    headers: List[str] = []
    rows: List[List[str]] = []
    in_head = False
    current_row: List[str] = []
    idx = start_idx + 1

    while idx < len(tokens):
        tok = tokens[idx]
        if tok.type == "table_close":
            return headers, rows, idx
        if tok.type == "thead_open":
            in_head = True
        elif tok.type == "thead_close":
            in_head = False
        elif tok.type == "tr_open":
            current_row = []
        elif tok.type == "tr_close":
            if in_head and not headers:
                headers = current_row
            else:
                rows.append(current_row)
        elif tok.type == "inline":
            current_row.append(tok.content.strip())
        idx += 1

    return headers, rows, idx


def insert_markdown(widget: Any, markdown_text: str, index: str = "end") -> None:
    """Renders CommonMark/GFM Markdown into a tk.Text widget with aligned styles."""
    tokens = parse_markdown_tokens(markdown_text)
    heading_tag: Optional[str] = None
    blockquote_depth = 0
    list_stack: List[Tuple[str, int]] = []
    pending_list_prefix: Optional[str] = None

    idx = 0
    while idx < len(tokens):
        tok = tokens[idx]
        ttype = tok.type

        if ttype == "heading_open":
            level = tok.tag if tok.tag in ("h1", "h2", "h3", "h4") else "h3"
            heading_tag = f"md_{level}"
        elif ttype == "heading_close":
            widget.insert(index, "\n", (heading_tag or "md_h3",))
            heading_tag = None
        elif ttype == "blockquote_open":
            blockquote_depth += 1
        elif ttype == "blockquote_close":
            blockquote_depth = max(0, blockquote_depth - 1)
        elif ttype == "bullet_list_open":
            list_stack.append(("ul", 0))
        elif ttype == "bullet_list_close":
            if list_stack:
                list_stack.pop()
        elif ttype == "ordered_list_open":
            start_num = int(tok.attrGet("start") or 1)
            list_stack.append(("ol", start_num))
        elif ttype == "ordered_list_close":
            if list_stack:
                list_stack.pop()
        elif ttype == "list_item_open":
            if list_stack:
                kind, count = list_stack[-1]
                depth = len(list_stack) - 1
                if kind == "ul":
                    glyph = ("•", "◦", "▪")[depth % 3]
                    pending_list_prefix = f"{glyph}  "
                else:
                    pending_list_prefix = f"{count}. "
                    list_stack[-1] = ("ol", count + 1)
        elif ttype == "paragraph_close":
            if list_stack:
                end_tag = _list_tag_for_depth(len(list_stack) - 1)
            elif blockquote_depth > 0:
                end_tag = "md_blockquote"
            else:
                end_tag = "md_body"
            widget.insert(index, "\n", (end_tag,))
        elif ttype == "hr":
            widget.insert(index, "─" * 52 + "\n", ("md_hr",))
        elif ttype in ("fence", "code_block"):
            lang = tok.info.strip() if getattr(tok, "info", "") else ""
            code = tok.content.rstrip("\n")
            if lang:
                widget.insert(index, f" {lang.upper()} \n", ("md_code_header",))
            for pyg_tag, chunk in highlight_code(code, lang):
                widget.insert(index, chunk, ("md_code_block", pyg_tag))
            widget.insert(index, "\n", ("md_code_block",))
        elif ttype == "table_open":
            headers, rows, idx = _extract_table(tokens, idx)
            header_line, sep_line, row_lines = format_table_lines(headers, rows)
            widget.insert(index, header_line + "\n", ("md_table_header",))
            widget.insert(index, sep_line + "\n", ("md_table_sep",))
            for r_line in row_lines:
                widget.insert(index, r_line + "\n", ("md_table_row",))
            widget.insert(index, "\n", ("md_body",))
        elif ttype == "inline":
            if heading_tag:
                _insert_inline_tokens(widget, index, tok.children, (heading_tag,))
            elif list_stack:
                depth_tag = _list_tag_for_depth(len(list_stack) - 1)
                if pending_list_prefix is not None:
                    widget.insert(index, pending_list_prefix, (depth_tag, "md_bold"))
                    pending_list_prefix = None
                _insert_inline_tokens(widget, index, tok.children, (depth_tag,))
            elif blockquote_depth > 0:
                widget.insert(index, "▎ ", ("md_blockquote", "md_bold"))
                _insert_inline_tokens(widget, index, tok.children, ("md_blockquote",))
            else:
                _insert_inline_tokens(widget, index, tok.children, ("md_body",))

        idx += 1
