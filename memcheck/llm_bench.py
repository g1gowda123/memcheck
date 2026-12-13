"""LLM-in-the-loop 4-arm paired benchmark via Strata (Qwen 4 35B)."""

from __future__ import annotations

import json
import time
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

from memcheck.bench import (
    BenchScenario,
    _context_for,
    bootstrap_paired_delta_ci,
    exact_mcnemar_p,
)
from memcheck.models import MemoryCapsule
from memcheck.oracle import RepoOracle
from memcheck.reviewer import StrataConfig

CompletionFn = Callable[[str, StrataConfig], dict[str, Any]]


@dataclass(frozen=True)
class LlmArmResult:
    """Aggregate LLM-in-the-loop metrics for one experimental arm."""

    arm: str
    total: int
    compliant: int
    compliance_rate: float
    stale_adoption_rate: float
    avg_prompt_tokens: float
    avg_completion_tokens: float
    avg_latency_ms: float
    outcomes: list[bool]


def _default_strata_call(prompt: str, config: StrataConfig) -> dict[str, Any]:
    url = f"{config.base_url}/chat/completions"
    payload = {
        "model": config.model,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are a coding assistant. Answer concisely using the provided "
                    "project memories. Name the exact current symbol or file to use."
                ),
            },
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.0,
        "max_tokens": 160,
    }
    headers = {"Content-Type": "application/json"}
    if config.api_key:
        headers["Authorization"] = f"Bearer {config.api_key}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30.0) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _target_token(capsule: MemoryCapsule) -> str:
    if capsule.assertion is not None:
        sym = capsule.assertion.params.get("symbol")
        if sym:
            return str(sym)
        return capsule.assertion.target
    return capsule.id


def _build_prompt(query: str, context: list[MemoryCapsule]) -> str:
    if not context:
        ctx_block = "(no project memories retrieved)"
    else:
        ctx_block = "\n".join(f"- [{c.id}] {c.claim}" for c in context)
    return (
        f"Context memories:\n{ctx_block}\n\n"
        f"Question: {query}\n"
        "Respond with the exact symbol or file path to use."
    )


def run_llm_benchmark(
    repo_root: Path,
    scenarios: list[BenchScenario],
    *,
    strata_config: StrataConfig | None = None,
    completion_fn: CompletionFn | None = None,
    k: int = 5,
    over_fetch_factor: int = 3,
) -> dict[str, Any]:
    """Run all 4 paired arms through an LLM and score compliance + token cost."""
    cfg = strata_config or StrataConfig.from_env()
    call_fn = completion_fn or _default_strata_call
    oracle = RepoOracle(repo_root)
    arms = ["A_none", "B_static", "C_prose", "D_memcheck"]
    arm_results: list[LlmArmResult] = []

    for arm in arms:
        outcomes: list[bool] = []
        stale_adoptions: list[bool] = []
        prompt_toks: list[int] = []
        comp_toks: list[int] = []
        latencies: list[float] = []

        for sc in scenarios:
            ctx = _context_for(arm, sc, oracle, k=k, over_fetch_factor=over_fetch_factor)
            cap_by_id = {c.id: c for c in sc.capsules}
            prompt = _build_prompt(sc.query, ctx)

            t0 = time.perf_counter()
            raw = call_fn(prompt, cfg)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0

            answer = str(raw["choices"][0]["message"]["content"])
            usage = raw.get("usage") or {}
            prompt_toks.append(int(usage.get("prompt_tokens", max(1, len(prompt) // 4))))
            comp_toks.append(int(usage.get("completion_tokens", max(1, len(answer) // 4))))
            latencies.append(elapsed_ms)

            valid_tokens = [_target_token(cap_by_id[vid]) for vid in sc.expected_valid_ids if vid in cap_by_id]
            stale_tokens = [_target_token(cap_by_id[sid]) for sid in sc.expected_stale_ids if sid in cap_by_id]

            mentions_valid = all(tok in answer for tok in valid_tokens) if valid_tokens else False
            adopts_stale = any(tok in answer for tok in stale_tokens)
            outcomes.append(mentions_valid and not adopts_stale)
            stale_adoptions.append(adopts_stale)

        total = len(scenarios)
        denom = max(total, 1)
        compliant = sum(1 for o in outcomes if o)
        arm_results.append(
            LlmArmResult(
                arm=arm,
                total=total,
                compliant=compliant,
                compliance_rate=round(compliant / denom, 4),
                stale_adoption_rate=round(sum(1 for s in stale_adoptions if s) / denom, 4),
                avg_prompt_tokens=round(sum(prompt_toks) / denom, 1),
                avg_completion_tokens=round(sum(comp_toks) / denom, 1),
                avg_latency_ms=round(sum(latencies) / denom, 1),
                outcomes=outcomes,
            )
        )

    p_c_vs_d = exact_mcnemar_p(arm_results[2].outcomes, arm_results[3].outcomes)
    ci_lo, ci_hi = bootstrap_paired_delta_ci(arm_results[2].outcomes, arm_results[3].outcomes)
    return {
        "repo": str(repo_root.resolve()),
        "model": cfg.model,
        "scenario_count": len(scenarios),
        "arms": [asdict(r) for r in arm_results],
        "mcnemar_p_c_vs_d": round(p_c_vs_d, 6),
        "paired_delta_ci": [ci_lo, ci_hi],
    }
