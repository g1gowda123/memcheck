"""Meko REST/MCP adapter with deterministic local fallback and act-time verification."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

from memcheck.models import CapsuleStore, MemoryCapsule, VerdictStatus, VerificationResult
from memcheck.oracle import RepoOracle


@dataclass(frozen=True)
class MekoConfig:
    """Connection settings for local Apache-2.0 Meko or Meko Cloud."""

    base_url: str = "http://127.0.0.1:7777"
    api_key: str = ""
    datapack_id: str = "default"

    @classmethod
    def from_env(cls) -> MekoConfig:
        return cls(
            base_url=os.environ.get("MEKO_BASE_URL", "http://127.0.0.1:7777").rstrip("/"),
            api_key=os.environ.get("MEKO_API_KEY", ""),
            datapack_id=os.environ.get("MEKO_DATAPACK_ID", "default"),
        )


@dataclass(frozen=True)
class SearchHit:
    """A single retrieved memory capsule with act-time verification."""

    capsule: MemoryCapsule
    score: float
    verification: VerificationResult


@dataclass(frozen=True)
class VerifiedSearchResponse:
    """Act-time verified search output including match quality and shortfall info."""

    query: str
    match_quality: str  # "high" | "medium" | "low" | "empty"
    agent_hint: str
    hits: list[SearchHit] = field(default_factory=list)
    filtered_stale_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "match_quality": self.match_quality,
            "agent_hint": self.agent_hint,
            "filtered_stale_count": self.filtered_stale_count,
            "hits": [
                {
                    "capsule": h.capsule.to_dict(),
                    "score": h.score,
                    "verification": asdict(h.verification),
                }
                for h in self.hits
            ],
        }


class MekoBackend(Protocol):
    """Minimal interface shared by local offline store and live Meko REST API."""

    def add_capsule(self, capsule: MemoryCapsule) -> dict[str, Any]: ...
    def search_capsules(self, query: str, limit: int = 5) -> dict[str, Any]: ...


class LocalCapsuleBackend:
    """Offline/test backend over CapsuleStore with simple token-overlap scoring."""

    def __init__(self, store_path: Path) -> None:
        self.store_path = store_path
        self.store = CapsuleStore.load(store_path) if store_path.exists() else CapsuleStore()

    def add_capsule(self, capsule: MemoryCapsule) -> dict[str, Any]:
        self.store.capsules = [c for c in self.store.capsules if c.id != capsule.id]
        self.store.capsules.append(capsule)
        self.store.save(self.store_path)
        return {"status": "ok", "id": capsule.id}

    def search_capsules(self, query: str, limit: int = 5) -> dict[str, Any]:
        q_tokens = {t for t in re.findall(r"[a-z0-9_]+", query.lower()) if len(t) > 1}
        scored: list[tuple[float, MemoryCapsule]] = []
        for cap in self.store.capsules:
            c_tokens = set(re.findall(r"[a-z0-9_]+", cap.claim.lower()))
            if cap.assertion is not None:
                c_tokens.update(re.findall(r"[a-z0-9_]+", cap.assertion.target.lower()))
            overlap = len(q_tokens & c_tokens)
            score = overlap / max(len(q_tokens), 1) if q_tokens else 0.0
            if overlap > 0:
                scored.append((round(score, 4), cap))
        scored.sort(key=lambda item: item[0], reverse=True)
        top = scored[:limit]
        if not top:
            quality = "empty"
            hint = "No matching memories found; do not assume absence of repo conventions."
        elif top[0][0] >= 0.5:
            quality = "high"
            hint = "Strong match found; verify assertions against live repo before acting."
        else:
            quality = "low"
            hint = "Weak match only; check knowledge base or inspect repository directly."
        return {
            "match_quality": quality,
            "agent_hint": hint,
            "results": [{"score": s, "capsule": c.to_dict()} for s, c in top],
        }


class MekoRestBackend:
    """HTTP client for Meko /api/v1 endpoints (local binary or Meko Cloud)."""

    def __init__(self, config: MekoConfig | None = None, timeout_s: float = 10.0) -> None:
        self.config = config or MekoConfig.from_env()
        self.timeout_s = timeout_s

    def status(self) -> dict[str, Any]:
        return self._request("GET", "/api/v1/status")

    def add_capsule(self, capsule: MemoryCapsule) -> dict[str, Any]:
        payload = {
            "datapack_id": self.config.datapack_id,
            "content": capsule.claim,
            "metadata": capsule.to_dict(),
        }
        return self._request("POST", "/api/v1/memories", payload)

    def search_capsules(self, query: str, limit: int = 5) -> dict[str, Any]:
        payload = {
            "datapack_id": self.config.datapack_id,
            "query": query,
            "limit": limit,
        }
        return self._request("POST", "/api/v1/context/search", payload)

    def _request(
        self, method: str, path: str, body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        url = f"{self.config.base_url}{path}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Meko API {method} {path} failed ({exc.code}): {detail}") from exc


def search_verified(
    repo_root: Path,
    query: str,
    backend: MekoBackend,
    *,
    limit: int = 5,
    include_stale: bool = False,
) -> VerifiedSearchResponse:
    """Retrieve candidate memories from Meko and bind validity at act time."""
    raw = backend.search_capsules(query, limit=limit)
    oracle = RepoOracle(repo_root)

    hits: list[SearchHit] = []
    filtered_stale = 0
    invalid_statuses = {VerdictStatus.STALE, VerdictStatus.DANGLING, VerdictStatus.CONTRADICTED}

    for item in raw.get("results", []):
        cap = MemoryCapsule.from_dict(item["capsule"])
        ver = oracle.verify(cap)
        if ver.status in invalid_statuses and not include_stale:
            filtered_stale += 1
            continue
        hits.append(SearchHit(capsule=cap, score=float(item.get("score", 0.0)), verification=ver))

    quality = str(raw.get("match_quality", "empty" if not hits else "medium"))
    hint = str(raw.get("agent_hint", ""))
    if filtered_stale > 0 and not hits:
        quality = "empty"
        hint = (
            f"All {filtered_stale} retrieved candidate(s) were invalidated against "
            "current repo state; do not apply stale rules."
        )

    return VerifiedSearchResponse(
        query=query,
        match_quality=quality,
        agent_hint=hint,
        hits=hits,
        filtered_stale_count=filtered_stale,
    )
