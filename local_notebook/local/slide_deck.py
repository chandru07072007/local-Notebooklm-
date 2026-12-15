"""AI Slide Deck Generator: Storyboarding, Diagrams/Icons, Locked Brand Masters, and 6-Word Editing."""
import html
import json
import os
import re
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from local_notebook import config as app_config
from local_notebook.config import SLIDES_DIR
from local_notebook.local.brand_themes import BrandTheme, ICON_KEYS, get_brand_theme
from local_notebook.local.studio import (
    collect_grounded_excerpts,
    post_local_ollama_chat,
    register_pdf_fonts,
    safe_export_path,
)
from local_notebook.models import (
    Chunk,
    DiagramEdge,
    DiagramNode,
    SlideDeck,
    SlideDiagram,
    SlideItem,
    Source,
    StoryboardAngle,
)

_FILLER_WORDS = {
    "a", "an", "the", "that", "which", "who", "whom", "whose",
    "basically", "actually", "essentially", "typically", "generally",
    "very", "really", "quite", "simply", "just", "currently",
    "in", "order", "to", "furthermore", "additionally", "moreover",
}


def _extract_json_payload(raw: str) -> Any:
    """Safely extracts JSON from raw or markdown-fenced LLM output."""
    cleaned = (raw or "").strip()
    if not cleaned:
        return None
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        return json.loads(cleaned)
    except ValueError:
        pass
    match = re.search(r"(\{[\s\S]*\}|\[[\s\S]*\])", cleaned)
    if match:
        try:
            return json.loads(match.group(1))
        except ValueError:
            return None
    return None


