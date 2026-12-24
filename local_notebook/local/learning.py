"""Notebook-local contextual Thompson sampling for hybrid search."""
from __future__ import annotations

import random
import re
import uuid
from dataclasses import dataclass
from typing import Optional

from local_notebook import config
from local_notebook.models import RetrievalDecision

# Each pair is (semantic, keyword). Respect configured weights for the baseline.
WEIGHTS = {
    "default": (config.HYBRID_DENSE_WEIGHT, config.HYBRID_SPARSE_WEIGHT),
    "semantic": (0.85, 0.15),
    "balanced": (0.50, 0.50),
    "keyword": (0.25, 0.75),
}

RULES = (
    ("comparison", r"\b(compare|compared|comparison|contrast|versus|vs|differences?|differ|similarities)\b"),
    ("summary", r"\b(summari[sz]e|summary|overview|recap|main ideas?|key (?:points|findings)|tldr)\b"),
    ("explanatory", r"\b(explain|why|how|describe|clarify|elaborate|walk me through)\b"),
)


def classify(question: str) -> str:
    return next((name for name, pattern in RULES if re.search(pattern, question, re.I)), "factual")


def choose(counts: dict[str, tuple[int, int]], rng=random) -> str:
    """Counts are (helpful, unhelpful). Unrated answers never change the policy."""
    if not counts:
        return "default"

    def sample(strategy: str) -> float:
        wins, losses = counts.get(strategy, (0, 0))
        return rng.betavariate(1 + wins, 1 + losses)

    return max(WEIGHTS, key=sample)


@dataclass
class RetrievalContext:
    """One query only. No decision is issued for keyword-only fallback."""
    category: str
    decision: Optional[RetrievalDecision] = None

    def select(self, counts: dict[str, tuple[int, int]]) -> tuple[float, float]:
        strategy = choose(counts)
        self.decision = RetrievalDecision(
            answer_id=uuid.uuid4().hex, category=self.category, strategy=strategy
        )
        return WEIGHTS[strategy]
