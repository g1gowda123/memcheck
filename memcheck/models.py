"""Data models for MemCheck capsules, provenance, assertions, and verdicts."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


class TrustTier(str, Enum):
    PROPOSED = "proposed"
    RATIFIED = "ratified"
    DEPRECATED = "deprecated"


class VerdictStatus(str, Enum):
    CURRENT = "CURRENT"
    STALE = "STALE"
    DANGLING = "DANGLING"
    CONTRADICTED = "CONTRADICTED"
    UNVERIFIED = "UNVERIFIED"


@dataclass(frozen=True)
class Provenance:
    """Origin metadata for a memory capsule."""

    commit_sha: str
    author: str
    as_of: str
    file_hashes: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Assertion:
    """Executable act-time assertion bound to repository state."""

    type: str
    target: str
    params: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class MemoryCapsule:
    """Structured memory unit: claim + provenance + executable assertion."""

    id: str
    claim: str
    provenance: Provenance
    assertion: Assertion | None = None
    trust_tier: TrustTier = TrustTier.PROPOSED
    supersedes: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MemoryCapsule:
        prov_data = data["provenance"]
        provenance = Provenance(
            commit_sha=prov_data["commit_sha"],
            author=prov_data["author"],
            as_of=prov_data["as_of"],
            file_hashes=dict(prov_data.get("file_hashes", {})),
        )
        raw_assertion = data.get("assertion")
        assertion = (
            Assertion(
                type=raw_assertion["type"],
                target=raw_assertion["target"],
                params=dict(raw_assertion.get("params", {})),
            )
            if raw_assertion
            else None
        )
        return cls(
            id=data["id"],
            claim=data["claim"],
            provenance=provenance,
            assertion=assertion,
            trust_tier=TrustTier(data.get("trust_tier", TrustTier.PROPOSED.value)),
            supersedes=data.get("supersedes"),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class VerificationResult:
    """Deterministic act-time verification output for a single capsule."""

    capsule_id: str
    status: VerdictStatus
    reason: str
    commit_sha: str
    evidence: dict[str, Any] = field(default_factory=dict)
    cached: bool = False


class CapsuleStore:
    """JSON-backed local store for MemoryCapsules (mirrors Meko datapack schema)."""

    def __init__(self, capsules: list[MemoryCapsule] | None = None) -> None:
        self.capsules: list[MemoryCapsule] = list(capsules or [])

    @classmethod
    def load(cls, path: Path) -> CapsuleStore:
        payload = json.loads(path.read_text(encoding="utf-8"))
        items = payload.get("capsules", payload) if isinstance(payload, dict) else payload
        return cls([MemoryCapsule.from_dict(item) for item in items])

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {"capsules": [c.to_dict() for c in self.capsules]}
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