def _condense_text_words(text: str, max_words: int = 6) -> str:
    """Deterministic bullet condenser keeping strong nouns/verbs within max_words."""
    cleaned = re.sub(r"\s+", " ", text.strip().rstrip("."))
    words = cleaned.split()
    if len(words) <= max_words:
        return cleaned

    filtered = [w for w in words if w.lower().strip(",.;:!?") not in _FILLER_WORDS]
    chosen = filtered if len(filtered) >= max(3, max_words // 2) else words
    trimmed = " ".join(chosen[:max_words]).rstrip(",;:-")
    return trimmed


def deck_word_stats(deck: SlideDeck) -> Dict[str, int]:
    """Counts total on-slide bullet words and average words per bullet."""
    total_bullets = sum(len(s.bullets) for s in deck.slides)
    total_words = sum(len(b.split()) for s in deck.slides for b in s.bullets)
    return {
        "slides": len(deck.slides),
        "bullets": total_bullets,
        "words": total_words,
        "avg_per_bullet": round(total_words / total_bullets) if total_bullets else 0,
    }


def _svg_icon(icon_key: str, color: str, size: int = 18) -> str:
    """Returns crisp inline SVG markup for semantic vector slide/node icons."""
    key = icon_key if icon_key in ICON_KEYS else "spark"
    paths = {
        "spark": "<path d='M12 2l2.4 6.6L21 11l-6.6 2.4L12 20l-2.4-6.6L3 11l6.6-2.4z'/>",
        "flow": "<rect x='2' y='4' width='6' height='5' rx='1'/><rect x='16' y='15' width='6' height='5' rx='1'/><path d='M8 6.5h4a2 2 0 0 1 2 2v7h2'/>",
        "layers": "<polygon points='12 2 2 7 12 12 22 7 12 2'/><polyline points='2 12 12 17 22 12'/><polyline points='2 17 12 22 22 17'/>",
        "cpu": "<rect x='5' y='5' width='14' height='14' rx='2'/><rect x='9' y='9' width='6' height='6'/><path d='M9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3'/>",
        "database": "<ellipse cx='12' cy='5' rx='8' ry='3'/><path d='M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5'/><path d='M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3'/>",
        "shield": "<path d='M12 2l8 4v6c0 5.2-3.4 9.7-8 11-4.6-1.3-8-5.8-8-11V6l8-4z'/>",
        "search": "<circle cx='11' cy='11' r='7'/><path d='M21 21l-4.3-4.3'/>",
        "chart": "<path d='M3 3v18h18'/><rect x='7' y='10' width='3' height='7'/><rect x='12' y='6' width='3' height='11'/><rect x='17' y='12' width='3' height='5'/>",
    }
    return (
        f"<svg width='{size}' height='{size}' viewBox='0 0 24 24' fill='none' "
        f"stroke='{html.escape(color)}' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'>"
        f"{paths[key]}</svg>"
    )


class SlideDeckGenerator:
    """Generates critiqued storyboards, structured slide decks with diagrams, and themed exports."""

    def __init__(self, slides_dir: Optional[Path] = None) -> None:
        self.slides_dir = slides_dir or SLIDES_DIR
        self.slides_dir.mkdir(parents=True, exist_ok=True)

    # 1. Storyboarding: 3 Narrative Angles + Critique
    def generate_storyboards(
        self,
        notebook_id: str,
        notebook_title: str,
        sources: List[Source],
        chunks: List[Chunk],
        topic: str = "",
        on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> List[StoryboardAngle]:
        """Generates and critiques 3 distinct narrative angles before building slides."""
        if not sources and not chunks:
            raise ValueError("Add at least one source before storyboarding.")

        if on_progress:
            on_progress({"stage": "storyboarding", "detail": "Brainstorming & critiquing 3 narrative angles..."})

        excerpts = collect_grounded_excerpts(sources, chunks, max_chars=5200)
        context_block = "\n\n".join(
            f"[Source: {title}]\n{text}" for title, _page, text in excerpts
        )
        focus_line = f"Focus Topic: {topic.strip()}\n" if topic.strip() else ""

        system_prompt = (
            "You are a strategic presentation coach helping storyboard a deck BEFORE drafting slides. "
            "Propose exactly 3 distinct narrative angles grounded in the sources and critique each one. "
            "Respond with VALID JSON ONLY matching:\n"
            "{\n"
            '  "angles": [\n'
            "    {\n"
            '      "id": "angle_1",\n'
            '      "title": "Short narrative name",\n'
            '      "audience": "Target listener profile",\n'
            '      "hook": "1-sentence thesis opening",\n'
            '      "arc": ["Beat 1", "Beat 2", "Beat 3", "Beat 4"],\n'
            '      "strength": "Why this narrative works best",\n'
            '      "risk": "Potential weakness or gap",\n'
            '      "recommended": true\n'
            "    }\n"
            "  ]\n"
            "}\n"
            "Mark strictly ONE of the 3 angles as recommended: true."
        )
        user_prompt = f"Notebook: {notebook_title}\n{focus_line}\nSource Material:\n{context_block}"

        raw = post_local_ollama_chat(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            response_format="json",
        )
        angles = self._parse_storyboard_json(raw)
        if not angles:
            angles = self._fallback_storyboards(notebook_title, sources, topic.strip())

        if on_progress:
            on_progress({"stage": "done", "detail": f"Generated {len(angles)} critiqued narrative angles"})
        return angles

    @staticmethod
    def _parse_storyboard_json(raw: str) -> List[StoryboardAngle]:
        data = _extract_json_payload(raw)
        raw_list = data.get("angles") if isinstance(data, dict) else data
        if not isinstance(raw_list, list) or not raw_list:
            return []

        angles: List[StoryboardAngle] = []
        for idx, entry in enumerate(raw_list[:3], start=1):
            if not isinstance(entry, dict):
                continue
            arc = [str(a).strip() for a in (entry.get("arc") or []) if str(a).strip()][:5]
            angles.append(
                StoryboardAngle(
                    id=str(entry.get("id") or f"angle_{idx}"),
                    title=str(entry.get("title") or f"Angle {idx}").strip(),
                    audience=str(entry.get("audience") or "General team").strip(),
                    hook=str(entry.get("hook") or "").strip() or "Grounded insights from notebook sources.",
                    arc=arc or ["Context & Stakes", "Core Mechanism", "Evidence & Flow", "Takeaways"],
                    strength=str(entry.get("strength") or "Clear narrative progression.").strip(),
                    risk=str(entry.get("risk") or "May require deeper technical examples.").strip(),
                    recommended=bool(entry.get("recommended", idx == 1)),
                )
            )
        if angles and not any(a.recommended for a in angles):
            angles[0].recommended = True
        return angles

    @staticmethod
    def _fallback_storyboards(
        notebook_title: str,
        sources: List[Source],
        topic: str,
    ) -> List[StoryboardAngle]:
        subject = topic or notebook_title
        src_hint = sources[0].title if sources else "indexed notes"
        return [
            StoryboardAngle(
                id="executive",
                title="Executive Decision Brief",
                audience="Decision makers & leads",
                hook=f"Distill why {subject} matters and what action to take from {src_hint}.",
                arc=["Bottom-Line Insight", "Core Drivers & Evidence", "Operational Flow", "Recommended Next Steps"],
                strength="High scannability with immediate strategic payoff upfront.",
                risk="Compresses low-level implementation equations into speaker notes.",
                recommended=True,
            ),
            StoryboardAngle(
                id="architecture",
                title="Systems & Flow Deep Dive",
                audience="Engineers & researchers",
                hook=f"Map how {subject} transforms inputs to outcomes step-by-step.",
                arc=["Problem Constraints", "Pipeline Architecture", "Component Trade-offs", "Verification & Metrics"],
                strength="Ideal for technical mechanisms, pipelines, and visual flowcharts.",
                risk="Dense for non-technical stakeholders without clear simplification.",
                recommended=False,
            ),
            StoryboardAngle(
                id="first_principles",
                title="First-Principles Narrative",
                audience="Cross-functional learners",
                hook=f"Build intuition for {subject} from core building blocks up to real impact.",
                arc=["Foundational Concept", "Why Traditional Approaches Fail", "Breakthrough Principle", "Practical Takeaways"],
                strength="Easy to follow even for newcomers to the topic.",
                risk="Takes two extra setup slides before reaching final results.",
                recommended=False,
            ),
        ]

    # 2. Deck Generation (Diagrams + Vector Icons + Concise Bullets + Locked Theme)
    def generate_deck(
        self,
        notebook_id: str,
        notebook_title: str,
        sources: List[Source],
        chunks: List[Chunk],
        slide_count: int = 7,
        topic: str = "",
        angle: Optional[StoryboardAngle] = None,
        theme_id: str = "midnight_plum",
        brand_label: str = "LOCAL NOTEBOOK",
        concise_bullets: bool = True,
        on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> SlideDeck:
        """Generates a structured SlideDeck with diagrams, vector icons, and locked brand tokens."""
        if not sources and not chunks:
            raise ValueError("Add at least one source before generating a Slide Deck.")

        clamped_count = max(4, min(12, int(slide_count)))
        focus_topic = topic.strip()
        theme = get_brand_theme(theme_id, brand_label=brand_label)

        if on_progress:
            on_progress({"stage": "preparing", "detail": "Collecting source passages for Slide Deck..."})

        excerpts = collect_grounded_excerpts(sources, chunks, max_chars=7800)
        context_block = "\n\n".join(
            f"[Source: {title}{f', Page {page}' if page else ''}]\n{text}"
            for title, page, text in excerpts
        )

        if on_progress:
            on_progress({
                "stage": "generating",
                "detail": f"Designing {clamped_count}-slide deck ({theme.name}) with {app_config.get_local_model()}...",
            })

        slides = self._generate_with_ollama(
            notebook_title=notebook_title,
            context_block=context_block,
            slide_count=clamped_count,
            topic=focus_topic,
            angle=angle,
            concise_bullets=concise_bullets,
        )

        if not slides:
            slides = self._build_fallback_slides(
                notebook_title=notebook_title,
                sources=sources,
                excerpts=excerpts,
                slide_count=clamped_count,
                topic=focus_topic,
                angle=angle,
                concise_bullets=concise_bullets,
            )

        if concise_bullets:
            slides = [self._condense_single_slide(s, max_words=6, use_llm=False) for s in slides]

        deck_title = f"{notebook_title}: {focus_topic}" if focus_topic else f"{notebook_title} — Slide Deck"

        if on_progress:
            on_progress({"stage": "done", "detail": f"Generated {len(slides)} slides"})

        return SlideDeck(
            id=str(uuid.uuid4())[:8],
            notebook_id=notebook_id,
            title=deck_title,
            topic=focus_topic,
            theme_id=theme.id,
            brand_label=theme.brand_label,
            angle_title=angle.title if angle else "",
            slides=slides,
        )

    def _generate_with_ollama(
        self,
        notebook_title: str,
        context_block: str,
        slide_count: int,
        topic: str,
        angle: Optional[StoryboardAngle] = None,
        concise_bullets: bool = True,
    ) -> List[SlideItem]:
        topic_line = f"Focus specifically on: {topic}\n" if topic else ""
        angle_line = ""
        if angle:
            angle_line = (
                f"Narrative Angle: {angle.title} (Audience: {angle.audience})\n"
                f"Opening Hook: {angle.hook}\n"
                f"Story Arc Beats: {' -> '.join(angle.arc)}\n"
            )
        bullet_rule = (
            "Each bullet MUST be crisp and scannable at <= 6 words; place fuller explanation into speaker_notes."
            if concise_bullets
            else "Keep each bullet under 14 words and place fuller explanation into speaker_notes."
        )
        icons_csv = ", ".join(ICON_KEYS)
        system_prompt = (
            "You are an executive presentation designer crafting publication-grade slides. "
            "Respond with VALID JSON ONLY matching this exact schema:\n"
            "{\n"
            '  "slides": [\n'
            "    {\n"
            '      "layout": "title" | "agenda" | "content" | "comparison" | "diagram" | "stat" | "takeaways",\n'
            '      "title": "Short punchy slide title without trailing period (max 7 words)",\n'
            '      "subtitle": "Optional crisp subtitle",\n'
            f'      "icon": "One of: {icons_csv}",\n'
            '      "bullets": ["Crisp bullet", "..."],\n'
            '      "key_stat": "Short numeric or hero metric callout for stat slides (e.g. 3x Speed)",\n'
            '      "diagram": {\n'
            '        "kind": "none" | "flowchart" | "timeline",\n'
            '        "title": "Optional diagram header",\n'
            '        "nodes": [{"id": "n1", "label": "Short step", "icon": "flow", "note": "Brief caption"}],\n'
            '        "edges": [{"source": "n1", "target": "n2", "label": ""}]\n'
            '      },\n'
            '      "speaker_notes": "2-3 rich presenter sentences explaining the technical context.",\n'
            '      "citations": ["Exact Source Title"]\n'
            "    }\n"
            "  ]\n"
            "}\n"
            f"Rules:\n1. Produce exactly {slide_count} slides with dark/light sandwich contrast (dark 'title' first, dark 'takeaways' last).\n"
            "2. Vary layouts across middle slides ('agenda', 'stat', 'comparison', 'diagram', 'content')—never repeat plain bullets.\n"
            "3. Never end a slide title with a period.\n"
            f"4. {bullet_rule}\n"
            "5. Set diagram=null or kind='none' on non-diagram slides."
        )
        user_prompt = (
            f"Notebook: {notebook_title}\n{topic_line}{angle_line}"
            f"Target Slides: {slide_count}\n\nSource Material:\n{context_block}"
        )

        raw = post_local_ollama_chat(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            response_format="json",
        )
        if not raw:
            return []
        return self._parse_slides_json(raw)

    @staticmethod
    def _parse_diagram(raw_diag: Any) -> Optional[SlideDiagram]:
        if not isinstance(raw_diag, dict):
            return None
        kind = str(raw_diag.get("kind") or "none").lower().strip()
        if kind not in ("flowchart", "timeline", "comparison"):
            return None
        raw_nodes = raw_diag.get("nodes") or []
        if not isinstance(raw_nodes, list) or len(raw_nodes) < 2:
            return None

        nodes: List[DiagramNode] = []
        valid_ids = set()
        for idx, entry in enumerate(raw_nodes[:5], start=1):
            if not isinstance(entry, dict):
                continue
            nid = str(entry.get("id") or f"n{idx}").strip()
            icon = str(entry.get("icon") or "layers").lower().strip()
            if icon not in ICON_KEYS:
                icon = "layers"
            nodes.append(
                DiagramNode(
                    id=nid,
                    label=str(entry.get("label") or f"Step {idx}").strip()[:40],
                    icon=icon,
                    note=str(entry.get("note") or "").strip()[:70],
                )
            )
            valid_ids.add(nid)

        if len(nodes) < 2:
            return None

        edges: List[DiagramEdge] = []
        for entry in (raw_diag.get("edges") or []):
            if not isinstance(entry, dict):
                continue
            src = str(entry.get("source") or "").strip()
            tgt = str(entry.get("target") or "").strip()
            if src in valid_ids and tgt in valid_ids and src != tgt:
                edges.append(DiagramEdge(source=src, target=tgt, label=str(entry.get("label") or "").strip()))

        if not edges:
            for idx in range(len(nodes) - 1):
                edges.append(DiagramEdge(source=nodes[idx].id, target=nodes[idx + 1].id))

        return SlideDiagram(
            kind=kind,  # type: ignore[arg-type]
            title=str(raw_diag.get("title") or "").strip(),
            nodes=nodes,
            edges=edges,
        )

    @classmethod
    def _parse_slides_json(cls, raw: str) -> List[SlideItem]:
        data = _extract_json_payload(raw)
        raw_list = data.get("slides") if isinstance(data, dict) else data
        if not isinstance(raw_list, list) or not raw_list:
            return []

        allowed_layouts = {"title", "agenda", "content", "comparison", "diagram", "stat", "takeaways"}
        parsed: List[SlideItem] = []
        for idx, entry in enumerate(raw_list, start=1):
            if not isinstance(entry, dict):
                continue
            title = str(entry.get("title") or f"Slide {idx}").strip().rstrip(".")
            layout = str(entry.get("layout") or "content").lower().strip()
            if layout not in allowed_layouts:
                layout = "title" if idx == 1 else ("takeaways" if idx == len(raw_list) else "content")
            icon = str(entry.get("icon") or "spark").lower().strip()
            if icon not in ICON_KEYS:
                icon = ICON_KEYS[(idx - 1) % len(ICON_KEYS)]
            diagram = cls._parse_diagram(entry.get("diagram"))
            if diagram and layout == "content":
                layout = "diagram"
            bullets = [str(b).strip() for b in (entry.get("bullets") or []) if str(b).strip()][:6]
            citations = [str(c).strip() for c in (entry.get("citations") or []) if str(c).strip()][:4]
            parsed.append(
                SlideItem(
                    index=idx,
                    layout=layout,  # type: ignore[arg-type]
                    title=title,
                    subtitle=str(entry.get("subtitle") or "").strip(),
                    bullets=bullets,
                    key_stat=str(entry.get("key_stat") or "").strip(),
                    icon=icon,
                    diagram=diagram,
                    speaker_notes=str(entry.get("speaker_notes") or "").strip(),
                    citations=citations,
                )
            )
        return parsed

    @staticmethod
    def _build_fallback_slides(
        notebook_title: str,
        sources: List[Source],
        excerpts: List[Tuple[str, Optional[int], str]],
        slide_count: int,
        topic: str,
        angle: Optional[StoryboardAngle] = None,
        concise_bullets: bool = True,
    ) -> List[SlideItem]:
        """Builds a structured presentation deterministically with flowchart synthesis."""
        source_titles = [s.title for s in sources] or ["Notebook Sources"]
        hero_sub = angle.hook if angle else f"Grounded Presentation • {len(source_titles)} Source(s)"
        slides: List[SlideItem] = [
            SlideItem(
                index=1,
                layout="title",
                title=topic or notebook_title,
                subtitle=hero_sub,
                bullets=[
                    f"Notebook: {notebook_title}",
                    f"{len(source_titles)} grounded source(s) analyzed",
                ],
                key_stat=angle.title if angle else f"{len(excerpts)} Passages",
                icon="spark",
                speaker_notes=f"Welcome to this presentation on {topic or notebook_title}. {hero_sub}",
                citations=source_titles[:3],
            )
        ]

        sections: List[Tuple[str, List[str], str]] = []
        for src_title, _page, text in excerpts:
            lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
            heading = ""
            body_sentences: List[str] = []
            for ln in lines:
                if ln.startswith("#") and not heading:
                    heading = ln.lstrip("# ").strip()
                else:
                    clean_ln = re.sub(r"^[-*•\d.]+\s+", "", ln).strip()
                    if len(clean_ln) > 20:
                        body_sentences.append(clean_ln[:140])
            if not body_sentences:
                for sent in re.split(r"(?<=[.!?])\s+", text.replace("\n", " ")):
                    s = sent.strip()
                    if len(s) > 25:
                        body_sentences.append(s[:140])
            if body_sentences:
                sections.append((heading or f"Insights: {src_title}", body_sentences[:4], src_title))

        content_target = max(1, slide_count - 3)
        agenda_bullets = (
            list(angle.arc[:5])
            if angle and angle.arc
            else ([sec[0] for sec in sections[:content_target]] or ["Core Concepts", "Architecture Flow", "Key Takeaways"])
        )
        slides.append(
            SlideItem(
                index=2,
                layout="agenda",
                title="Deck Overview & Agenda",
                subtitle=angle.audience if angle and angle.audience else "Structured walkthrough",
                bullets=agenda_bullets[:5],
                icon="layers",
                speaker_notes="Here is our storyboard agenda covering the central ideas from the sources.",
                citations=source_titles[:3],
            )
        )

        # Build middle slides with genuine layout diversity: stat / diagram / comparison / 2x2 cards
        diagram_slot = 1 if content_target >= 2 else 0
        for offset in range(content_target):
            idx = len(slides) + 1
            if offset < len(sections):
                sec_title, raw_bullets, src_title = sections[offset]
            else:
                sec_title = f"{notebook_title}: Key Aspect {offset + 1}"
                raw_bullets = [f"Core evidence grounded in {source_titles[offset % len(source_titles)]}"]
                src_title = source_titles[offset % len(source_titles)]

            diagram: Optional[SlideDiagram] = None
            layout_name = "content"
            key_stat = ""
            slide_icon = ICON_KEYS[(idx) % len(ICON_KEYS)]

            if offset == diagram_slot:
                layout_name = "diagram"
                slide_icon = "flow"
                step_labels = [
                    _condense_text_words(b, 4) for b in (raw_bullets[:3] or ["Ingest Source", "Analyze Context", "Grounded Output"])
                ]
                if len(step_labels) < 3:
                    step_labels = (step_labels + ["Synthesize Findings", "Deliver Output"])[:3]
                nodes = [
                    DiagramNode(
                        id=f"n{i+1}",
                        label=lbl,
                        icon=ICON_KEYS[(i + 1) % len(ICON_KEYS)],
                        note=f"Stage {i+1}",
                    )
                    for i, lbl in enumerate(step_labels[:4])
                ]
                edges = [DiagramEdge(source=nodes[i].id, target=nodes[i + 1].id) for i in range(len(nodes) - 1)]
                diagram = SlideDiagram(kind="flowchart", title="System & Process Flow", nodes=nodes, edges=edges)
            elif offset == 0 and content_target >= 2:
                layout_name = "stat"
                key_stat = f"{len(excerpts)} Passages"
                slide_icon = "chart"
            elif offset % 2 == 0:
                layout_name = "comparison"
                slide_icon = "layers"

            bullets = [
                _condense_text_words(b, 6) if concise_bullets else b
                for b in raw_bullets[:4]
            ]
            slides.append(
                SlideItem(
                    index=idx,
                    layout=layout_name,  # type: ignore[arg-type]
                    title=sec_title.strip().rstrip(".")[:65],
                    subtitle=f"Source: {src_title}",
                    bullets=bullets,
                    key_stat=key_stat,
                    icon=slide_icon,
                    diagram=diagram,
                    speaker_notes=" ".join(raw_bullets[:2]),
                    citations=[src_title],
                )
            )

        raw_takeaways = [sec[1][0] for sec in sections[:4] if sec[1]] or [
            f"All conclusions trace directly to {len(source_titles)} source document(s)."
        ]
        takeaways = [_condense_text_words(t, 6) if concise_bullets else t for t in raw_takeaways[:4]]
        slides.append(
            SlideItem(
                index=len(slides) + 1,
                layout="takeaways",
                title="Key Takeaways",
                subtitle="Grounded summary across your notebook",
                bullets=takeaways,
                key_stat=f"{len(sources)} Sources",
                icon="chart",
                speaker_notes=" ".join(raw_takeaways[:3]),
                citations=source_titles[:3],
            )
        )
        return slides[:slide_count] if len(slides) > slide_count else slides

    # 3. Executive Bullet Condensation (<= 6-word scannable editing)
    def _condense_single_slide(
        self,
        slide: SlideItem,
        max_words: int = 6,
        use_llm: bool = True,
    ) -> SlideItem:
        if not slide.bullets:
            return slide

        original_bullets = list(slide.bullets)
        already_short = all(len(b.split()) <= max_words for b in original_bullets)
        if already_short:
            return slide

        condensed: List[str] = []
        if use_llm:
            raw = post_local_ollama_chat(
                [
                    {
                        "role": "system",
                        "content": (
                            f"Condense each slide bullet into AT MOST {max_words} punchy executive words. "
                            "Keep core technical nouns/metrics intact. Return VALID JSON ONLY: "
                            '{"bullets": ["...", "..."]}'
                        ),
                    },
                    {
                        "role": "user",
                        "content": f"Slide Title: {slide.title}\nBullets:\n" + "\n".join(f"- {b}" for b in original_bullets),
                    },
                ],
                timeout=35.0,
                response_format="json",
            )
            data = _extract_json_payload(raw)
            cand = data.get("bullets") if isinstance(data, dict) else None
            if isinstance(cand, list) and len(cand) == len(original_bullets):
                condensed = [_condense_text_words(str(item), max_words=max_words) for item in cand]

        if not condensed:
            condensed = [_condense_text_words(b, max_words=max_words) for b in original_bullets]

        # Preserve full context safely inside speaker_notes if bullets changed materially
        updated_notes = slide.speaker_notes.strip()
        long_details = [b for b in original_bullets if len(b.split()) > max_words and b not in updated_notes]
        if long_details:
            extra = "Detail: " + " | ".join(long_details[:3])
            updated_notes = f"{updated_notes}\n{extra}".strip() if updated_notes else extra

        return slide.model_copy(update={"bullets": condensed, "speaker_notes": updated_notes})

    def condense_deck_bullets(
        self,
        deck: SlideDeck,
        slide_index: Optional[int] = None,
        max_words: int = 6,
        use_llm: bool = True,
    ) -> SlideDeck:
        """Condenses bullets on one slide (1-based slide_index) or the whole deck to <= max_words."""
        new_slides: List[SlideItem] = []
        for slide in deck.slides:
            if slide_index is None or slide.index == slide_index:
                new_slides.append(self._condense_single_slide(slide, max_words=max_words, use_llm=use_llm))
            else:
                new_slides.append(slide)
        return deck.model_copy(update={"slides": new_slides})

    # 4. Locked Brand Theme + Inline SVG Flowchart HTML Export
    @staticmethod
    def _render_diagram_svg(diagram: SlideDiagram, theme: BrandTheme) -> str:
        nodes = diagram.nodes[:5]
        if not nodes:
            return ""
        n = len(nodes)
        box_w, box_h, gap = 170, 86, 36
        pad_x, pad_y = 20, 26
        total_w = max(420, pad_x * 2 + n * box_w + max(0, n - 1) * gap)
        total_h = 152

        parts = [
            f"<svg class='diagram-svg' viewBox='0 0 {total_w} {total_h}' xmlns='http://www.w3.org/2000/svg'>",
            "<defs>"
            f"<marker id='arrow' viewBox='0 0 10 10' refX='8' refY='5' markerWidth='7' markerHeight='7' orient='auto-start-reverse'>"
            f"<path d='M 0 1 L 10 5 L 0 9 z' fill='{html.escape(theme.accent)}'/>"
            "</marker></defs>",
        ]

        coords: Dict[str, Tuple[int, int]] = {}
        for i, node in enumerate(nodes):
            x = pad_x + i * (box_w + gap)
            y = pad_y
            coords[node.id] = (x, y)
            parts.append(
                f"<rect x='{x}' y='{y}' width='{box_w}' height='{box_h}' rx='10' "
                f"fill='{html.escape(theme.accent_soft)}' stroke='{html.escape(theme.accent)}' stroke-width='2'/>"
            )
            parts.append(
                f"<text x='{x + 14}' y='{y + 28}' font-size='11' font-weight='700' fill='{html.escape(theme.badge_fg)}'>STEP {i + 1}</text>"
            )
            parts.append(
                f"<text x='{x + 14}' y='{y + 52}' font-size='13' font-weight='700' fill='{html.escape(theme.text_primary)}'>{html.escape(node.label[:20])}</text>"
            )
            if node.note:
                parts.append(
                    f"<text x='{x + 14}' y='{y + 70}' font-size='11' fill='{html.escape(theme.text_muted)}'>{html.escape(node.note[:24])}</text>"
                )

        for edge in diagram.edges:
            if edge.source in coords and edge.target in coords:
                sx, sy = coords[edge.source]
                tx, ty = coords[edge.target]
                if sx < tx:
                    x1, y1 = sx + box_w + 2, sy + box_h // 2
                    x2, y2 = tx - 4, ty + box_h // 2
                    parts.append(
                        f"<line x1='{x1}' y1='{y1}' x2='{x2}' y2='{y2}' "
                        f"stroke='{html.escape(theme.accent)}' stroke-width='2.2' marker-end='url(#arrow)'/>"
                    )

        parts.append("</svg>")
        title_html = f"<div class='diag-title'>{html.escape(diagram.title)}</div>" if diagram.title else ""
        return f"<div class='diagram-box'>{title_html}{''.join(parts)}</div>"

    def export_html(self, deck: SlideDeck, output_path: Optional[Path] = None) -> Path:
        """Exports a self-contained HTML5 presentation locked to the deck's BrandTheme."""
        if output_path is None:
            safe_name = re.sub(r"[^A-Za-z0-9_-]+", "_", deck.title).strip("_")[:48] or "slide_deck"
            filename = f"{safe_name}_{deck.id or os.urandom(2).hex()}.html"
            output_path = self.slides_dir / filename

        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        theme = get_brand_theme(deck.theme_id, brand_label=deck.brand_label)

        slides_html_parts: List[str] = []
        for idx, slide in enumerate(deck.slides):
            active_cls = " active" if idx == 0 else ""
            is_dark = slide.layout in ("title", "takeaways")
            dark_cls = f" dark-slide layout-{slide.layout}" if is_dark else f" layout-{slide.layout}"
            cites_html = "".join(f"<span class='cite'>{html.escape(c)}</span>" for c in slide.citations)
            stat_html = (
                f"<span class='stat-pill'>{html.escape(slide.key_stat)}</span>"
                if slide.key_stat
                else ""
            )
            subtitle_html = (
                f"<p class='subtitle'>{html.escape(slide.subtitle)}</p>"
                if slide.subtitle
                else ""
            )
            icon_color = theme.title_fg if is_dark else theme.accent
            icon_html = _svg_icon(slide.icon, icon_color, size=20)
            diagram_html = (
                self._render_diagram_svg(slide.diagram, theme)
                if slide.diagram and slide.diagram.nodes
                else ""
            )

            # Build layout-varied body HTML matching Anthropic design patterns
            if slide.layout == "title":
                body_html = (
                    f"<div class='hero-meta'>"
                    + "".join(f"<div class='hero-chip'>{html.escape(b)}</div>" for b in slide.bullets[:3])
                    + "</div>"
                )
            elif slide.layout == "stat" or (slide.layout == "content" and slide.key_stat and not diagram_html):
                callout = slide.key_stat or f"{len(slide.bullets)} Insights"
                cards = "".join(
                    f"<div class='icon-row-card'><span class='circle-num'>{i+1}</span>"
                    f"<span>{html.escape(b)}</span></div>"
                    for i, b in enumerate(slide.bullets[:4])
                )
                body_html = (
                    f"<div class='split-grid'>"
                    f"<div class='stat-spotlight'><div class='big-stat'>{html.escape(callout)}</div>"
                    f"<div class='stat-cap'>{html.escape(slide.subtitle or slide.title)}</div></div>"
                    f"<div class='card-stack'>{cards}</div></div>"
                )
            elif slide.layout == "comparison":
                mid = max(1, (len(slide.bullets) + 1) // 2)
                left_items = slide.bullets[:mid]
                right_items = slide.bullets[mid:] or ["Grounded trade-offs & outcomes"]
                body_html = (
                    "<div class='cmp-grid'>"
                    "<div class='cmp-col'><div class='cmp-hdr'><span class='circle-num'>A</span> Core Strengths & Drivers</div>"
                    + "".join(f"<div class='cmp-item'>• {html.escape(x)}</div>" for x in left_items)
                    + "</div>"
                    "<div class='cmp-col alt'><div class='cmp-hdr'><span class='circle-num'>B</span> Implications & Trade-offs</div>"
                    + "".join(f"<div class='cmp-item'>• {html.escape(x)}</div>" for x in right_items)
                    + "</div></div>"
                )
            elif diagram_html:
                cards = "".join(
                    f"<div class='icon-row-card'><span class='circle-num'>{i+1}</span>"
                    f"<span>{html.escape(b)}</span></div>"
                    for i, b in enumerate(slide.bullets[:4])
                )
                body_html = f"<div class='split-grid'><div class='card-stack'>{cards}</div>{diagram_html}</div>"
            elif slide.layout in ("agenda", "takeaways"):
                cards = "".join(
                    f"<div class='icon-row-card'><span class='circle-num'>{i+1:02d}</span>"
                    f"<span>{html.escape(b)}</span></div>"
                    for i, b in enumerate(slide.bullets[:5])
                )
                body_html = f"<div class='card-stack'>{cards}</div>"
            else:
                cards = "".join(
                    f"<div class='grid-card'><span class='circle-num'>{i+1}</span>"
                    f"<div class='grid-text'>{html.escape(b)}</div></div>"
                    for i, b in enumerate(slide.bullets[:4])
                )
                body_html = f"<div class='card-grid-2x2'>{cards}</div>"

            slides_html_parts.append(
                f"<section class='slide{active_cls}{dark_cls}' data-index='{idx}'>"
                f"<div class='slide-top'>"
                f"<div class='meta-left'><span class='icon-circle'>{icon_html}</span>"
                f"<span class='layout-badge'>{html.escape(slide.layout.upper())}</span>{stat_html}</div>"
                f"<span class='slide-num'>Slide {slide.index} / {len(deck.slides)}</span></div>"
                f"<h1>{html.escape(slide.title.rstrip('.'))}</h1>"
                f"{subtitle_html}"
                f"<div class='slide-body'>{body_html}</div>"
                f"<div class='citations'>{cites_html}</div>"
                f"<div class='notes'><strong>Speaker Notes:</strong> {html.escape(slide.speaker_notes or '—')}</div>"
                f"<div class='master-footer'><span>{html.escape(theme.brand_label)}</span>"
                f"<span>{html.escape(theme.name)} • {slide.index}/{len(deck.slides)}</span></div>"
                f"</section>"
            )

        document = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>{html.escape(deck.title)}</title>
<style>
  :root {{
    --title-bg: {theme.title_bg};
    --dark-card: {theme.dark_card_bg};
    --surface: {theme.surface_bg};
    --secondary: {theme.secondary};
    --accent: {theme.accent};
    --accent-soft: {theme.accent_soft};
    --ink: {theme.text_primary};
    --muted: {theme.text_muted};
    --border: {theme.border};
    --badge-bg: {theme.badge_bg};
    --badge-fg: {theme.badge_fg};
    --title-fg: {theme.title_fg};
  }}
  * {{ box-sizing: border-box; font-family: '{theme.body_font}', 'Segoe UI', Arial, sans-serif; }}
  body {{ margin: 0; background: var(--title-bg); color: var(--ink); min-height: 100vh; display: flex; flex-direction: column; align-items: center; justify-content: center; padding: 24px; }}
  .stage {{ width: min(1080px, 100%); background: var(--surface); border-radius: 16px; overflow: hidden; box-shadow: 0 24px 60px rgba(0,0,0,0.45); }}
  .slide {{ display: none; padding: 40px 52px 26px; min-height: 580px; }}
  .slide.active {{ display: flex; flex-direction: column; }}
  .slide.dark-slide {{ background: var(--title-bg); color: var(--title-fg); }}
  .slide.dark-slide .subtitle, .slide.dark-slide .slide-num, .slide.dark-slide .master-footer {{ color: var(--secondary); }}
  .slide.dark-slide .notes {{ background: var(--dark-card); color: #F3F4F6; border-color: rgba(255,255,255,0.16); }}
  .slide.dark-slide .icon-row-card {{ background: var(--dark-card); color: var(--title-fg); }}
  .slide.dark-slide .circle-num {{ background: var(--secondary); color: var(--title-bg); }}
  .slide.dark-slide .cite {{ background: var(--dark-card); color: var(--secondary); }}
  .slide-top {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 18px; }}
  .meta-left {{ display: flex; align-items: center; gap: 10px; }}
  .icon-circle {{ display: inline-flex; align-items: center; justify-content: center; width: 36px; height: 36px; border-radius: 50%; background: var(--accent-soft); }}
  .slide.dark-slide .icon-circle {{ background: var(--dark-card); }}
  .layout-badge {{ background: var(--badge-bg); color: var(--badge-fg); font-size: 11px; font-weight: 700; padding: 4px 10px; border-radius: 999px; letter-spacing: .06em; }}
  .stat-pill {{ background: #DCFCE7; color: #15803D; font-weight: 700; font-size: 12px; padding: 4px 12px; border-radius: 999px; }}
  .slide-num {{ font-size: 12px; color: var(--muted); font-weight: 600; }}
  h1 {{ margin: 0 0 6px; font-family: '{theme.header_font}', Georgia, serif; font-size: 34px; line-height: 1.18; font-weight: 700; }}
  .subtitle {{ margin: 0 0 20px; font-size: 15px; color: var(--muted); }}
  .slide-body {{ flex: 1; display: flex; flex-direction: column; justify-content: center; gap: 16px; }}
  .split-grid {{ display: grid; grid-template-columns: 1fr 1.2fr; gap: 24px; align-items: stretch; }}
  .card-stack {{ display: flex; flex-direction: column; gap: 10px; }}
  .icon-row-card {{ display: flex; align-items: center; gap: 14px; background: var(--accent-soft); border-radius: 12px; padding: 14px 16px; font-size: 16px; font-weight: 600; }}
  .circle-num {{ display: inline-flex; align-items: center; justify-content: center; width: 30px; height: 30px; border-radius: 50%; background: var(--accent); color: #fff; font-size: 13px; font-weight: 700; flex-shrink: 0; }}
  .card-grid-2x2 {{ display: grid; grid-template-columns: repeat(2, 1fr); gap: 16px; }}
  .grid-card {{ background: var(--accent-soft); border-radius: 12px; padding: 18px; display: flex; align-items: flex-start; gap: 12px; }}
  .grid-text {{ font-size: 16px; line-height: 1.45; font-weight: 600; }}
  .stat-spotlight {{ background: var(--title-bg); color: var(--title-fg); border-radius: 14px; padding: 28px; display: flex; flex-direction: column; justify-content: center; }}
  .big-stat {{ font-family: '{theme.header_font}', Georgia, serif; font-size: 46px; font-weight: 700; color: var(--secondary); line-height: 1.1; }}
  .stat-cap {{ margin-top: 12px; font-size: 15px; opacity: 0.9; }}
  .cmp-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 20px; }}
  .cmp-col {{ background: var(--accent-soft); border-radius: 14px; padding: 20px; }}
  .cmp-col.alt {{ background: #F8FAFC; }}
  .cmp-hdr {{ display: flex; align-items: center; gap: 10px; font-size: 16px; font-weight: 700; margin-bottom: 12px; }}
  .cmp-item {{ font-size: 15px; line-height: 1.5; margin-bottom: 8px; }}
  .hero-meta {{ display: flex; flex-wrap: wrap; gap: 12px; margin-top: 12px; }}
  .hero-chip {{ background: var(--dark-card); color: var(--secondary); border-radius: 10px; padding: 10px 16px; font-size: 14px; font-weight: 600; }}
  .diagram-box {{ background: #FFFFFF; border: 1px solid var(--border); border-radius: 12px; padding: 14px; }}
  .diag-title {{ font-size: 12px; font-weight: 700; color: var(--muted); text-transform: uppercase; letter-spacing: .06em; margin-bottom: 8px; }}
  .diagram-svg {{ width: 100%; height: auto; display: block; }}
  .citations {{ display: flex; flex-wrap: wrap; gap: 8px; margin-top: 14px; }}
  .cite {{ background: var(--accent-soft); color: var(--badge-fg); font-size: 12px; font-weight: 600; padding: 3px 10px; border-radius: 6px; }}
  .notes {{ margin-top: 12px; padding: 10px 14px; background: var(--accent-soft); border: 1px solid var(--border); border-radius: 8px; font-size: 13px; color: var(--ink); }}
  .master-footer {{ display: flex; justify-content: space-between; margin-top: 12px; font-size: 11px; font-weight: 600; color: var(--muted); letter-spacing: .04em; }}
  .controls {{ display: flex; gap: 12px; align-items: center; margin-top: 18px; color: #E5E7EB; }}
  button {{ background: var(--accent); color: #fff; border: 0; padding: 9px 18px; border-radius: 8px; font-weight: 600; cursor: pointer; }}
</style>
</head>
<body>
  <div class="stage">{''.join(slides_html_parts)}</div>
  <div class="controls">
    <button onclick="step(-1)">← Previous</button>
    <span id="counter">1 / {len(deck.slides)}</span>
    <button onclick="step(1)">Next →</button>
  </div>
<script>
  const slides = Array.from(document.querySelectorAll('.slide'));
  let cur = 0;
  function show(i) {{
    cur = (i + slides.length) % slides.length;
    slides.forEach((s, idx) => s.classList.toggle('active', idx === cur));
    document.getElementById('counter').textContent = (cur + 1) + ' / ' + slides.length;
  }}
  function step(d) {{ show(cur + d); }}
  document.addEventListener('keydown', (e) => {{
    if (e.key === 'ArrowRight' || e.key === ' ') step(1);
    if (e.key === 'ArrowLeft') step(-1);
  }});
</script>
</body>
</html>"""
        output_path.write_text(document, encoding="utf-8")
        return output_path

    def export_markdown(self, deck: SlideDeck, output_path: Optional[Path] = None) -> Path:
        """Exports the SlideDeck as clean separator-delimited Markdown slides."""
        if output_path is None:
            safe_name = re.sub(r"[^A-Za-z0-9_-]+", "_", deck.title).strip("_")[:48] or "slide_deck"
            filename = f"{safe_name}_{deck.id or os.urandom(2).hex()}.md"
            output_path = self.slides_dir / filename

        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        blocks = [f"# {deck.title}", f"*Theme: {deck.theme_id} • Brand: {deck.brand_label}*", ""]
        for slide in deck.slides:
            blocks.append(f"## Slide {slide.index}: {slide.title}")
            if slide.subtitle:
                blocks.append(f"*{slide.subtitle}*")
            if slide.key_stat:
                blocks.append(f"**Highlight:** `{slide.key_stat}`")
            blocks.append("")
            for bullet in slide.bullets:
                blocks.append(f"- {bullet}")
            if slide.diagram and slide.diagram.nodes:
                flow = " → ".join(n.label for n in slide.diagram.nodes)
                blocks.append(f"\n**Flowchart ({slide.diagram.title or slide.diagram.kind}):** {flow}")
            if slide.citations:
                blocks.append(f"\nSources: {', '.join(slide.citations)}")
            if slide.speaker_notes:
                blocks.append(f"\n> **Speaker Notes:** {slide.speaker_notes}")
            blocks.append("\n---\n")

        output_path.write_text("\n".join(blocks).strip() + "\n", encoding="utf-8")
        return output_path

    def export_pptx(self, deck: SlideDeck, output_path: Optional[Path] = None) -> Path:
        """Exports a widescreen 16:9 PowerPoint (.pptx) built per Anthropic presentation craft rules."""
        from pptx import Presentation
        from pptx.dml.color import RGBColor
        from pptx.enum.shapes import MSO_SHAPE
        from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
        from pptx.util import Inches, Pt

        target = (
            Path(output_path)
            if output_path
            else safe_export_path(self.slides_dir, deck.title, deck.id, ".pptx")
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        theme = get_brand_theme(deck.theme_id, brand_label=deck.brand_label)

        def _rgb(hex_color: str) -> RGBColor:
            return RGBColor.from_string(hex_color.lstrip("#"))

        def _add_circle_badge(ps: Any, x: float, y: float, size: float, bg_hex: str, label: str, fg_hex: str, font_pt: int = 11) -> None:
            circle = ps.shapes.add_shape(MSO_SHAPE.OVAL, Inches(x), Inches(y), Inches(size), Inches(size))
            circle.fill.solid()
            circle.fill.fore_color.rgb = _rgb(bg_hex)
            circle.line.fill.background()
            tf = circle.text_frame
            tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
            tf.vertical_anchor = MSO_ANCHOR.MIDDLE
            p = tf.paragraphs[0]
            p.alignment = PP_ALIGN.CENTER
            r = p.add_run()
            r.text = label
            r.font.name = theme.body_font
            r.font.size = Pt(font_pt)
            r.font.bold = True
            r.font.color.rgb = _rgb(fg_hex)

        prs = Presentation()
        prs.slide_width = Inches(13.333)
        prs.slide_height = Inches(7.5)
        blank_layout = prs.slide_layouts[6]

        margin = 0.6  # > 0.5" minimum breathing margin per craft rules
        usable_w = 13.333 - (margin * 2)

        for slide in deck.slides:
            ps = prs.slides.add_slide(blank_layout)
            is_dark = slide.layout in ("title", "takeaways")
            bg_hex = theme.title_bg if is_dark else theme.surface_bg
            fg_hex = theme.title_fg if is_dark else theme.text_primary
            sub_hex = theme.secondary if is_dark else theme.text_muted
            clean_title = slide.title.strip().rstrip(".")

            fill = ps.background.fill
            fill.solid()
            fill.fore_color.rgb = _rgb(bg_hex)

            if slide.layout == "title":
                # Subtle dark-on-dark spotlight circle motif (zero edge stripes)
                deco = ps.shapes.add_shape(MSO_SHAPE.OVAL, Inches(8.8), Inches(1.2), Inches(4.0), Inches(4.0))
                deco.fill.solid()
                deco.fill.fore_color.rgb = _rgb(theme.dark_card_bg)
                deco.line.fill.background()

                _add_circle_badge(ps, margin, 0.72, 0.56, theme.dark_card_bg, "★", theme.secondary, font_pt=16)

                title_box = ps.shapes.add_textbox(Inches(margin), Inches(1.65), Inches(8.2), Inches(1.85))
                ttf = title_box.text_frame
                ttf.word_wrap = True
                ttf.margin_left = ttf.margin_right = 0
                tp = ttf.paragraphs[0]
                tr = tp.add_run()
                tr.text = clean_title
                tr.font.name = theme.header_font
                tr.font.size = Pt(40)
                tr.font.bold = True
                tr.font.color.rgb = _rgb(fg_hex)

                if slide.subtitle:
                    sub_box = ps.shapes.add_textbox(Inches(margin), Inches(3.55), Inches(8.2), Inches(0.95))
                    stf = sub_box.text_frame
                    stf.word_wrap = True
                    stf.margin_left = stf.margin_right = 0
                    sp = stf.paragraphs[0]
                    sr = sp.add_run()
                    sr.text = slide.subtitle
                    sr.font.name = theme.body_font
                    sr.font.size = Pt(16)
                    sr.font.color.rgb = _rgb(sub_hex)

                for ci, chip in enumerate(slide.bullets[:3]):
                    cx = margin + ci * 3.1
                    card = ps.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(cx), Inches(4.9), Inches(2.9), Inches(0.85))
                    card.fill.solid()
                    card.fill.fore_color.rgb = _rgb(theme.dark_card_bg)
                    card.line.fill.background()
                    ctf = card.text_frame
                    ctf.word_wrap = True
                    ctf.vertical_anchor = MSO_ANCHOR.MIDDLE
                    cp = ctf.paragraphs[0]
                    cr = cp.add_run()
                    cr.text = chip[:42]
                    cr.font.name = theme.body_font
                    cr.font.size = Pt(14)
                    cr.font.bold = True
                    cr.font.color.rgb = _rgb(theme.secondary)
            else:
                # Consistent header placement across all non-title slides
                icon_bg = theme.dark_card_bg if is_dark else theme.accent_soft
                icon_fg = theme.secondary if is_dark else theme.accent
                _add_circle_badge(ps, margin, 0.55, 0.44, icon_bg, str(slide.index), icon_fg, font_pt=12)

                pill = ps.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(margin + 0.56), Inches(0.60), Inches(1.55), Inches(0.34))
                pill.fill.solid()
                pill.fill.fore_color.rgb = _rgb(theme.dark_card_bg if is_dark else theme.badge_bg)
                pill.line.fill.background()
                ptf = pill.text_frame
                ptf.vertical_anchor = MSO_ANCHOR.MIDDLE
                pp = ptf.paragraphs[0]
                pp.alignment = PP_ALIGN.CENTER
                pr = pp.add_run()
                pr.text = slide.layout.upper()
                pr.font.name = theme.body_font
                pr.font.size = Pt(10)
                pr.font.bold = True
                pr.font.color.rgb = _rgb(theme.secondary if is_dark else theme.badge_fg)

                title_box = ps.shapes.add_textbox(Inches(margin), Inches(1.06), Inches(usable_w), Inches(0.76))
                ttf = title_box.text_frame
                ttf.word_wrap = True
                ttf.margin_left = ttf.margin_right = 0
                tp = ttf.paragraphs[0]
                tr = tp.add_run()
                tr.text = clean_title
                tr.font.name = theme.header_font
                tr.font.size = Pt(34)
                tr.font.bold = True
                tr.font.color.rgb = _rgb(fg_hex)

                content_top = 1.92
                if slide.subtitle:
                    sub_box = ps.shapes.add_textbox(Inches(margin), Inches(1.82), Inches(usable_w), Inches(0.42))
                    stf = sub_box.text_frame
                    stf.word_wrap = True
                    stf.margin_left = stf.margin_right = 0
                    sp = stf.paragraphs[0]
                    sr = sp.add_run()
                    sr.text = slide.subtitle
                    sr.font.name = theme.body_font
                    sr.font.size = Pt(14)
                    sr.font.color.rgb = _rgb(sub_hex)
                    content_top = 2.34

                has_diagram = bool(slide.diagram and slide.diagram.nodes)
                if slide.layout == "stat" or (slide.layout == "content" and slide.key_stat and not has_diagram):
                    callout = slide.key_stat or f"{len(slide.bullets)} Key Insights"
                    spot = ps.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(margin), Inches(content_top), Inches(4.5), Inches(3.85))
                    spot.fill.solid()
                    spot.fill.fore_color.rgb = _rgb(theme.title_bg)
                    spot.line.fill.background()
                    stf = spot.text_frame
                    stf.word_wrap = True
                    stf.vertical_anchor = MSO_ANCHOR.MIDDLE
                    sp1 = stf.paragraphs[0]
                    sr1 = sp1.add_run()
                    sr1.text = callout
                    sr1.font.name = theme.header_font
                    sr1.font.size = Pt(42)
                    sr1.font.bold = True
                    sr1.font.color.rgb = _rgb(theme.secondary)
                    sp2 = stf.add_paragraph()
                    sp2.space_before = Pt(10)
                    sr2 = sp2.add_run()
                    sr2.text = slide.subtitle or clean_title
                    sr2.font.name = theme.body_font
                    sr2.font.size = Pt(14)
                    sr2.font.color.rgb = _rgb(theme.title_fg)

                    for bi, bullet in enumerate(slide.bullets[:4]):
                        by = content_top + bi * 0.98
                        card = ps.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(margin + 4.85), Inches(by), Inches(usable_w - 4.85), Inches(0.82))
                        card.fill.solid()
                        card.fill.fore_color.rgb = _rgb(theme.accent_soft)
                        card.line.fill.background()
                        ctf = card.text_frame
                        ctf.word_wrap = True
                        ctf.vertical_anchor = MSO_ANCHOR.MIDDLE
                        ctf.margin_left = Inches(0.7)
                        cp = ctf.paragraphs[0]
                        cr = cp.add_run()
                        cr.text = bullet
                        cr.font.name = theme.body_font
                        cr.font.size = Pt(15)
                        cr.font.bold = len(bullet.split()) <= 6
                        cr.font.color.rgb = _rgb(theme.text_primary)
                        _add_circle_badge(ps, margin + 5.0, by + 0.21, 0.40, theme.accent, str(bi + 1), "#FFFFFF", font_pt=11)

                elif slide.layout == "comparison":
                    mid = max(1, (len(slide.bullets) + 1) // 2)
                    cols = [
                        ("Core Strengths & Drivers", slide.bullets[:mid], theme.accent_soft, "A"),
                        ("Trade-offs & Implications", slide.bullets[mid:] or ["Grounded technical context"], "#F1F5F9", "B"),
                    ]
                    col_w = (usable_w - 0.4) / 2
                    for ci, (col_title, items, c_bg, tag) in enumerate(cols):
                        cx = margin + ci * (col_w + 0.4)
                        box = ps.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(cx), Inches(content_top), Inches(col_w), Inches(3.85))
                        box.fill.solid()
                        box.fill.fore_color.rgb = _rgb(c_bg)
                        box.line.fill.background()
                        _add_circle_badge(ps, cx + 0.28, content_top + 0.25, 0.46, theme.accent, tag, "#FFFFFF", font_pt=13)

                        hdr_tb = ps.shapes.add_textbox(Inches(cx + 0.88), Inches(content_top + 0.30), Inches(col_w - 1.1), Inches(0.45))
                        htf = hdr_tb.text_frame
                        htf.margin_left = 0
                        hp = htf.paragraphs[0]
                        hr = hp.add_run()
                        hr.text = col_title
                        hr.font.name = theme.body_font
                        hr.font.size = Pt(16)
                        hr.font.bold = True
                        hr.font.color.rgb = _rgb(theme.text_primary)

                        btb = ps.shapes.add_textbox(Inches(cx + 0.30), Inches(content_top + 0.92), Inches(col_w - 0.6), Inches(2.75))
                        btf = btb.text_frame
                        btf.word_wrap = True
                        btf.margin_left = 0
                        for ii, item in enumerate(items[:4]):
                            bp = btf.paragraphs[0] if ii == 0 else btf.add_paragraph()
                            bp.space_after = Pt(14)
                            br = bp.add_run()
                            br.text = item
                            br.font.name = theme.body_font
                            br.font.size = Pt(15)
                            br.font.color.rgb = _rgb(theme.text_primary)

                elif has_diagram and slide.diagram is not None:
                    # Left icon-in-circle bullet cards + right clean borderless flowchart nodes (zero edge stripes)
                    for bi, bullet in enumerate(slide.bullets[:4]):
                        by = content_top + bi * 0.96
                        card = ps.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(margin), Inches(by), Inches(5.3), Inches(0.80))
                        card.fill.solid()
                        card.fill.fore_color.rgb = _rgb(theme.accent_soft)
                        card.line.fill.background()
                        ctf = card.text_frame
                        ctf.word_wrap = True
                        ctf.vertical_anchor = MSO_ANCHOR.MIDDLE
                        ctf.margin_left = Inches(0.68)
                        cp = ctf.paragraphs[0]
                        cr = cp.add_run()
                        cr.text = bullet
                        cr.font.name = theme.body_font
                        cr.font.size = Pt(14)
                        cr.font.bold = len(bullet.split()) <= 6
                        cr.font.color.rgb = _rgb(theme.text_primary)
                        _add_circle_badge(ps, margin + 0.16, by + 0.20, 0.38, theme.accent, str(bi + 1), "#FFFFFF", font_pt=10)

                    nodes = slide.diagram.nodes[:4]
                    diag_left = margin + 5.65
                    box_w, box_h = 2.95, 1.45
                    gap_x, gap_y = 0.50, 0.48
                    for ni, node in enumerate(nodes):
                        r, c_col = divmod(ni, 2)
                        nx = diag_left + c_col * (box_w + gap_x)
                        ny = content_top + r * (box_h + gap_y)
                        ncard = ps.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(nx), Inches(ny), Inches(box_w), Inches(box_h))
                        ncard.fill.solid()
                        ncard.fill.fore_color.rgb = _rgb(theme.accent_soft)
                        ncard.line.fill.background()
                        _add_circle_badge(ps, nx + 0.18, ny + 0.20, 0.36, theme.accent, str(ni + 1), "#FFFFFF", font_pt=10)

                        ntb = ps.shapes.add_textbox(Inches(nx + 0.62), Inches(ny + 0.20), Inches(box_w - 0.76), Inches(box_h - 0.32))
                        ntf = ntb.text_frame
                        ntf.word_wrap = True
                        ntf.margin_left = 0
                        np1 = ntf.paragraphs[0]
                        nr1 = np1.add_run()
                        nr1.text = node.label
                        nr1.font.name = theme.body_font
                        nr1.font.size = Pt(14)
                        nr1.font.bold = True
                        nr1.font.color.rgb = _rgb(theme.text_primary)
                        if node.note:
                            np2 = ntf.add_paragraph()
                            np2.space_before = Pt(4)
                            nr2 = np2.add_run()
                            nr2.text = node.note
                            nr2.font.name = theme.body_font
                            nr2.font.size = Pt(11)
                            nr2.font.color.rgb = _rgb(theme.text_muted)

                        if c_col == 0 and ni + 1 < len(nodes):
                            arr = ps.shapes.add_shape(
                                MSO_SHAPE.RIGHT_ARROW,
                                Inches(nx + box_w + 0.08),
                                Inches(ny + box_h / 2 - 0.12),
                                Inches(gap_x - 0.16),
                                Inches(0.24),
                            )
                            arr.fill.solid()
                            arr.fill.fore_color.rgb = _rgb(theme.accent)
                            arr.line.fill.background()

                elif slide.layout in ("agenda", "takeaways"):
                    card_bg = theme.dark_card_bg if is_dark else theme.accent_soft
                    c_bg = theme.secondary if is_dark else theme.accent
                    c_fg = theme.title_bg if is_dark else "#FFFFFF"
                    for bi, bullet in enumerate(slide.bullets[:4]):
                        by = content_top + bi * 0.96
                        card = ps.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(margin), Inches(by), Inches(usable_w), Inches(0.80))
                        card.fill.solid()
                        card.fill.fore_color.rgb = _rgb(card_bg)
                        card.line.fill.background()
                        ctf = card.text_frame
                        ctf.word_wrap = True
                        ctf.vertical_anchor = MSO_ANCHOR.MIDDLE
                        ctf.margin_left = Inches(0.82)
                        cp = ctf.paragraphs[0]
                        cr = cp.add_run()
                        cr.text = bullet
                        cr.font.name = theme.body_font
                        cr.font.size = Pt(16)
                        cr.font.bold = True
                        cr.font.color.rgb = _rgb(fg_hex)
                        _add_circle_badge(ps, margin + 0.20, by + 0.18, 0.44, c_bg, f"{bi + 1:02d}", c_fg, font_pt=11)

                else:
                    # 2x2 Soft Tinted Card Grid (no text-only slides)
                    items = slide.bullets[:4] or [clean_title]
                    card_w = (usable_w - 0.4) / 2
                    card_h = 1.75
                    for bi, bullet in enumerate(items):
                        r, c_col = divmod(bi, 2)
                        bx = margin + c_col * (card_w + 0.4)
                        by = content_top + r * (card_h + 0.35)
                        card = ps.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(bx), Inches(by), Inches(card_w), Inches(card_h))
                        card.fill.solid()
                        card.fill.fore_color.rgb = _rgb(theme.accent_soft)
                        card.line.fill.background()
                        _add_circle_badge(ps, bx + 0.24, by + 0.24, 0.44, theme.accent, str(bi + 1), "#FFFFFF", font_pt=12)

                        btb = ps.shapes.add_textbox(Inches(bx + 0.84), Inches(by + 0.24), Inches(card_w - 1.08), Inches(card_h - 0.42))
                        btf = btb.text_frame
                        btf.word_wrap = True
                        btf.margin_left = 0
                        bp = btf.paragraphs[0]
                        br = bp.add_run()
                        br.text = bullet
                        br.font.name = theme.body_font
                        br.font.size = Pt(16)
                        br.font.bold = len(bullet.split()) <= 6
                        br.font.color.rgb = _rgb(theme.text_primary)

            # Citations & subtle master footer inside margin
            if slide.citations:
                c_box = ps.shapes.add_textbox(Inches(margin), Inches(6.48), Inches(usable_w), Inches(0.30))
                ctf = c_box.text_frame
                ctf.margin_left = 0
                cp = ctf.paragraphs[0]
                cr = cp.add_run()
                cr.text = "Sources: " + "  •  ".join(slide.citations)
                cr.font.name = theme.body_font
                cr.font.size = Pt(10)
                cr.font.color.rgb = _rgb(sub_hex)

            f_box = ps.shapes.add_textbox(Inches(margin), Inches(6.86), Inches(usable_w), Inches(0.30))
            ftf = f_box.text_frame
            ftf.margin_left = 0
            fp = ftf.paragraphs[0]
            fr = fp.add_run()
            fr.text = f"{theme.brand_label}    |    {theme.name}    |    Slide {slide.index} / {len(deck.slides)}"
            fr.font.name = theme.body_font
            fr.font.size = Pt(10)
            fr.font.bold = True
            fr.font.color.rgb = _rgb(sub_hex)

            if slide.speaker_notes:
                notes_slide = ps.notes_slide
                notes_slide.notes_text_frame.text = slide.speaker_notes

        prs.save(str(target))
        return target

    @staticmethod
    def validate_pptx(pptx_path: Path) -> Dict[str, Any]:
        """Runs OOXML structure, slide boundary, typography floor, title, and placeholder QA checks."""
        import zipfile
        from lxml import etree
        from pptx import Presentation

        path = Path(pptx_path)
        errors: List[str] = []
        warnings: List[str] = []

        if not path.exists():
            return {"valid": False, "slide_count": 0, "errors": [f"File missing: {path}"], "warnings": []}

        try:
            with zipfile.ZipFile(path, "r") as zf:
                for member in zf.namelist():
                    if member.endswith(".xml") or member.endswith(".rels"):
                        etree.fromstring(zf.read(member))
        except Exception as exc:
            errors.append(f"Invalid OOXML archive/XML: {exc}")
            return {"valid": False, "slide_count": 0, "errors": errors, "warnings": warnings}

        prs = Presentation(str(path))
        slide_w = int(prs.slide_width)
        slide_h = int(prs.slide_height)
        placeholder_re = re.compile(r"\b(lorem|ipsum|todo)\b|\[insert|\bx{3,}\b", re.IGNORECASE)

        for s_idx, slide in enumerate(prs.slides, start=1):
            for sh_idx, shape in enumerate(slide.shapes):
                left, top = int(shape.left), int(shape.top)
                right, bottom = left + int(shape.width), top + int(shape.height)
                if left < 0 or top < 0 or right > slide_w + 5000 or bottom > slide_h + 5000:
                    errors.append(f"Slide {s_idx} shape {sh_idx} overflows slide canvas bounds")
                if shape.has_text_frame:
                    txt = shape.text_frame.text.strip()
                    if placeholder_re.search(txt):
                        errors.append(f"Slide {s_idx} contains leftover placeholder text: '{txt[:40]}'")
                    for para in shape.text_frame.paragraphs:
                        for run in para.runs:
                            if run.font.size and run.font.size.pt < 9.5:
                                warnings.append(f"Slide {s_idx} has text below 9.5pt ({run.font.size.pt}pt)")
                            if run.font.size and run.font.size.pt >= 30 and txt.endswith("."):
                                errors.append(f"Slide {s_idx} title ends with a period: '{txt[:40]}'")

        return {
            "valid": len(errors) == 0,
            "slide_count": len(prs.slides),
            "errors": errors,
            "warnings": warnings,
        }

    def export_pdf(self, deck: SlideDeck, output_path: Optional[Path] = None) -> Path:
        """Exports a widescreen 16:9 presentation PDF locked to BrandTheme with dark/light sandwich."""
        from reportlab.lib import colors as rl_colors
        from reportlab.lib.utils import simpleSplit
        from reportlab.pdfgen import canvas as pdf_canvas

        target = (
            Path(output_path)
            if output_path
            else safe_export_path(self.slides_dir, deck.title, deck.id, ".pdf")
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        theme = get_brand_theme(deck.theme_id, brand_label=deck.brand_label)
        font_reg, font_bold = register_pdf_fonts()

        page_w, page_h = 960.0, 540.0
        margin_x = 46.0
        c = pdf_canvas.Canvas(str(target), pagesize=(page_w, page_h))
        c.setTitle(deck.title)

        for slide in deck.slides:
            is_dark = slide.layout in ("title", "takeaways")
            bg_col = rl_colors.HexColor(theme.title_bg if is_dark else theme.surface_bg)
            fg_col = rl_colors.HexColor(theme.title_fg if is_dark else theme.text_primary)
            sub_col = rl_colors.HexColor(theme.secondary if is_dark else theme.text_muted)
            accent_col = rl_colors.HexColor(theme.accent)
            clean_title = slide.title.strip().rstrip(".")

            c.setFillColor(bg_col)
            c.rect(0, 0, page_w, page_h, fill=1, stroke=0)

            # Circular motif badge in header (zero top stripe)
            c.setFillColor(rl_colors.HexColor(theme.dark_card_bg if is_dark else theme.accent_soft))
            c.circle(margin_x + 14, page_h - 42, 14, fill=1, stroke=0)
            c.setFillColor(rl_colors.HexColor(theme.secondary if is_dark else theme.accent))
            c.setFont(font_bold, 10)
            c.drawCentredString(margin_x + 14, page_h - 46, str(slide.index))

            c.setFillColor(rl_colors.HexColor(theme.dark_card_bg if is_dark else theme.badge_bg))
            c.roundRect(margin_x + 36, page_h - 53, 96, 22, 10, fill=1, stroke=0)
            c.setFillColor(rl_colors.HexColor(theme.secondary if is_dark else theme.badge_fg))
            c.setFont(font_bold, 9)
            c.drawString(margin_x + 48, page_h - 46, slide.layout.upper())

            # Title & Subtitle
            c.setFillColor(fg_col)
            c.setFont(font_bold, 25 if slide.layout == "title" else 22)
            title_lines = simpleSplit(clean_title, font_bold, 25 if slide.layout == "title" else 22, page_w - 2 * margin_x)
            y_cursor = page_h - 90
            for line in title_lines[:2]:
                c.drawString(margin_x, y_cursor, line)
                y_cursor -= 28

            if slide.subtitle:
                c.setFillColor(sub_col)
                c.setFont(font_reg, 12)
                c.drawString(margin_x, y_cursor - 2, slide.subtitle[:100])
                y_cursor -= 24
            else:
                y_cursor -= 8

            has_diagram = bool(slide.diagram and slide.diagram.nodes)

            if slide.layout == "stat" or (slide.layout == "content" and slide.key_stat and not has_diagram):
                # Spotlight Big Stat box on left + cards on right
                c.setFillColor(rl_colors.HexColor(theme.title_bg))
                c.roundRect(margin_x, 96, 300, y_cursor - 108, 12, fill=1, stroke=0)
                c.setFillColor(rl_colors.HexColor(theme.secondary))
                c.setFont(font_bold, 30)
                c.drawString(margin_x + 22, (y_cursor + 96) / 2, (slide.key_stat or "Highlight")[:18])

                by = y_cursor - 14
                for bi, bullet in enumerate(slide.bullets[:4]):
                    c.setFillColor(rl_colors.HexColor(theme.accent_soft))
                    c.roundRect(margin_x + 322, by - 40, page_w - margin_x - (margin_x + 322), 48, 8, fill=1, stroke=0)
                    c.setFillColor(accent_col)
                    c.circle(margin_x + 344, by - 16, 11, fill=1, stroke=0)
                    c.setFillColor(rl_colors.white)
                    c.setFont(font_bold, 9)
                    c.drawCentredString(margin_x + 344, by - 19, str(bi + 1))
                    c.setFillColor(fg_col)
                    c.setFont(font_bold, 12)
                    c.drawString(margin_x + 366, by - 20, bullet[:58])
                    by -= 58
            elif slide.layout == "comparison":
                mid = max(1, (len(slide.bullets) + 1) // 2)
                col_w = (page_w - 2 * margin_x - 24) / 2
                for ci, (hdr, items, col_bg, tag) in enumerate([
                    ("Core Strengths & Drivers", slide.bullets[:mid], theme.accent_soft, "A"),
                    ("Trade-offs & Implications", slide.bullets[mid:] or ["Grounded technical context"], "#F1F5F9", "B"),
                ]):
                    cx = margin_x + ci * (col_w + 24)
                    c.setFillColor(rl_colors.HexColor(col_bg))
                    c.roundRect(cx, 96, col_w, y_cursor - 108, 12, fill=1, stroke=0)
                    c.setFillColor(accent_col)
                    c.circle(cx + 24, y_cursor - 32, 12, fill=1, stroke=0)
                    c.setFillColor(rl_colors.white)
                    c.setFont(font_bold, 9)
                    c.drawCentredString(cx + 24, y_cursor - 35, tag)
                    c.setFillColor(rl_colors.HexColor(theme.text_primary))
                    c.setFont(font_bold, 13)
                    c.drawString(cx + 46, y_cursor - 36, hdr)
                    iy = y_cursor - 70
                    for item in items[:4]:
                        c.setFont(font_reg, 12)
                        for wl in simpleSplit(f"• {item}", font_reg, 12, col_w - 40)[:2]:
                            c.drawString(cx + 20, iy, wl)
                            iy -= 18
                        iy -= 8
            elif has_diagram and slide.diagram is not None:
                by = y_cursor - 10
                for bi, bullet in enumerate(slide.bullets[:4]):
                    c.setFillColor(rl_colors.HexColor(theme.accent_soft))
                    c.roundRect(margin_x, by - 36, 365, 44, 8, fill=1, stroke=0)
                    c.setFillColor(accent_col)
                    c.circle(margin_x + 20, by - 14, 10, fill=1, stroke=0)
                    c.setFillColor(rl_colors.white)
                    c.setFont(font_bold, 8.5)
                    c.drawCentredString(margin_x + 20, by - 17, str(bi + 1))
                    c.setFillColor(fg_col)
                    c.setFont(font_bold, 11.5)
                    c.drawString(margin_x + 40, by - 18, bullet[:42])
                    by -= 54

                nodes = slide.diagram.nodes[:4]
                dx0, dy0 = margin_x + 390.0, y_cursor - 12
                box_w, box_h = 205.0, 74.0
                gap_x, gap_y = 30.0, 26.0
                for ni, node in enumerate(nodes):
                    r, col = divmod(ni, 2)
                    bx = dx0 + col * (box_w + gap_x)
                    top_y = dy0 - r * (box_h + gap_y)
                    bottom_y = top_y - box_h
                    c.setFillColor(rl_colors.HexColor(theme.accent_soft))
                    c.roundRect(bx, bottom_y, box_w, box_h, 10, fill=1, stroke=0)
                    c.setFillColor(accent_col)
                    c.circle(bx + 20, top_y - 20, 10, fill=1, stroke=0)
                    c.setFillColor(rl_colors.white)
                    c.setFont(font_bold, 8.5)
                    c.drawCentredString(bx + 20, top_y - 23, str(ni + 1))
                    c.setFillColor(rl_colors.HexColor(theme.text_primary))
                    c.setFont(font_bold, 11)
                    c.drawString(bx + 36, top_y - 24, node.label[:20])
                    if node.note:
                        c.setFillColor(rl_colors.HexColor(theme.text_muted))
                        c.setFont(font_reg, 9)
                        c.drawString(bx + 16, bottom_y + 16, node.note[:26])
                    if col == 0 and ni + 1 < len(nodes):
                        mid_y = bottom_y + box_h / 2
                        c.setStrokeColor(accent_col)
                        c.setLineWidth(1.8)
                        c.line(bx + box_w + 4, mid_y, bx + box_w + gap_x - 4, mid_y)
            else:
                card_bg = rl_colors.HexColor(theme.dark_card_bg if is_dark else theme.accent_soft)
                circ_bg = rl_colors.HexColor(theme.secondary if is_dark else theme.accent)
                circ_fg = rl_colors.HexColor(theme.title_bg) if is_dark else rl_colors.white
                by = y_cursor - 10
                for bi, bullet in enumerate(slide.bullets[:4]):
                    c.setFillColor(card_bg)
                    c.roundRect(margin_x, by - 38, page_w - 2 * margin_x, 48, 9, fill=1, stroke=0)
                    c.setFillColor(circ_bg)
                    c.circle(margin_x + 24, by - 14, 12, fill=1, stroke=0)
                    c.setFillColor(circ_fg)
                    c.setFont(font_bold, 9)
                    c.drawCentredString(margin_x + 24, by - 17, f"{bi + 1:02d}")
                    c.setFillColor(fg_col)
                    c.setFont(font_bold, 13)
                    c.drawString(margin_x + 48, by - 18, bullet[:88])
                    by -= 58

            if slide.speaker_notes:
                c.setFillColor(rl_colors.HexColor(theme.dark_card_bg if is_dark else theme.accent_soft))
                c.roundRect(margin_x, 42, page_w - 2 * margin_x, 34, 8, fill=1, stroke=0)
                c.setFillColor(sub_col)
                c.setFont(font_reg, 8.5)
                notes_line = f"Notes: {slide.speaker_notes.replace(chr(10), ' ')}"[:130]
                c.drawString(margin_x + 12, 55, notes_line)

            c.setFillColor(sub_col)
            c.setFont(font_bold, 8.5)
            c.drawString(margin_x, 20, theme.brand_label)
            c.drawRightString(page_w - margin_x, 20, f"{theme.name}  |  Slide {slide.index} / {len(deck.slides)}")
            c.showPage()

        c.save()
        return target
