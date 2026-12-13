"""Tests for memcheck.gate and memcheck.meko_client."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from memcheck.cli import main as cli_main
from memcheck.gate import DiffInfo, evaluate_gate
from memcheck.meko_client import LocalCapsuleBackend, MekoConfig, MekoMcpBackend, search_verified
from memcheck.models import Assertion, CapsuleStore, MemoryCapsule, Provenance, TrustTier


def _cap(cid: str, claim: str, assertion: Assertion | None, tier: TrustTier = TrustTier.RATIFIED) -> MemoryCapsule:
    return MemoryCapsule(
        id=cid,
        claim=claim,
        provenance=Provenance(commit_sha="abc123", author="agent-a", as_of="2026-12-13T00:00:00Z"),
        assertion=assertion,
        trust_tier=tier,
    )


def test_gate_blocks_cited_stale_memory_and_ratified_violation(tmp_path: Path) -> None:
    (tmp_path / "service.py").write_text("def new_handler(): pass\n", encoding="utf-8")
    capsules = [
        _cap("old-rule", "Use legacy_handler in service.py", Assertion("symbol_exists", "service.py", {"symbol": "legacy_handler"})),
        _cap("ok-rule", "Keep new_handler in service.py", Assertion("symbol_exists", "service.py", {"symbol": "new_handler"})),
    ]

    # 1. Citing a stale memory -> BLOCK
    receipt_cited = evaluate_gate(
        tmp_path,
        capsules,
        DiffInfo(changed_files=["other.py"], diff_text=""),
        cited_ids=["old-rule"],
    )
    assert receipt_cited.decision == "BLOCK"
    assert any("old-rule" in r for r in receipt_cited.blocked_reasons)

    # 2. Unrelated diff without citing stale memory -> ALLOW with stale_warning
    receipt_unrelated = evaluate_gate(
        tmp_path,
        capsules,
        DiffInfo(changed_files=["docs.md"], diff_text=""),
    )
    assert receipt_unrelated.decision == "ALLOW"
    assert len(receipt_unrelated.stale_warnings) == 1

    # 3. Diff touching service.py while ratified rule fails -> BLOCK
    receipt_touch = evaluate_gate(
        tmp_path,
        capsules,
        DiffInfo(changed_files=["service.py"], diff_text=""),
    )
    assert receipt_touch.decision == "BLOCK"


def test_cli_gate_json(tmp_path: Path, capsys) -> None:
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    (tmp_path / "app.py").write_text("def ok(): pass\n", encoding="utf-8")
    store_path = tmp_path / "capsules.json"
    CapsuleStore([_cap("r1", "Use ok()", Assertion("symbol_exists", "app.py", {"symbol": "ok"}))]).save(store_path)

    code = cli_main(["gate", str(tmp_path), "--store", str(store_path), "--json"])
    assert code == 0
    out = json.loads(capsys.readouterr().out)
    assert out["decision"] == "ALLOW"


def test_local_backend_and_verified_search_filters_stale(tmp_path: Path) -> None:
    (tmp_path / "auth.py").write_text("class JwtAuth:\n    pass\n", encoding="utf-8")
    store_path = tmp_path / "capsules.json"
    backend = LocalCapsuleBackend(store_path)
    backend.add_capsule(
        _cap("stale-auth", "Use CookieAuth in auth.py", Assertion("symbol_exists", "auth.py", {"symbol": "CookieAuth"}))
    )
    backend.add_capsule(
        _cap("live-auth", "Use JwtAuth in auth.py", Assertion("symbol_exists", "auth.py", {"symbol": "JwtAuth"}))
    )

    arm_d = search_verified(tmp_path, "auth", backend, include_stale=False)
    assert arm_d.filtered_stale_count == 1
    assert [h.capsule.id for h in arm_d.hits] == ["live-auth"]

    arm_c = search_verified(tmp_path, "auth", backend, include_stale=True)
    assert arm_c.filtered_stale_count == 0
    assert {h.capsule.id for h in arm_c.hits} == {"stale-auth", "live-auth"}


def test_meko_mcp_backend_parses_context_search_dict_shape(tmp_path: Path) -> None:
    (tmp_path / "auth.py").write_text("class JwtAuth:\n    pass\n", encoding="utf-8")
    live_cap = _cap("live-auth", "Use JwtAuth", Assertion("symbol_exists", "auth.py", {"symbol": "JwtAuth"}))
    stale_cap = _cap("stale-auth", "Use CookieAuth", Assertion("symbol_exists", "auth.py", {"symbol": "CookieAuth"}))

    client = MekoMcpBackend(MekoConfig(datapack_id="dp-uuid", conversation_id="conv-1", api_key="tok"))
    client.call_tool = lambda name, args: {  # type: ignore[method-assign]
        "match_quality": "high",
        "agent_hint": "Verified",
        "results": {
            "knowledge_base": [],
            "memory": [
                {"score": 0.9, "metadata": {"memcheck_capsule": live_cap.to_dict()}},
                {"score": 0.8, "metadata": {"memcheck_capsule": stale_cap.to_dict()}},
            ],
        },
    }

    res = search_verified(tmp_path, "auth", client, include_stale=False)
    assert res.filtered_stale_count == 1
    assert [h.capsule.id for h in res.hits] == ["live-auth"]


def test_meko_mcp_trace_artifact_kb_and_promote(tmp_path: Path) -> None:
    calls: list[tuple[str, dict]] = []
    client = MekoMcpBackend(MekoConfig(datapack_id="dp-uuid", conversation_id="conv-1", api_key="tok"))
    client.call_tool = lambda name, args: calls.append((name, args)) or {"ok": True}  # type: ignore[method-assign]

    kb = tmp_path / "ADR.md"
    kb.write_text("# ADR\n", encoding="utf-8")

    client.upload_knowledge_file(kb)
    client.promote_memories(["m1"])
    client.log_decision_trace(input_text="gate", output_text="ALLOW", reasoning="all current")
    client.put_artifact("receipt.json", '{"decision":"ALLOW"}')

    assert [c[0] for c in calls] == [
        "knowledgebase_upload_file",
        "memory_promote",
        "conversation_add_message",
        "artifact_put",
    ]
    assert calls[0][1]["path"] == str(kb.resolve())
    assert calls[3][1]["filename"] == "receipt.json"
