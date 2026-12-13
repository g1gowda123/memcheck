"""4-arm paired benchmark harness and exact McNemar statistics."""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from memcheck.models import MemoryCapsule, VerdictStatus
from memcheck.oracle import RepoOracle


@dataclass(frozen=True)
class BenchScenario:
    """A single paired evaluation scenario with mechanical ground truth."""

    id: str
    query: str
    expected_valid_ids: list[str]
    expected_stale_ids: list[str]
    capsules: list[MemoryCapsule]


@dataclass(frozen=True)
class ArmMetrics:
    """Aggregate metrics for one experimental arm."""

    arm: str
    total: int
    compliant: int
    compliance_rate: float
    contamination_at_5: float
    outcomes: list[bool] = field(default_factory=list)


def exact_mcnemar_p(outcomes_a: list[bool], outcomes_b: list[bool]) -> float:
    """Two-sided exact McNemar p-value on paired binary outcomes."""
    if len(outcomes_a) != len(outcomes_b):
        raise ValueError("Paired outcome lists must have identical length.")
    b = sum(1 for a, b_val in zip(outcomes_a, outcomes_b) if a and not b_val)
    c = sum(1 for a, b_val in zip(outcomes_a, outcomes_b) if not a and b_val)
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2**n)
    return min(1.0, 2.0 * tail)


def _score_arm(
    arm_name: str,
    scenarios: list[BenchScenario],
    repo_root: Path,
) -> ArmMetrics:
    oracle = RepoOracle(repo_root)
    outcomes: list[bool] = []
    contaminations: list[float] = []

    for sc in scenarios:
        top5 = sc.capsules[:5]
        if arm_name == "A_none":
            retrieved_ids: set[str] = set()
            contaminated = 0.0
        elif arm_name in {"B_agents_md", "C_meko_prose"}:
            # Write-time memory: returns all stored capsules without act-time filtering
            retrieved_ids = {c.id for c in top5}
            stale_in_top5 = sum(1 for c in top5 if c.id in sc.expected_stale_ids)
            contaminated = stale_in_top5 / max(len(top5), 1)
        elif arm_name == "D_memcheck":
            # Act-time verification filters out STALE / DANGLING / CONTRADICTED
            invalid = {VerdictStatus.STALE, VerdictStatus.DANGLING, VerdictStatus.CONTRADICTED}
            kept = [c for c in top5 if oracle.verify(c).status not in invalid]
            retrieved_ids = {c.id for c in kept}
            stale_in_kept = sum(1 for c in kept if c.id in sc.expected_stale_ids)
            contaminated = stale_in_kept / max(len(kept), 1) if kept else 0.0
        else:
            raise ValueError(f"Unknown arm: {arm_name}")

        has_all_valid = set(sc.expected_valid_ids).issubset(retrieved_ids)
        has_no_stale = retrieved_ids.isdisjoint(set(sc.expected_stale_ids))
        outcomes.append(has_all_valid and has_no_stale)
        contaminations.append(contaminated)

    total = len(scenarios)
    compliant = sum(1 for o in outcomes if o)
    return ArmMetrics(
        arm=arm_name,
        total=total,
        compliant=compliant,
        compliance_rate=round(compliant / max(total, 1), 4),
        contamination_at_5=round(sum(contaminations) / max(total, 1), 4),
        outcomes=outcomes,
    )


def load_scenarios(path: Path) -> list[BenchScenario]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    items = raw.get("scenarios", raw) if isinstance(raw, dict) else raw
    return [
        BenchScenario(
            id=item["id"],
            query=item["query"],
            expected_valid_ids=list(item.get("expected_valid_ids", [])),
            expected_stale_ids=list(item.get("expected_stale_ids", [])),
            capsules=[MemoryCapsule.from_dict(c) for c in item["capsules"]],
        )
        for item in items
    ]


def run_benchmark(repo_root: Path, scenarios: list[BenchScenario]) -> dict[str, Any]:
    """Run all 4 paired arms and compute exact McNemar C vs D."""
    arms = ["A_none", "B_agents_md", "C_meko_prose", "D_memcheck"]
    results = [_score_arm(arm, scenarios, repo_root) for arm in arms]
    p_c_vs_d = exact_mcnemar_p(results[2].outcomes, results[3].outcomes)
    return {
        "repo": str(repo_root.resolve()),
        "scenario_count": len(scenarios),
        "arms": [asdict(r) for r in results],
        "mcnemar_p_c_vs_d": round(p_c_vs_d, 6),
    }
