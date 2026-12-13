"""Tests for lifecycle, git scenario extraction, and PR reviewer."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from memcheck.bench import load_scenarios, run_benchmark
from memcheck.cli import main as cli_main
from memcheck.extract_scenarios import extract_git_scenarios
from memcheck.lifecycle import (
    compute_memory_health,
    propose_capsule,
    ratify_capsule,
    supersede_capsule,
)
from memcheck.meko_client import LocalCapsuleBackend
from memcheck.models import Assertion, CapsuleStore, TrustTier
from memcheck.reviewer import review_workspace


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def test_lifecycle_propose_ratify_supersede_and_health(tmp_path: Path) -> None:
    (tmp_path / "api.py").write_text("def v1(): pass\n", encoding="utf-8")
    store = CapsuleStore()

    bad = propose_capsule(
        tmp_path,
        "bad-cap",
        "Use nonexistent()",
        "agent-a",
        assertion=Assertion("symbol_exists", "api.py", {"symbol": "nonexistent"}),
    )
    store.capsules.append(bad)
    with pytest.raises(ValueError, match="Cannot ratify"):
        ratify_capsule(tmp_path, store, "bad-cap")

    good = propose_capsule(
        tmp_path,
        "good-cap",
        "Use v1()",
        "agent-a",
        assertion=Assertion("symbol_exists", "api.py", {"symbol": "v1"}),
    )
    store.capsules.append(good)
    ratified = ratify_capsule(tmp_path, store, "good-cap")
    assert ratified.trust_tier == TrustTier.RATIFIED

    # Refactor api.py: v1 -> v2, then supersede good-cap
    (tmp_path / "api.py").write_text("def v2(): pass\n", encoding="utf-8")
    replacement = supersede_capsule(
        tmp_path,
        store,
        old_id="good-cap",
        new_id="v2-cap",
        new_claim="Use v2()",
        author="agent-b",
        new_assertion=Assertion("symbol_exists", "api.py", {"symbol": "v2"}),
    )
    assert replacement.supersedes == "good-cap"
    assert replacement.trust_tier == TrustTier.RATIFIED

    health = compute_memory_health(tmp_path, store.capsules)
    assert health.total == 3
    assert health.current == 1
    assert health.invalid == 2


def test_extract_git_scenarios_and_benchmark(tmp_path: Path) -> None:
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    _git(tmp_path, "config", "user.email", "test@example.com")
    _git(tmp_path, "config", "user.name", "Test")

    (tmp_path / "legacy.py").write_text("def old_entry(): pass\n", encoding="utf-8")
    (tmp_path / "core.py").write_text("def handle_request_v1(): pass\n", encoding="utf-8")
    (tmp_path / "utils.py").write_text("def helper_a(): pass\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "initial")

    # Commit 2: rename utils.py -> helpers.py, delete legacy.py, rename handle_request_v1 -> handle_request_v2
    (tmp_path / "legacy.py").unlink()
    (tmp_path / "core.py").write_text("def handle_request_v2(): pass\n", encoding="utf-8")
    _git(tmp_path, "mv", "utils.py", "helpers.py")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-m", "refactor legacy, rename utils, bump handler")

    extracted = extract_git_scenarios(tmp_path)
    assert len(extracted) == 3
    ids = [s["id"] for s in extracted]
    assert any("-rename-" in i for i in ids)
    assert any("-deleted-" in i for i in ids)
    assert any("-symbol-" in i for i in ids)

    sc_path = tmp_path / "scenarios.json"
    sc_path.write_text(json.dumps({"scenarios": extracted}), encoding="utf-8")
    report = run_benchmark(tmp_path, load_scenarios(sc_path))
    arms = {a["arm"]: a for a in report["arms"]}
    assert arms["C_prose"]["compliance_rate"] == 0.0
    assert arms["D_memcheck"]["compliance_rate"] == 1.0


def test_reviewer_offline_fallback_and_cli(tmp_path: Path, capsys) -> None:
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    (tmp_path / "app.py").write_text("def ok(): pass\n", encoding="utf-8")
    store_path = tmp_path / "capsules.json"
    store = CapsuleStore(
        [
            propose_capsule(
                tmp_path,
                "live",
                "Keep ok() in app.py",
                "agent-a",
                assertion=Assertion("symbol_exists", "app.py", {"symbol": "ok"}),
            )
        ]
    )
    ratify_capsule(tmp_path, store, "live")
    store.save(store_path)

    verdict = review_workspace(
        tmp_path,
        store_path,
        LocalCapsuleBackend(store_path),
        use_llm=False,
    )
    assert verdict.action == "APPROVE"
    assert verdict.model_used == "deterministic-fallback"

    code = cli_main(["health", str(tmp_path), "--store", str(store_path), "--json"])
    assert code == 0
    health_out = json.loads(capsys.readouterr().out)
    assert health_out["current"] == 1


def test_cli_init_with_hook_and_demo(tmp_path: Path) -> None:
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    code = cli_main(["init", str(tmp_path), "--hook"])
    assert code == 0
    assert (tmp_path / "capsules.json").is_file()
    hook = tmp_path / ".git" / "hooks" / "pre-commit"
    assert hook.is_file()
    assert "memcheck.cli gate" in hook.read_text(encoding="utf-8")

    from examples.run_demo import run_demo

    summary = run_demo()
    assert summary["arm_c_hits"] == 1
    assert summary["arm_d_hits"] == 0
    assert summary["arm_d_filtered_stale"] == 1
    assert summary["gate_decision_when_citing_stale"] == "BLOCK"
    assert summary["final_health"]["current"] == 1


def test_cli_supersede(tmp_path: Path) -> None:
    (tmp_path / "svc.py").write_text("def new_svc(): pass\n", encoding="utf-8")
    store_path = tmp_path / "capsules.json"
    CapsuleStore(
        [
            propose_capsule(
                tmp_path,
                "old-svc",
                "Use old_svc()",
                "agent-a",
                assertion=Assertion("symbol_exists", "svc.py", {"symbol": "old_svc"}),
            )
        ]
    ).save(store_path)

    code = cli_main(
        [
            "supersede",
            str(tmp_path),
            "--store",
            str(store_path),
            "--old-id",
            "old-svc",
            "--new-id",
            "new-svc",
            "--claim",
            "new_svc replaces old_svc",
            "--type",
            "symbol_exists",
            "--target",
            "svc.py",
            "--symbol",
            "new_svc",
        ]
    )
    assert code == 0
    reloaded = CapsuleStore.load(store_path)
    by_id = {c.id: c for c in reloaded.capsules}
    assert by_id["old-svc"].trust_tier == TrustTier.DEPRECATED
    assert by_id["new-svc"].trust_tier == TrustTier.RATIFIED
    assert by_id["new-svc"].supersedes == "old-svc"
