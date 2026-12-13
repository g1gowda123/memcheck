"""Diff-aware PR/pre-commit gate and trace-backed decision receipts."""

from __future__ import annotations

import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from memcheck.models import MemoryCapsule, TrustTier, VerdictStatus, VerificationResult
from memcheck.oracle import RepoOracle


@dataclass(frozen=True)
class DiffInfo:
    """Summary of workspace or staged git changes."""

    changed_files: list[str]
    diff_text: str
    base_ref: str = "HEAD"


@dataclass(frozen=True)
class DecisionReceipt:
    """Auditable receipt explaining why a change was allowed or blocked."""

    decision: str  # "ALLOW" or "BLOCK"
    commit_sha: str
    changed_files: list[str]
    blocked_reasons: list[str] = field(default_factory=list)
    stale_warnings: list[str] = field(default_factory=list)
    checked_capsules: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def extract_git_diff(
    repo_root: Path,
    *,
    staged: bool = False,
    base_ref: str = "HEAD",
) -> DiffInfo:
    """Extract changed file paths and unified diff from a git repository."""
    cmd_base = ["git", "-C", str(repo_root), "diff"]
    if staged:
        cmd_base.append("--cached")
    else:
        cmd_base.append(base_ref)

    names_proc = subprocess.run(
        [*cmd_base, "--name-only"],
        check=False,
        capture_output=True,
        text=True,
    )
    diff_proc = subprocess.run(
        cmd_base,
        check=False,
        capture_output=True,
        text=True,
    )
    files = [line.strip() for line in names_proc.stdout.splitlines() if line.strip()]
    return DiffInfo(changed_files=files, diff_text=diff_proc.stdout, base_ref=base_ref)


def _is_relevant(capsule: MemoryCapsule, changed_files: set[str]) -> bool:
    if capsule.assertion is not None and capsule.assertion.target in changed_files:
        return True
    return any(path in capsule.claim for path in changed_files)


def evaluate_gate(
    repo_root: Path,
    capsules: list[MemoryCapsule],
    diff: DiffInfo,
    *,
    cited_ids: list[str] | None = None,
) -> DecisionReceipt:
    """Evaluate workspace changes against live-verified memory capsules."""
    oracle = RepoOracle(repo_root)
    results: list[VerificationResult] = oracle.audit(capsules)
    commit_sha = results[0].commit_sha if results else oracle.repo_state_key()[0]

    changed_set = set(diff.changed_files)
    cited_set = set(cited_ids or [])

    blocked_reasons: list[str] = []
    stale_warnings: list[str] = []
    checked: list[dict[str, Any]] = []

    failing = {VerdictStatus.STALE, VerdictStatus.DANGLING, VerdictStatus.CONTRADICTED}

    for cap, res in zip(capsules, results):
        relevant = _is_relevant(cap, changed_set)
        cited = cap.id in cited_set

        checked.append(
            {
                "capsule_id": cap.id,
                "claim": cap.claim,
                "trust_tier": cap.trust_tier.value,
                "status": res.status.value,
                "reason": res.reason,
                "relevant": relevant,
                "cited": cited,
            }
        )

        if res.status not in failing:
            continue

        if cited:
            blocked_reasons.append(
                f"Cited memory '{cap.id}' is {res.status.value}: {res.reason}"
            )
        elif relevant and cap.trust_tier == TrustTier.RATIFIED:
            blocked_reasons.append(
                f"Change touches '{cap.assertion.target if cap.assertion else ''}' "
                f"and violates ratified rule '{cap.id}' ({res.status.value}): {res.reason}"
            )
        else:
            stale_warnings.append(
                f"Memory '{cap.id}' is {res.status.value}: {res.reason}"
            )

    decision = "BLOCK" if blocked_reasons else "ALLOW"
    return DecisionReceipt(
        decision=decision,
        commit_sha=commit_sha,
        changed_files=list(diff.changed_files),
        blocked_reasons=blocked_reasons,
        stale_warnings=stale_warnings,
        checked_capsules=checked,
    )
