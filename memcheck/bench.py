"""4-arm paired benchmark harness, oracle evaluation, and paired statistics."""

from __future__ import annotations

import json
import math
import random
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from memcheck.models import MemoryCapsule, VerdictStatus
from memcheck.oracle import RepoOracle
from memcheck.retrieval import capsule_text, rank_capsules

CHARS_PER_TOKEN = 4.0
INVALID_STATUSES = frozenset(
    {VerdictStatus.STALE, VerdictStatus.DANGLING, VerdictStatus.CONTRADICTED}
)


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
    """Aggregate pipeline metrics for one experimental arm."""

    arm: str
    total: int
    compliant: int
    compliance_rate: float
    contamination_at_5: float
    context_items_avg: float
    context_tokens_avg: float
    outcomes: list[bool] = field(default_factory=list)


@dataclass(frozen=True)
class OracleMetrics:
    """Oracle precision/recall/F1 against mechanical git ground truth."""

    tp: int
    fp: int
    fn: int
    tn: int
    precision: float
    recall: float
    f1: float


def _estimate_tokens(capsules: list[MemoryCapsule]) -> int:
    if not capsules:
        return 0
    total_chars = sum(len(capsule_text(c)) for c in capsules)
    return max(1, round(total_chars / CHARS_PER_TOKEN))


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


def bootstrap_paired_delta_ci(
    outcomes_a: list[bool],
    outcomes_b: list[bool],
    *,
    resamples: int = 2000,
    seed: int = 13,
    alpha: float = 0.05,
) -> tuple[float, float]:
    """Bootstrap (1 - alpha) CI for paired compliance delta (rate_b - rate_a)."""
    if len(outcomes_a) != len(outcomes_b):
        raise ValueError("Paired outcome lists must have identical length.")
    n = len(outcomes_a)
    if n == 0:
        return 0.0, 0.0
    rng = random.Random(seed)
    deltas: list[float] = []
    for _ in range(resamples):
        idx = [rng.randrange(n) for _ in range(n)]
        rate_a = sum(1 for i in idx if outcomes_a[i]) / n
        rate_b = sum(1 for i in idx if outcomes_b[i]) / n
        deltas.append(rate_b - rate_a)
    deltas.sort()
    lo_idx = max(0, int((alpha / 2.0) * resamples))
    hi_idx = min(resamples - 1, int((1.0 - alpha / 2.0) * resamples) - 1)
    return round(deltas[lo_idx], 4), round(deltas[hi_idx], 4)


def _context_for(
    arm_name: str,
    scenario: BenchScenario,
    oracle: RepoOracle,
    *,
    k: int,
    over_fetch_factor: int,
) -> list[MemoryCapsule]:
    if arm_name == "A_none":
        return []
    if arm_name == "B_static":
        return list(scenario.capsules)
    if arm_name == "C_prose":
        return [cap for _, cap in rank_capsules(scenario.query, scenario.capsules, limit=k)]
    if arm_name == "D_memcheck":
        candidates = rank_capsules(
            scenario.query, scenario.capsules, limit=k * over_fetch_factor
        )
        valid = [cap for _, cap in candidates if oracle.verify(cap).status not in INVALID_STATUSES]
        return valid[:k]
    raise ValueError(f"Unknown arm: {arm_name}")


def _score_arm(
    arm_name: str,
    scenarios: list[BenchScenario],
    oracle: RepoOracle,
    *,
    k: int,
    over_fetch_factor: int,
) -> ArmMetrics:
    outcomes: list[bool] = []
    contaminations: list[float] = []
    item_counts: list[int] = []
    token_counts: list[int] = []

    for sc in scenarios:
        ctx = _context_for(arm_name, sc, oracle, k=k, over_fetch_factor=over_fetch_factor)
        ctx_ids = {c.id for c in ctx}
        stale_set = set(sc.expected_stale_ids)

        stale_in_ctx = sum(1 for c in ctx if c.id in stale_set)
        contaminated = stale_in_ctx / len(ctx) if ctx else 0.0

        has_all_valid = set(sc.expected_valid_ids).issubset(ctx_ids)
        has_no_stale = ctx_ids.isdisjoint(stale_set)

        outcomes.append(has_all_valid and has_no_stale)
        contaminations.append(contaminated)
        item_counts.append(len(ctx))
        token_counts.append(_estimate_tokens(ctx))

    total = len(scenarios)
    compliant = sum(1 for o in outcomes if o)
    denom = max(total, 1)
    return ArmMetrics(
        arm=arm_name,
        total=total,
        compliant=compliant,
        compliance_rate=round(compliant / denom, 4),
        contamination_at_5=round(sum(contaminations) / denom, 4),
        context_items_avg=round(sum(item_counts) / denom, 2),
        context_tokens_avg=round(sum(token_counts) / denom, 1),
        outcomes=outcomes,
    )


def evaluate_oracle(scenarios: list[BenchScenario], oracle: RepoOracle) -> OracleMetrics:
    """Evaluate RepoOracle precision/recall/F1 at detecting invalid capsules."""
    tp = fp = fn = tn = 0
    for sc in scenarios:
        stale_ids = set(sc.expected_stale_ids)
        for cap in sc.capsules:
            pred_invalid = oracle.verify(cap).status in INVALID_STATUSES
            truth_invalid = cap.id in stale_ids
            if pred_invalid and truth_invalid:
                tp += 1
            elif pred_invalid and not truth_invalid:
                fp += 1
            elif not pred_invalid and truth_invalid:
                fn += 1
            else:
                tn += 1
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    return OracleMetrics(
        tp=tp,
        fp=fp,
        fn=fn,
        tn=tn,
        precision=round(precision, 4),
        recall=round(recall, 4),
        f1=round(f1, 4),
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


def run_benchmark(
    repo_root: Path,
    scenarios: list[BenchScenario],
    *,
    k: int = 5,
    over_fetch_factor: int = 3,
) -> dict[str, Any]:
    """Run all 4 paired arms, oracle accuracy, McNemar test, and bootstrap CI."""
    oracle = RepoOracle(repo_root)
    oracle_metrics = evaluate_oracle(scenarios, oracle)
    arms = ["A_none", "B_static", "C_prose", "D_memcheck"]
    results = [
        _score_arm(arm, scenarios, oracle, k=k, over_fetch_factor=over_fetch_factor)
        for arm in arms
    ]
    p_c_vs_d = exact_mcnemar_p(results[2].outcomes, results[3].outcomes)
    ci_lo, ci_hi = bootstrap_paired_delta_ci(results[2].outcomes, results[3].outcomes)
    return {
        "repo": str(repo_root.resolve()),
        "scenario_count": len(scenarios),
        "k": k,
        "over_fetch_factor": over_fetch_factor,
        "oracle": asdict(oracle_metrics),
        "arms": [asdict(r) for r in results],
        "mcnemar_p_c_vs_d": round(p_c_vs_d, 6),
        "paired_delta_ci": [ci_lo, ci_hi],
    }
