"""Deterministic, dependency-free capsule retrieval shared by backend and benchmark."""

from __future__ import annotations

import re

from memcheck.models import MemoryCapsule

_TOKEN_RE = re.compile(r"[a-z0-9_]+")


def tokenize(text: str) -> set[str]:
    """Tokenize text into lowercase alphanumeric/underscore tokens (len > 1)."""
    return {t for t in _TOKEN_RE.findall(text.lower()) if len(t) > 1}


def capsule_text(capsule: MemoryCapsule) -> str:
    """Return searchable text representation of a capsule."""
    parts = [capsule.claim]
    if capsule.assertion is not None:
        parts.append(capsule.assertion.target)
        parts.extend(str(v) for v in capsule.assertion.params.values())
    return " ".join(parts)


def overlap_score(query: str, capsule: MemoryCapsule) -> float:
    """Compute query-term recall overlap in [0.0, 1.0]."""
    q_tokens = tokenize(query)
    if not q_tokens:
        return 0.0
    c_tokens = tokenize(capsule_text(capsule))
    return round(len(q_tokens & c_tokens) / len(q_tokens), 4)


def rank_capsules(
    query: str,
    capsules: list[MemoryCapsule],
    limit: int | None = None,
) -> list[tuple[float, MemoryCapsule]]:
    """Rank matching capsules deterministically by (-overlap_score, id)."""
    scored = [(overlap_score(query, cap), cap) for cap in capsules]
    scored = [item for item in scored if item[0] > 0.0]
    scored.sort(key=lambda item: (-item[0], item[1].id))
    return scored[:limit] if limit is not None else scored
