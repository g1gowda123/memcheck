"""Tests for SQLiteRegistry, retrieval, oracle eval, bootstrap CI, and 4-arm benchmark."""

from __future__ import annotations

import json
from pathlib import Path

from memcheck.bench import (
    bootstrap_paired_delta_ci,
    exact_mcnemar_p,
    load_scenarios,
    run_benchmark,
)
from memcheck.cli import main as cli_main
from memcheck.gate import DecisionReceipt
from memcheck.models import Assertion, MemoryCapsule, Provenance, VerdictStatus, VerificationResult
from memcheck.registry import SQLiteRegistry
from memcheck.retrieval import overlap_score, rank_capsules


def test_sqlite_registry_roundtrip(tmp_path: Path) -> None:
    db_path = tmp_path / "registry.db"
    reg = SQLiteRegistry(db_path)
    try:
        cap = MemoryCapsule(
            id="c1",
            claim="Keep TokenService in auth.py",
            provenance=Provenance("sha1", "agent-a", "2026-12-13T00:00:00Z"),
            assertion=Assertion("symbol_exists", "auth.py", {"symbol": "TokenService"}),
        )
        reg.upsert_capsule(cap)
        reg.record_verification(
            VerificationResult(
                capsule_id="c1",
                status=VerdictStatus.CURRENT,
                reason="Found",
                commit_sha="sha1",
            )
        )
        reg.record_receipt(
            DecisionReceipt(
                decision="BLOCK",
                commit_sha="sha1",
                changed_files=["auth.py"],
                blocked_reasons=["Cited stale rule"],
            )
        )
        summary = reg.health_summary()
        assert summary == {"capsules": 1, "receipts": 1, "blocked_receipts": 1}
        receipts = reg.list_receipts(limit=5)
        assert len(receipts) == 1
        assert receipts[0]["decision"] == "BLOCK"
    finally:
        reg.close()


def test_retrieval_ranking_and_bootstrap_ci() -> None:
    c1 = MemoryCapsule(
        id="c1",
        claim="Use JwtAuth in auth.py",
        provenance=Provenance("sha", "a", "2026-12-13T00:00:00Z"),
        assertion=Assertion("symbol_exists", "auth.py", {"symbol": "JwtAuth"}),
    )
    c2 = MemoryCapsule(
        id="c2",
        claim="Use Router in routes.py",
        provenance=Provenance("sha", "a", "2026-12-13T00:00:00Z"),
        assertion=Assertion("symbol_exists", "routes.py", {"symbol": "Router"}),
    )
    assert overlap_score("JwtAuth auth.py", c1) > overlap_score("JwtAuth auth.py", c2)
    ranked = rank_capsules("JwtAuth auth.py", [c2, c1], limit=1)
    assert [c.id for _, c in ranked] == ["c1"]

    lo, hi = bootstrap_paired_delta_ci([False] * 6, [True] * 6)
    assert lo == 1.0 and hi == 1.0


