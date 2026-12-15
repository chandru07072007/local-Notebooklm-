"""AI Studio helpers and Markdown note generators (Study Guide, Briefing, FAQ) with PDF export."""
import html
import os
import re
import uuid
from pathlib import Path
import requests
from typing import Any, Callable, Dict, List, Optional, Tuple
from local_notebook import config as app_config
from local_notebook.config import OLLAMA_TIMEOUT, SLIDES_DIR
from local_notebook.models import Chunk, Source, StudioNote
from local_notebook.ui_markdown import parse_markdown_tokens


def safe_export_path(directory: Path, title: str, item_id: str, suffix: str) -> Path:
    """Builds a clean filesystem export path for Slide Decks and Studio Notes."""
    directory.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^A-Za-z0-9_-]+", "_", title).strip("_")[:48] or "export"
    ext = suffix if suffix.startswith(".") else f".{suffix}"
    return directory / f"{safe_name}_{item_id or os.urandom(2).hex()}{ext}"


def register_pdf_fonts() -> Tuple[str, str]:
    """Registers clean TrueType UI fonts for PDF export when available, falling back to Helvetica."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    if "AppUIRegular" in pdfmetrics.getRegisteredFontNames():
        return ("AppUIRegular", "AppUIBold")

    candidates = [
        (Path("C:/Windows/Fonts/segoeui.ttf"), Path("C:/Windows/Fonts/segoeuib.ttf")),
        (Path("C:/Windows/Fonts/arial.ttf"), Path("C:/Windows/Fonts/arialbd.ttf")),
    ]
    for reg_path, bold_path in candidates:
        if reg_path.exists() and bold_path.exists():
            try:
                pdfmetrics.registerFont(TTFont("AppUIRegular", str(reg_path)))
                pdfmetrics.registerFont(TTFont("AppUIBold", str(bold_path)))
                return ("AppUIRegular", "AppUIBold")
            except Exception:
                pass
    return ("Helvetica", "Helvetica-Bold")


def collect_grounded_excerpts(
    sources: List[Source],
    chunks: List[Chunk],
    max_chars: int = 7200,
) -> List[Tuple[str, Optional[int], str]]:
    """Collects evenly distributed (source_title, page_number, text) passages from notebook content."""
    source_map = {s.id: s for s in sources}
    passages: List[Tuple[str, Optional[int], str]] = []

    if chunks:
        step = max(1, len(chunks) // 14)
        sampled = chunks[::step][:14]
        for chunk in sampled:
            src = source_map.get(chunk.source_id)
            title = src.title if src else "Document"
            passages.append((title, chunk.page_number, chunk.text.strip()))
    else:
        for src in sources:
            if src.raw_text:
                passages.append((src.title, None, src.raw_text[:1500].strip()))

    budgeted: List[Tuple[str, Optional[int], str]] = []
    used = 0
    for title, page, text in passages:
        if not text:
            continue
        remaining = max_chars - used
        if remaining <= 120:
            break
        snippet = text[: min(len(text), remaining)]
        budgeted.append((title, page, snippet))
        used += len(snippet) + len(title) + 24
    return budgeted


def post_local_ollama_chat(
    messages: List[Dict[str, str]],
    timeout: Optional[float] = None,
    response_format: Optional[str] = None,
) -> str:
    """Posts a non-streaming completion request to the configured local Ollama endpoint."""
    payload: Dict[str, Any] = {
        "model": app_config.get_local_model(),
        "messages": messages,
        "stream": False,
    }
    if response_format:
        payload["format"] = response_format
    try:
        resp = requests.post(
            f"{app_config.get_ollama_base_url()}/api/chat",
            json=payload,
            timeout=timeout or OLLAMA_TIMEOUT,
        )
        if resp.status_code == 200:
            data = resp.json()
            msg = data.get("message") or {}
            content = msg.get("content") or data.get("response", "")
            return content.strip()
    except Exception:
        pass
    return ""


class StudioNoteGenerator:
    """Generates Markdown Study Guides, Executive Briefings, and FAQs from notebook sources."""

    _KIND_META = {
        "study_guide": (
            "Study Guide",
            "Create a comprehensive Markdown Study Guide with these sections:\n"
            "## Study Guide Overview\n"
            "## Core Concepts\n(bulleted explanations with [Source Title] attribution)\n"
            "## Key Terms Glossary\n(a Markdown table with | Term | Definition |)\n"
            "## Review Questions\n(4-5 self-test questions followed by concise answer key points)",
        ),
        "briefing": (
            "Executive Briefing",
            "Create a crisp Markdown Executive Briefing with these sections:\n"
            "## Executive Summary\n"
            "## Key Insights & Findings\n(bulleted highlights grounded in the sources)\n"
            "## Practical Implications & Takeaways\n"
            "## Source Coverage",
        ),
        "faq": (
            "FAQ",
            "Create a Markdown Frequently Asked Questions document with 5-6 focused Q&A sections "
            "grounded strictly in the provided passages, using `### Q: ...` headings.",
        ),
    }

    def generate_note(
        self,
        notebook_id: str,
        notebook_title: str,
        sources: List[Source],
        chunks: List[Chunk],
        kind: str = "study_guide",
        on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> StudioNote:
        """Generates and returns a grounded StudioNote (with offline extractive fallback)."""
        if kind not in self._KIND_META:
            kind = "study_guide"
        if not sources and not chunks:
            raise ValueError("Add at least one source to generate a Studio note.")

        label, template_instructions = self._KIND_META[kind]
        if on_progress:
            on_progress({"stage": "preparing", "detail": f"Gathering passages for {label}..."})

        excerpts = collect_grounded_excerpts(sources, chunks)
        context_block = "\n\n".join(
            f"[{title}{f', p.{page}' if page else ''}]\n{text}"
            for title, page, text in excerpts
        )

        if on_progress:
            on_progress({
                "stage": "generating",
                "detail": f"Generating {label} with {app_config.get_local_model()}...",
            })

        messages = [
            {
                "role": "system",
                "content": (
                    "You are Local Notebook Studio, writing strictly grounded study and briefing materials "
                    "based ONLY on the provided source passages. Cite source titles cleanly where appropriate. "
                    f"\n\n{template_instructions}"
                ),
            },
            {
                "role": "user",
                "content": f"Notebook: {notebook_title}\n\nSources:\n{context_block}\n\nGenerate the {label} in Markdown.",
            },
        ]
        markdown = post_local_ollama_chat(messages)
        if not markdown:
            markdown = self._fallback_markdown(notebook_title, label, kind, sources, excerpts)

        if on_progress:
            on_progress({"stage": "done", "detail": f"{label} ready"})

        return StudioNote(
            id=str(uuid.uuid4())[:8],
            notebook_id=notebook_id,
            kind=kind,  # type: ignore[arg-type]
            title=f"{notebook_title} — {label}",
            content_markdown=markdown,
        )

    @staticmethod
    def _fallback_markdown(
        notebook_title: str,
        label: str,
        kind: str,
        sources: List[Source],
        excerpts: List[Tuple[str, Optional[int], str]],
    ) -> str:
        """Extractive Markdown fallback when Ollama is offline."""
        sentences: List[Tuple[str, str]] = []
        for title, _page, text in excerpts:
            for sent in re.split(r"(?<=[.!?])\s+", text.replace("\n", " ")):
                cleaned = sent.strip().lstrip("#*- ").strip()
                if len(cleaned) > 35:
                    sentences.append((title, cleaned))

        source_names = ", ".join(s.title for s in sources) or "Notebook Sources"
        lines = [f"# {notebook_title}: {label}", "", f"*Grounded across: {source_names}*", ""]

        if kind == "briefing":
            lines.extend(["## Executive Summary", ""])
            lines.append(sentences[0][1] if sentences else f"Overview of {notebook_title}.")
            lines.extend(["", "## Key Insights & Findings", ""])
            for title, sent in sentences[1:6]:
                lines.append(f"- {sent} *([{title}]) *")
            lines.extend(["", "## Practical Takeaways", ""])
            for src in sources[:4]:
                lines.append(f"- Reviewed **{src.title}** ({src.source_type.upper()}, {src.char_count:,} chars).")
        elif kind == "faq":
            lines.extend(["## Frequently Asked Questions", ""])
            for idx, (title, sent) in enumerate(sentences[:5], start=1):
                lines.append(f"### Q{idx}: What does {title} explain about point #{idx}?")
                lines.append(f"{sent} *(Source: {title})*")
                lines.append("")
        else:
            lines.extend(["## Study Guide Overview", ""])
            lines.append(sentences[0][1] if sentences else f"Structured study notes for {notebook_title}.")
            lines.extend(["", "## Core Concepts", ""])
            for title, sent in sentences[:6]:
                lines.append(f"- {sent} *(Source: {title})*")
            lines.extend(["", "## Sources Included", "", "| Source | Type | Size |", "|---|---|---|"])
            for src in sources:
                lines.append(f"| {src.title} | {src.source_type.upper()} | {src.char_count:,} chars |")
            lines.extend([
                "",
                "## Review Questions",
                "",
                f"1. Summarize the central ideas covered across {source_names}.",
                "2. How do the mechanisms or principles in the highlighted passages connect together?",
                "3. Which practical limitations or trade-offs are noted in the material?",
            ])

        return "\n".join(lines).strip()

    def export_pdf(self, note: StudioNote, output_path: Optional[Path] = None) -> Path:
        """Exports a Study Guide, Executive Briefing, or FAQ cleanly to formatted PDF."""
        from reportlab.lib import colors as rl_colors
        from reportlab.lib.pagesizes import letter
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

        target = Path(output_path) if output_path else safe_export_path(SLIDES_DIR, note.title, note.id, ".pdf")
        target.parent.mkdir(parents=True, exist_ok=True)

        font_reg, font_bold = register_pdf_fonts()
        styles = getSampleStyleSheet()
        body_style = ParagraphStyle(
            "StudioBody",
            parent=styles["Normal"],
            fontName=font_reg,
            fontSize=10.5,
            leading=15,
            textColor=rl_colors.HexColor("#171323"),
            spaceAfter=6,
        )
        h1_style = ParagraphStyle(
            "StudioH1",
            parent=styles["Heading1"],
            fontName=font_bold,
            fontSize=18,
            leading=23,
            textColor=rl_colors.HexColor("#1A1429"),
            spaceBefore=6,
            spaceAfter=8,
        )
        h2_style = ParagraphStyle(
            "StudioH2",
            parent=styles["Heading2"],
            fontName=font_bold,
            fontSize=13.5,
            leading=18,
            textColor=rl_colors.HexColor("#5B21B6"),
            spaceBefore=12,
            spaceAfter=5,
        )
        h3_style = ParagraphStyle(
            "StudioH3",
            parent=styles["Heading3"],
            fontName=font_bold,
            fontSize=11.5,
            leading=15,
            textColor=rl_colors.HexColor("#1F2937"),
            spaceBefore=8,
            spaceAfter=4,
        )
        quote_style = ParagraphStyle(
            "StudioQuote",
            parent=body_style,
            leftIndent=14,
            textColor=rl_colors.HexColor("#4B5563"),
            backColor=rl_colors.HexColor("#F5F3FF"),
        )
        code_style = ParagraphStyle(
            "StudioCode",
            fontName="Courier",
            fontSize=9,
            leading=12.5,
            leftIndent=10,
            textColor=rl_colors.HexColor("#1F2937"),
            backColor=rl_colors.HexColor("#F3F4F6"),
            spaceAfter=8,
        )

        story: List[Any] = [
            Paragraph(html.escape(note.title), h1_style),
            Paragraph(
                f"<font color='#6B7280' size='8'>LOCAL NOTEBOOK STUDIO  •  {html.escape(note.kind.replace('_', ' ').upper())}</font>",
                body_style,
            ),
            Spacer(1, 8),
        ]

        tokens = parse_markdown_tokens(note.content_markdown or "")
        i = 0
        heading_level = 2
        in_blockquote = False
        list_depth = 0

        def _render_inline_rich(children: Optional[List[Any]]) -> str:
            if not children:
                return ""
            chunks: List[str] = []
            bold = False
            italic = False
            for ch in children:
                t = ch.type
                if t == "strong_open":
                    bold = True
                    chunks.append("<b>")
                elif t == "strong_close":
                    bold = False
                    chunks.append("</b>")
                elif t == "em_open":
                    italic = True
                    chunks.append("<i>")
                elif t == "em_close":
                    italic = False
                    chunks.append("</i>")
                elif t == "code_inline":
                    chunks.append(f"<font name='Courier' backColor='#F3F4F6'>{html.escape(ch.content)}</font>")
                elif t in ("softbreak", "hardbreak"):
                    chunks.append(" ")
                elif t == "text":
                    chunks.append(html.escape(ch.content))
            if bold:
                chunks.append("</b>")
            if italic:
                chunks.append("</i>")
            return "".join(chunks)

        while i < len(tokens):
            tok = tokens[i]
            t = tok.type
            if t == "heading_open":
                heading_level = int(tok.tag[1]) if len(tok.tag) == 2 and tok.tag[1].isdigit() else 2
            elif t == "blockquote_open":
                in_blockquote = True
            elif t == "blockquote_close":
                in_blockquote = False
            elif t in ("bullet_list_open", "ordered_list_open"):
                list_depth += 1
            elif t in ("bullet_list_close", "ordered_list_close"):
                list_depth = max(0, list_depth - 1)
            elif t == "inline":
                rich_txt = _render_inline_rich(tok.children) or html.escape(tok.content)
                if i > 0 and tokens[i - 1].type == "heading_open":
                    st = h1_style if heading_level == 1 else (h2_style if heading_level == 2 else h3_style)
                    story.append(Paragraph(rich_txt, st))
                elif in_blockquote:
                    story.append(Paragraph(rich_txt, quote_style))
                elif list_depth > 0:
                    bullet_st = ParagraphStyle(
                        "StudioBullet",
                        parent=body_style,
                        leftIndent=14 * list_depth,
                        bulletIndent=6 * list_depth,
                    )
                    story.append(Paragraph(f"•  {rich_txt}", bullet_st))
                else:
                    story.append(Paragraph(rich_txt, body_style))
            elif t in ("fence", "code_block"):
                code_html = html.escape(tok.content.rstrip()).replace("\n", "<br/>")
                story.append(Paragraph(code_html, code_style))
            elif t == "table_open":
                table_rows: List[List[Any]] = []
                cur_row: List[Any] = []
                j = i + 1
                while j < len(tokens) and tokens[j].type != "table_close":
                    ct = tokens[j].type
                    if ct == "tr_open":
                        cur_row = []
                    elif ct == "tr_close":
                        if cur_row:
                            table_rows.append(cur_row)
                    elif ct == "inline":
                        cur_row.append(Paragraph(_render_inline_rich(tokens[j].children) or html.escape(tokens[j].content), body_style))
                    j += 1
                if table_rows:
                    tbl = Table(table_rows, hAlign="LEFT")
                    tbl.setStyle(TableStyle([
                        ("BACKGROUND", (0, 0), (-1, 0), rl_colors.HexColor("#EDE9FE")),
                        ("TEXTCOLOR", (0, 0), (-1, 0), rl_colors.HexColor("#5B21B6")),
                        ("FONTNAME", (0, 0), (-1, 0), font_bold),
                        ("GRID", (0, 0), (-1, -1), 0.6, rl_colors.HexColor("#E6E0F0")),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("LEFTPADDING", (0, 0), (-1, -1), 8),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                        ("TOPPADDING", (0, 0), (-1, -1), 6),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                    ]))
                    story.append(tbl)
                    story.append(Spacer(1, 8))
                i = j
            elif t == "hr":
                story.append(Spacer(1, 8))
            i += 1

        doc = SimpleDocTemplate(
            str(target),
            pagesize=letter,
            leftMargin=52,
            rightMargin=52,
            topMargin=52,
            bottomMargin=52,
            title=note.title,
        )
        doc.build(story)
        return target
