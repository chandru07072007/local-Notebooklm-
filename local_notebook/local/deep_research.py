"""Autonomous Multi-Hop Deep Research Agent grounded in local notebook sources & optional web URLs."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import parse_qs, unquote, urlparse

import requests

from local_notebook import config as app_config
from local_notebook.local.learning import RetrievalContext, classify
from local_notebook.local.rag import GroundedRAG
from local_notebook.local.studio import StudioNoteGenerator, collect_grounded_excerpts, safe_export_path
from local_notebook.models import Chunk, Citation, ResearchReport, ResearchStep, Source, StudioNote

_DEPTH_CONFIG: Dict[str, Tuple[int, int]] = {
    "quick": (2, 1),
    "standard": (4, 2),
    "deep": (6, 3),
}

_MAX_WEB_SOURCES_PER_RUN = 2


def _emit(on_event: Optional[Callable[[Dict[str, Any]], None]], payload: Dict[str, Any]) -> None:
    if on_event is not None:
        on_event(payload)


def _extract_json_list(raw: str) -> List[str]:
    """Extracts a JSON string array from raw or fenced LLM output."""
    if not raw:
        return []
    cleaned = raw.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", cleaned, re.DOTALL | re.IGNORECASE)
    if fence:
        cleaned = fence.group(1).strip()
    arr_match = re.search(r"\[.*\]", cleaned, re.DOTALL)
    if arr_match:
        try:
            data = json.loads(arr_match.group(0))
            if isinstance(data, list):
                return [str(x).strip() for x in data if str(x).strip()]
        except json.JSONDecodeError:
            pass
    lines = [
        re.sub(r"^[\-\*\d\.\)\s]+", "", ln).strip()
        for ln in cleaned.splitlines()
        if ln.strip()
    ]
    return [ln for ln in lines if len(ln) >= 8]


def _extract_ddg_urls(html_text: str, limit: int = _MAX_WEB_SOURCES_PER_RUN) -> List[str]:
    """Extracts clean external HTTP(S) result links from static DuckDuckGo HTML markup."""
    urls: List[str] = []
    seen = set()
    for match in re.findall(r'href=["\']([^"\']+)["\']', html_text or "", re.IGNORECASE):
        candidate = match
        if "uddg=" in candidate:
            parsed = urlparse(candidate)
            qs = parse_qs(parsed.query)
            if "uddg" in qs and qs["uddg"]:
                candidate = unquote(qs["uddg"][0])
        if not candidate.startswith(("http://", "https://")):
            continue
        if "duckduckgo.com" in candidate:
            continue
        if candidate not in seen:
            seen.add(candidate)
            urls.append(candidate)
            if len(urls) >= limit:
                break
    return urls


class DeepResearchAgent:
    """Orchestrates multi-hop planning, retrieval, gap reflection, synthesis, and PDF/MD export."""

    def __init__(self, rag: GroundedRAG) -> None:
        self.rag = rag
        self.studio = StudioNoteGenerator()

    def plan_research(
        self,
        topic: str,
        sources: List[Source],
        chunks: List[Chunk],
        depth: str = "standard",
    ) -> List[str]:
        """Decomposes a research objective into focused investigative sub-questions."""
        sub_count, _ = _DEPTH_CONFIG.get(depth, _DEPTH_CONFIG["standard"])
        excerpts = collect_grounded_excerpts(sources, chunks, max_chars=2800)
        overview = "\n".join(
            f"- {title} (p.{page or 1}): {text[:220]}"
            for title, page, text in excerpts[:6]
        )

        prompt = (
            f"You are a research planner. Break the research objective into exactly {sub_count} "
            "distinct, non-overlapping investigative sub-questions grounded in the notebook overview.\n"
            "Return ONLY a JSON array of question strings.\n\n"
            f"Objective: {topic}\n\n"
            f"Available Notebook Excerpts:\n{overview or '(empty corpus)'}"
        )
        raw = self.rag._post_ollama_chat(
            [
                {"role": "system", "content": "Output only a JSON array of strings."},
                {"role": "user", "content": prompt},
            ],
            timeout=min(app_config.DEEP_RESEARCH_TIMEOUT, 45.0),
        )
        parsed = _extract_json_list(raw)
        if len(parsed) >= 2:
            return parsed[:sub_count]

        return self._fallback_sub_questions(topic, sub_count)

    @staticmethod
    def _fallback_sub_questions(topic: str, sub_count: int) -> List[str]:
        clean = topic.strip().rstrip("?")
        parts = [p.strip() for p in re.split(r"\b(?:and|vs\.?|versus|,|;)\b", clean, flags=re.I) if len(p.strip()) >= 6]
        angles: List[str] = []
        for p in parts:
            angles.append(f"What do the sources state about {p}?")
        templates = [
            f"What are the core mechanisms and concepts in {clean}?",
            f"What quantitative evidence, methods, or benchmarks support {clean}?",
            f"What trade-offs, limitations, or contradictions exist regarding {clean}?",
            f"What are the practical applications and architectural implications of {clean}?",
            f"What open questions or edge cases remain unresolved in {clean}?",
            f"How do different sources compare on {clean}?",
        ]
        for tmpl in templates:
            if tmpl not in angles:
                angles.append(tmpl)
        return angles[:sub_count]

    def run_research(
        self,
        notebook_id: str,
        topic: str,
        sources: List[Source],
        chunks: List[Chunk],
        depth: str = "standard",
        allow_web: bool = False,
        seed_urls: Optional[Sequence[str]] = None,
        ingest_url_fn: Optional[Callable[[str], Source]] = None,
        reload_corpus_fn: Optional[Callable[[], Tuple[List[Source], List[Chunk]]]] = None,
        on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> ResearchReport:
        """Executes Plan -> Multi-Hop Retrieval -> Reflection -> Synthesis -> Citation Verification."""
        norm_depth = depth if depth in _DEPTH_CONFIG else "standard"
        _, reflection_hops = _DEPTH_CONFIG[norm_depth]
        clean_topic = topic.strip()
        if not clean_topic:
            raise ValueError("Research topic cannot be empty.")

        # Stage 1: Planning
        _emit(on_event, {
            "type": "step",
            "step": "planning",
            "status": "running",
            "detail": f"Decomposing '{clean_topic[:64]}' ({norm_depth} depth)...",
        })
        sub_questions = self.plan_research(clean_topic, sources, chunks, depth=norm_depth)
        _emit(on_event, {
            "type": "step",
            "step": "planning",
            "status": "done",
            "detail": f"Planned {len(sub_questions)} research sub-question(s)",
        })

        # Stage 1b: Optional Seed URL / Web Discovery Ingestion
        web_added = 0
        if ingest_url_fn is not None and (allow_web or seed_urls):
            urls_to_fetch: List[str] = [
                u.strip() for u in (seed_urls or [])
                if u.strip().startswith(("http://", "https://"))
            ][:_MAX_WEB_SOURCES_PER_RUN]

            if allow_web and not urls_to_fetch:
                urls_to_fetch = self._discover_web_urls(clean_topic)

            existing_urls = {s.path_or_url for s in sources if s.path_or_url}
            for url in urls_to_fetch:
                if url in existing_urls:
                    continue
                _emit(on_event, {
                    "type": "step",
                    "step": "web",
                    "status": "running",
                    "detail": f"Fetching & indexing external source: {url[:70]}",
                })
                try:
                    ingest_url_fn(url)
                    existing_urls.add(url)
                    web_added += 1
                except Exception:
                    pass
            if web_added > 0 and reload_corpus_fn is not None:
                sources, chunks = reload_corpus_fn()
            if urls_to_fetch:
                _emit(on_event, {
                    "type": "step",
                    "step": "web",
                    "status": "done",
                    "detail": f"Ingested {web_added} web source(s) into notebook",
                })

        if not chunks:
            empty_md = (
                f"# Deep Research: {clean_topic}\n\n"
                "## Executive Summary\n\n"
                "No indexed sources exist in this notebook yet. Add PDF, Markdown, text, or URL sources and re-run Deep Research."
            )
            return ResearchReport(
                notebook_id=notebook_id,
                topic=clean_topic,
                depth=norm_depth,  # type: ignore[arg-type]
                executive_summary="Notebook has no indexed sources yet.",
                report_markdown=empty_md,
                steps=[],
                citations=[],
                gaps=["No indexed notebook chunks available."],
                web_sources_added=web_added,
            )

        # Stage 2: Multi-Hop Evidence Retrieval
        source_map: Dict[str, Source] = {s.id: s for s in sources}
        evidence_ledger: Dict[str, Tuple[Chunk, float]] = {}
        steps: List[ResearchStep] = []
        gaps: List[str] = []

        _emit(on_event, {
            "type": "step",
            "step": "investigating",
            "status": "running",
            "detail": f"Executing {len(sub_questions)} research hop(s) across {len(chunks)} chunks...",
        })

        for idx, sub_q in enumerate(sub_questions, start=1):
            ctx = RetrievalContext(classify(sub_q))
            hits = self.rag.retriever.retrieve(sub_q, chunks, top_k=5, context=ctx)
            hit_ids: List[str] = []
            max_score = 0.0
            for ch, sc in hits:
                hit_ids.append(ch.id)
                max_score = max(max_score, float(sc))
                prev = evidence_ledger.get(ch.id)
                if prev is None or float(sc) > prev[1]:
                    evidence_ledger[ch.id] = (ch, float(sc))

            gap_note = ""
            if len(hits) < 2 or max_score < 0.25:
                gap_note = f"Thin coverage for sub-question {idx}: '{sub_q}'"
                gaps.append(gap_note)

            steps.append(
                ResearchStep(
                    index=idx,
                    sub_question=sub_q,
                    query_used=sub_q,
                    chunk_ids=hit_ids,
                    findings=self._summarize_step_hits(hits, source_map),
                    gap_detected=gap_note,
                )
            )

        _emit(on_event, {
            "type": "step",
            "step": "investigating",
            "status": "done",
            "detail": f"Gathered {len(evidence_ledger)} unique evidence passage(s) across {len(steps)} hop(s)",
            "matches": [
                {
                    "title": source_map[c.source_id].title if c.source_id in source_map else "Document",
                    "page": c.page_number,
                    "score": round(sc, 2),
                }
                for c, sc in sorted(evidence_ledger.values(), key=lambda x: x[1], reverse=True)[:4]
            ],
        })

        # Stage 3: Reflection & Follow-up Hops for Thin Coverage
        if gaps and reflection_hops > 0:
            _emit(on_event, {
                "type": "step",
                "step": "reflecting",
                "status": "running",
                "detail": f"Reflecting on {len(gaps)} knowledge gap(s) for follow-up retrieval...",
            })
            unresolved: List[str] = []
            followups_run = 0
            for step in steps:
                if not step.gap_detected:
                    continue
                if followups_run >= reflection_hops:
                    unresolved.append(step.gap_detected)
                    continue
                follow_q = self._propose_followup_query(clean_topic, step.sub_question, chunks)
                followups_run += 1
                ctx = RetrievalContext(classify(follow_q))
                extra_hits = self.rag.retriever.retrieve(follow_q, chunks, top_k=5, context=ctx)
                new_ids = []
                for ch, sc in extra_hits:
                    if ch.id not in evidence_ledger or float(sc) > evidence_ledger[ch.id][1]:
                        evidence_ledger[ch.id] = (ch, float(sc))
                    if ch.id not in step.chunk_ids:
                        step.chunk_ids.append(ch.id)
                        new_ids.append(ch.id)
                if new_ids:
                    step.query_used = f"{step.sub_question} -> {follow_q}"
                    step.findings = self._summarize_step_hits(
                        [evidence_ledger[cid] for cid in step.chunk_ids if cid in evidence_ledger],
                        source_map,
                    )
                    step.gap_detected = ""
                else:
                    unresolved.append(step.gap_detected)
            gaps = unresolved
            _emit(on_event, {
                "type": "step",
                "step": "reflecting",
                "status": "done",
                "detail": f"Completed {followups_run} follow-up hop(s); {len(evidence_ledger)} total evidence chunks",
            })

        # Rank & cap deduplicated evidence chunks for synthesis
        ranked_evidence = sorted(
            evidence_ledger.values(),
            key=lambda item: item[1],
            reverse=True,
        )[: max(4, app_config.DEEP_RESEARCH_MAX_CHUNKS)]

        citation_reference_map: Dict[int, Tuple[Chunk, Source]] = {}
        context_blocks: List[str] = []
        for c_num, (ch, _) in enumerate(ranked_evidence, start=1):
            src = source_map.get(ch.source_id)
            title = src.title if src else "Document"
            page_info = f", Page {ch.page_number}" if ch.page_number else ""
            context_blocks.append(f"[{c_num}] Source: \"{title}\"{page_info}\n{ch.text}")
            citation_reference_map[c_num] = (ch, src)

        # Stage 4: Synthesize Executive Dossier
        _emit(on_event, {
            "type": "step",
            "step": "synthesizing",
            "status": "running",
            "detail": f"Synthesizing Deep Research report from {len(ranked_evidence)} cited passage(s)...",
        })
        report_md = self._synthesize_report(
            topic=clean_topic,
            steps=steps,
            gaps=gaps,
            context_blocks=context_blocks,
            ranked_evidence=ranked_evidence,
            citation_reference_map=citation_reference_map,
        )
        _emit(on_event, {
            "type": "step",
            "step": "synthesizing",
            "status": "done",
            "detail": "Structured dossier synthesized",
        })

        # Stage 5: Verify Citations Strictly
        citations = self.rag._extract_citations(report_md, citation_reference_map)
        valid_nums = {c.number for c in citations}
        # Strip any hallucinated bracket numbers outside valid_nums so UI never shows dangling [99]
        if citation_reference_map:
            max_idx = len(citation_reference_map)
            report_md = re.sub(
                r"\[(\d+)\]",
                lambda m: m.group(0) if 1 <= int(m.group(1)) <= max_idx else "",
                report_md,
            )
            citations = self.rag._extract_citations(report_md, citation_reference_map)

        exec_summary = self._extract_executive_summary(report_md, clean_topic)
        _emit(on_event, {
            "type": "step",
            "step": "verifying",
            "status": "done",
            "detail": f"Verified {len(citations)} grounded citation(s) across {len({c.source_id for c in citations})} source(s)",
        })

        return ResearchReport(
            notebook_id=notebook_id,
            topic=clean_topic,
            depth=norm_depth,  # type: ignore[arg-type]
            executive_summary=exec_summary,
            report_markdown=report_md,
            steps=steps,
            citations=citations,
            gaps=gaps,
            web_sources_added=web_added,
        )

    def _discover_web_urls(self, query: str) -> List[str]:
        """Lightweight static HTML search fallback for opt-in web discovery."""
        try:
            resp = requests.get(
                "https://html.duckduckgo.com/html/",
                params={"q": query},
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) LocalNotebook/1.0"},
                timeout=10,
            )
            if resp.status_code == 200:
                return _extract_ddg_urls(resp.text, limit=_MAX_WEB_SOURCES_PER_RUN)
        except Exception:
            pass
        return []

    def _propose_followup_query(
        self,
        topic: str,
        sub_question: str,
        chunks: List[Chunk],
    ) -> str:
        prompt = (
            f"Research goal: {topic}\n"
            f"Initial query yielded weak evidence: {sub_question}\n"
            "Write ONE concise keyword-rich alternative search query using synonyms or related terminology. "
            "Output ONLY the query string."
        )
        rewritten = self.rag._post_ollama_chat(
            [
                {"role": "system", "content": "Output only a short search query."},
                {"role": "user", "content": prompt},
            ],
            timeout=min(app_config.DEEP_RESEARCH_TIMEOUT, 25.0),
        )
        if rewritten:
            return rewritten.splitlines()[0].strip().strip('"')
        # Deterministic keyword expansion fallback
        terms = [t for t in re.findall(r"[A-Za-z0-9]{4,}", f"{topic} {sub_question}") if t.lower() not in {"what", "does", "about", "there", "which", "where"}]
        return " ".join(dict.fromkeys(terms[:8])) or topic

    @staticmethod
    def _summarize_step_hits(
        hits: Sequence[Tuple[Chunk, float]],
        source_map: Dict[str, Source],
    ) -> str:
        if not hits:
            return "No high-confidence passages matched this sub-question."
        snippets: List[str] = []
        for ch, score in hits[:3]:
            src = source_map.get(ch.source_id)
            title = src.title if src else "Source"
            clean_txt = " ".join(ch.text.split())[:180]
            snippets.append(f"{title} (p.{ch.page_number or 1}, score={score:.2f}): {clean_txt}...")
        return " | ".join(snippets)

    def _synthesize_report(
        self,
        topic: str,
        steps: List[ResearchStep],
        gaps: List[str],
        context_blocks: List[str],
        ranked_evidence: List[Tuple[Chunk, float]],
        citation_reference_map: Dict[int, Tuple[Chunk, Source]],
    ) -> str:
        if not ranked_evidence:
            return (
                f"# Deep Research: {topic}\n\n"
                "## Executive Summary\n\n"
                "The notebook sources did not contain passages matching this research objective."
            )

        steps_summary = "\n".join(
            f"- Step {s.index}: {s.sub_question} ({len(s.chunk_ids)} evidence chunk(s))"
            for s in steps
        )
        gaps_text = "\n".join(f"- {g}" for g in gaps) if gaps else "- None identified."
        context_str = "\n\n".join(context_blocks)

        system_prompt = (
            "You are an expert Deep Research Analyst writing a strictly grounded Markdown dossier.\n"
            "Rules:\n"
            "1. Rely SOLELY on facts directly present in the numbered Evidence Sources below.\n"
            "2. Cite every factual claim inline using brackets matching source numbers, e.g. [1] or [1][3].\n"
            "3. Never fabricate citations or extrapolate beyond the sources.\n"
            "4. Use these exact Markdown sections:\n"
            "   # Deep Research: <Topic>\n"
            "   ## Executive Summary\n"
            "   ## Key Findings by Sub-Question\n"
            "   ## Cross-Source Synthesis & Contradictions\n"
            "   ## Evidence Gaps & Confidence\n"
            "   ## Recommended Next Steps\n"
        )
        user_prompt = (
            f"Research Topic: {topic}\n\n"
            f"Sub-Questions Investigated:\n{steps_summary}\n\n"
            f"Detected Coverage Gaps:\n{gaps_text}\n\n"
            f"Evidence Sources:\n{context_str}\n\n"
            "Write the full grounded Deep Research dossier now:"
        )
        llm_md = self.rag._post_ollama_chat(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            timeout=app_config.DEEP_RESEARCH_TIMEOUT,
        )
        if llm_md and "##" in llm_md:
            return llm_md

        # Deterministic offline fallback compiling structured extractive findings with [1]..[K] citations
        chunk_to_cnum = {ch.id: num for num, (ch, _) in citation_reference_map.items()}
        lines: List[str] = [
            f"# Deep Research: {topic}",
            "",
            "## Executive Summary",
            (
                f"Synthesized across **{len(steps)}** investigative sub-questions and "
                f"**{len(ranked_evidence)}** unique grounded evidence passages from "
                f"**{len({src.id for _, (_, src) in citation_reference_map.items() if src})}** source(s)."
            ),
            "",
            "## Key Findings by Sub-Question",
        ]
        for step in steps:
            lines.append(f"### {step.index}. {step.sub_question}")
            matched_nums = [chunk_to_cnum[cid] for cid in step.chunk_ids if cid in chunk_to_cnum]
            if not matched_nums:
                lines.append("- No direct supporting evidence retrieved for this sub-question.")
            else:
                for num in matched_nums[:3]:
                    ch, src = citation_reference_map[num]
                    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", ch.text) if s.strip()]
                    excerpt = " ".join(sentences[:2]) if sentences else " ".join(ch.text.split())[:220]
                    src_title = src.title if src else "Source"
                    lines.append(f"- **{src_title}** (p.{ch.page_number or 1}): {excerpt} [{num}]")
            lines.append("")

        lines.extend([
            "## Cross-Source Synthesis & Contradictions",
            f"- Top evidence clusters span {len(ranked_evidence)} passages with calibrated hybrid scores from "
            f"{ranked_evidence[-1][1]:.2f} to {ranked_evidence[0][1]:.2f}.",
            "",
            "## Evidence Gaps & Confidence",
        ])
        if gaps:
            for g in gaps:
                lines.append(f"- {g}")
        else:
            lines.append("- All planned sub-questions achieved multi-passage coverage across notebook sources.")

        lines.extend([
            "",
            "## Recommended Next Steps",
            "- Review cited passages below for primary-source verification, or add targeted PDFs/URLs for any listed gaps.",
        ])
        return "\n".join(lines)

    @staticmethod
    def _extract_executive_summary(report_md: str, fallback_topic: str) -> str:
        match = re.search(
            r"##\s+Executive Summary\s+(.*?)(?:\n##\s+|\Z)",
            report_md,
            re.DOTALL | re.IGNORECASE,
        )
        if match:
            clean = " ".join(match.group(1).strip().split())
            return clean[:320] + ("..." if len(clean) > 320 else "")
        return f"Grounded multi-hop research dossier for {fallback_topic}."

    @staticmethod
    def format_full_markdown(report: ResearchReport) -> str:
        """Returns report Markdown with appended Verified References block."""
        full_md = report.report_markdown.rstrip()
        if report.citations:
            ref_lines = ["", "---", "", "## Grounded References"]
            for c in report.citations:
                page = f" (Page {c.page_number})" if c.page_number else ""
                ref_lines.append(f"- **[{c.number}]** {c.source_title}{page}: \"{c.snippet}\"")
            full_md = full_md + "\n" + "\n".join(ref_lines)
        return full_md + "\n"

    def export_markdown(self, report: ResearchReport, output_path: Optional[Path] = None) -> Path:
        """Exports the Deep Research dossier + references to a Markdown file."""
        target = Path(output_path) if output_path else safe_export_path(
            app_config.SLIDES_DIR,
            f"Deep_Research_{report.topic}",
            report.id,
            ".md",
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(self.format_full_markdown(report), encoding="utf-8")
        return target

    def export_pdf(self, report: ResearchReport, output_path: Optional[Path] = None) -> Path:
        """Exports the Deep Research dossier to formatted PDF reusing StudioNoteGenerator."""
        target = Path(output_path) if output_path else safe_export_path(
            app_config.SLIDES_DIR,
            f"Deep_Research_{report.topic}",
            report.id,
            ".pdf",
        )
        note_adapter = StudioNote(
            id=report.id,
            notebook_id=report.notebook_id,
            kind="briefing",
            title=f"Deep Research: {report.topic}",
            content_markdown=self.format_full_markdown(report).rstrip(),
        )
        return self.studio.export_pdf(note_adapter, output_path=target)