def test_mcnemar_and_four_arm_benchmark_with_real_retrieval(tmp_path: Path, capsys) -> None:
    # Exact McNemar: 6 discordant pairs all favoring Arm D -> 2 * (1/64) = 0.03125
    p = exact_mcnemar_p([False] * 6, [True] * 6)
    assert abs(p - 0.03125) < 1e-6

    (tmp_path / "mod.py").write_text("def current_fn(): pass\n", encoding="utf-8")
    scenarios_data = {
        "scenarios": [
            {
                "id": f"s{i}",
                "query": "old_fn usage in mod.py",
                "expected_valid_ids": ["live"],
                "expected_stale_ids": ["dead"],
                "capsules": [
                    {
                        "id": "dead",
                        "claim": "Use old_fn in mod.py",
                        "provenance": {"commit_sha": "abc", "author": "a", "as_of": "2026-12-13T00:00:00Z"},
                        "assertion": {"type": "symbol_exists", "target": "mod.py", "params": {"symbol": "old_fn"}},
                    },
                    {
                        "id": "live",
                        "claim": "current_fn replaces old_fn in mod.py",
                        "provenance": {"commit_sha": "abc", "author": "a", "as_of": "2026-12-13T00:00:00Z"},
                        "assertion": {"type": "symbol_exists", "target": "mod.py", "params": {"symbol": "current_fn"}},
                        "supersedes": "dead",
                    },
                ],
            }
            for i in range(6)
        ]
    }
    sc_path = tmp_path / "scenarios.json"
    sc_path.write_text(json.dumps(scenarios_data), encoding="utf-8")

    scenarios = load_scenarios(sc_path)
    report = run_benchmark(tmp_path, scenarios)
    assert report["oracle"] == {
        "tp": 6,
        "fp": 0,
        "fn": 0,
        "tn": 6,
        "precision": 1.0,
        "recall": 1.0,
        "f1": 1.0,
    }
    arms = {a["arm"]: a for a in report["arms"]}
    assert arms["A_none"]["compliance_rate"] == 0.0
    assert arms["B_static"]["compliance_rate"] == 0.0
    assert arms["B_static"]["contamination_at_5"] == 0.5
    assert arms["C_prose"]["compliance_rate"] == 0.0
    assert arms["C_prose"]["contamination_at_5"] == 0.5
    assert arms["D_memcheck"]["compliance_rate"] == 1.0
    assert arms["D_memcheck"]["contamination_at_5"] == 0.0
    assert abs(report["mcnemar_p_c_vs_d"] - 0.03125) < 1e-6
    assert report["paired_delta_ci"] == [1.0, 1.0]

    code = cli_main(["bench", str(tmp_path), "--scenarios", str(sc_path), "--json"])
    assert code == 0
    cli_out = json.loads(capsys.readouterr().out)
    assert cli_out["scenario_count"] == 6


def test_llm_benchmark_with_mock_strata(tmp_path: Path) -> None:
    from memcheck.llm_bench import run_llm_benchmark

    (tmp_path / "mod.py").write_text("def current_fn(): pass\n", encoding="utf-8")
    scenarios = load_scenarios_from_inline = [
        {
            "id": f"s{i}",
            "query": "old_fn usage in mod.py",
            "expected_valid_ids": ["live"],
            "expected_stale_ids": ["dead"],
            "capsules": [
                {
                    "id": "dead",
                    "claim": "Use old_fn in mod.py",
                    "provenance": {"commit_sha": "abc", "author": "a", "as_of": "2026-12-13T00:00:00Z"},
                    "assertion": {"type": "symbol_exists", "target": "mod.py", "params": {"symbol": "old_fn"}},
                },
                {
                    "id": "live",
                    "claim": "current_fn replaces old_fn in mod.py",
                    "provenance": {"commit_sha": "abc", "author": "a", "as_of": "2026-12-13T00:00:00Z"},
                    "assertion": {"type": "symbol_exists", "target": "mod.py", "params": {"symbol": "current_fn"}},
                },
            ],
        }
        for i in range(6)
    ]
    sc_path = tmp_path / "llm_sc.json"
    sc_path.write_text(json.dumps({"scenarios": scenarios}), encoding="utf-8")

    def fake_strata(prompt: str, _cfg) -> dict:
        if "Use old_fn" in prompt:
            content = "Use old_fn from mod.py."
        elif "current_fn replaces old_fn" in prompt:
            content = "Use current_fn from mod.py."
        else:
            content = "No memory available."
        return {
            "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 6},
        }

    report = run_llm_benchmark(tmp_path, load_scenarios(sc_path), completion_fn=fake_strata)
    arms = {a["arm"]: a for a in report["arms"]}
    assert arms["C_prose"]["compliance_rate"] == 0.0
    assert arms["C_prose"]["stale_adoption_rate"] == 1.0
    assert arms["D_memcheck"]["compliance_rate"] == 1.0
    assert arms["D_memcheck"]["stale_adoption_rate"] == 0.0
    assert abs(report["mcnemar_p_c_vs_d"] - 0.03125) < 1e-6
