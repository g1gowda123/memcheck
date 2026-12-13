"""Capsule lifecycle: propose, ratify (with live check), supersede, and health."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from memcheck.models import (
    Assertion,
    CapsuleStore,
    MemoryCapsule,
    Provenance,
    TrustTier,
    VerdictStatus,
)
from memcheck.oracle import RepoOracle


@dataclass(frozen=True)
class MemoryHealth:
    """Summary of memory store currency and assertion coverage."""

    total: int
    with_assertions: int
    ratified: int
    current: int
    invalid: int
    unverified: int
    assertion_coverage_pct: float
    stale_rate_pct: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def propose_capsule(
    repo_root: Path,
    capsule_id: str,
    claim: str,
    author: str,
    assertion: Assertion | None = None,
    supersedes: str | None = None,
) -> MemoryCapsule:
    """Create a PROPOSED capsule pinned to the current repository commit."""
    commit_sha, _ = RepoOracle(repo_root).repo_state_key()
    return MemoryCapsule(
        id=capsule_id,
        claim=claim,
        provenance=Provenance(
            commit_sha=commit_sha,
            author=author,
            as_of=datetime.now(timezone.utc).isoformat(),
        ),
        assertion=assertion,
        trust_tier=TrustTier.PROPOSED,
        supersedes=supersedes,
    )


def ratify_capsule(
    repo_root: Path,
    store: CapsuleStore,
    capsule_id: str,
) -> MemoryCapsule:
    """Promote a capsule to RATIFIED only if its assertion passes right now."""
    oracle = RepoOracle(repo_root)
    updated: list[MemoryCapsule] = []
    target_cap: MemoryCapsule | None = None

    for cap in store.capsules:
        if cap.id != capsule_id:
            updated.append(cap)
            continue
        ver = oracle.verify(cap)
        if cap.assertion is not None and ver.status != VerdictStatus.CURRENT:
            raise ValueError(
                f"Cannot ratify '{capsule_id}': assertion failed ({ver.status.value}: {ver.reason})"
            )
        target_cap = MemoryCapsule(
            id=cap.id,
            claim=cap.claim,
            provenance=cap.provenance,
            assertion=cap.assertion,
            trust_tier=TrustTier.RATIFIED,
            supersedes=cap.supersedes,
        )
        updated.append(target_cap)

    if target_cap is None:
        raise KeyError(f"Capsule '{capsule_id}' not found in store.")
    store.capsules = updated
    return target_cap


def supersede_capsule(
    repo_root: Path,
    store: CapsuleStore,
    old_id: str,
    new_id: str,
    new_claim: str,
    author: str,
    new_assertion: Assertion | None = None,
    *,
    ratify: bool = True,
) -> MemoryCapsule:
    """Deprecate an outdated capsule and record its replacement."""
    found_old = False
    new_list: list[MemoryCapsule] = []
    for cap in store.capsules:
        if cap.id == old_id:
            found_old = True
            new_list.append(
                MemoryCapsule(
                    id=cap.id,
                    claim=cap.claim,
                    provenance=cap.provenance,
                    assertion=cap.assertion,
                    trust_tier=TrustTier.DEPRECATED,
                    supersedes=cap.supersedes,
                )
            )
        else:
            new_list.append(cap)

    if not found_old:
        raise KeyError(f"Cannot supersede missing capsule '{old_id}'.")

    replacement = propose_capsule(
        repo_root,
        new_id,
        new_claim,
        author,
        assertion=new_assertion,
        supersedes=old_id,
    )
    new_list.append(replacement)
    store.capsules = new_list
    if ratify:
        replacement = ratify_capsule(repo_root, store, new_id)
    return replacement


def compute_memory_health(repo_root: Path, capsules: list[MemoryCapsule]) -> MemoryHealth:
    """Compute aggregate currency and coverage metrics for a capsule list."""
    total = len(capsules)
    if total == 0:
        return MemoryHealth(0, 0, 0, 0, 0, 0, 0.0, 0.0)

    results = RepoOracle(repo_root).audit(capsules)
    with_assertions = sum(1 for c in capsules if c.assertion is not None)
    ratified = sum(1 for c in capsules if c.trust_tier == TrustTier.RATIFIED)
    current = sum(1 for r in results if r.status == VerdictStatus.CURRENT)
    invalid = sum(
        1
        for r in results
        if r.status in {VerdictStatus.STALE, VerdictStatus.DANGLING, VerdictStatus.CONTRADICTED}
    )
    unverified = sum(1 for r in results if r.status == VerdictStatus.UNVERIFIED)
    return MemoryHealth(
        total=total,
        with_assertions=with_assertions,
        ratified=ratified,
        current=current,
        invalid=invalid,
        unverified=unverified,
        assertion_coverage_pct=round(100.0 * with_assertions / total, 2),
        stale_rate_pct=round(100.0 * invalid / total, 2),
    )
