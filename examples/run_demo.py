"""Self-contained 45-second ADLC failure-and-save demo in a temporary git repo."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from memcheck.gate import DiffInfo, evaluate_gate
from memcheck.lifecycle import compute_memory_health, propose_capsule, ratify_capsule, supersede_capsule
from memcheck.meko_client import LocalCapsuleBackend, search_verified
from memcheck.models import Assertion, CapsuleStore


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def run_demo() -> dict[str, object]:
    """Execute the end-to-end sequential handoff demo and return summary metrics."""
    with tempfile.TemporaryDirectory(prefix="memcheck-demo-") as tmp:
        repo = Path(tmp)
        subprocess.run(["git", "init", str(repo)], check=True, capture_output=True)
        _git(repo, "config", "user.email", "demo@example.com")
        _git(repo, "config", "user.name", "MemCheck Demo")

        # 1. Session 1 (Antigravity): auth uses CookieAuth; rule is ratified in Meko.
        auth_file = repo / "auth.py"
        auth_file.write_text("class CookieAuth:\n    pass\n", encoding="utf-8")
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", "feat: add CookieAuth")

        store_path = repo / "capsules.json"
        store = CapsuleStore()
        c1 = propose_capsule(
            repo,
            "auth-cookie-v1",
            "Use CookieAuth in auth.py for session validation.",
            "session-1-agy",
            assertion=Assertion("symbol_exists", "auth.py", {"symbol": "CookieAuth"}),
        )
        store.capsules.append(c1)
        ratify_capsule(repo, store, "auth-cookie-v1")
        store.save(store_path)

        # 2. Refactor commit silently invalidates CookieAuth -> JwtAuth
        auth_file.write_text("class JwtAuth:\n    pass\n", encoding="utf-8")
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", "refactor: migrate CookieAuth to JwtAuth")

        # 3. Session 2 (OpenCode) queries Meko:
        backend = LocalCapsuleBackend(store_path)
        arm_c = search_verified(repo, "auth.py session", backend, include_stale=True)
        arm_d = search_verified(repo, "auth.py session", backend, include_stale=False)

        # 4. Gate blocks an agent citing the stale rule
        blocked = evaluate_gate(
            repo,
            store.capsules,
            DiffInfo(changed_files=["routes.py"], diff_text=""),
            cited_ids=["auth-cookie-v1"],
        )

        # 5. Supersede stale rule with JwtAuth and verify health
        supersede_capsule(
            repo,
            store,
            old_id="auth-cookie-v1",
            new_id="auth-jwt-v2",
            new_claim="Use JwtAuth in auth.py for session validation.",
            author="session-2-opencode",
            new_assertion=Assertion("symbol_exists", "auth.py", {"symbol": "JwtAuth"}),
        )
        health = compute_memory_health(repo, store.capsules)

        return {
            "arm_c_hits": len(arm_c.hits),
            "arm_d_hits": len(arm_d.hits),
            "arm_d_filtered_stale": arm_d.filtered_stale_count,
            "gate_decision_when_citing_stale": blocked.decision,
            "final_health": health.to_dict(),
        }


if __name__ == "__main__":
    import json

    print(json.dumps(run_demo(), indent=2))
