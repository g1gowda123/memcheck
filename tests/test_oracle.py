"""Tests for MemCheck models, deterministic RepoOracle, and CLI audit."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from memcheck.cli import main as cli_main
from memcheck.models import (
    Assertion,
    CapsuleStore,
    MemoryCapsule,
    Provenance,
    TrustTier,
    VerdictStatus,
)
from memcheck.oracle import RepoOracle


def _capsule(
    cid: str,
    assertion: Assertion | None,
    trust_tier: TrustTier = TrustTier.RATIFIED,
) -> MemoryCapsule:
    return MemoryCapsule(
        id=cid,
        claim=f"Claim for {cid}",
        provenance=Provenance(
            commit_sha="deadbeef",
            author="agent-a",
            as_of="2026-12-13T00:00:00Z",
        ),
        assertion=assertion,
        trust_tier=trust_tier,
    )


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "init", str(repo)], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(repo), "config", "user.email", "test@example.com"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(repo), "config", "user.name", "Test"],
        check=True,
        capture_output=True,
    )


def test_path_and_symbol_assertions(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    src = tmp_path / "app"
    src.mkdir()
    mod = src / "auth.py"
    mod.write_text(
        "class TokenService:\n    def verify(self) -> bool:\n        return True\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(tmp_path), "commit", "-m", "initial"],
        check=True,
        capture_output=True,
    )

    oracle = RepoOracle(tmp_path)

    c_path_ok = _capsule("c1", Assertion("path_exists", "app/auth.py"))
    c_sym_ok = _capsule("c2", Assertion("symbol_exists", "app/auth.py", {"symbol": "TokenService.verify"}))
    c_sym_missing = _capsule("c3", Assertion("symbol_exists", "app/auth.py", {"symbol": "OldAuth"}))
    c_path_missing = _capsule("c4", Assertion("path_exists", "app/legacy.py"))

    assert oracle.verify(c_path_ok).status == VerdictStatus.CURRENT
    assert oracle.verify(c_sym_ok).status == VerdictStatus.CURRENT
    assert oracle.verify(c_sym_missing).status == VerdictStatus.STALE
    assert oracle.verify(c_path_missing).status == VerdictStatus.DANGLING

    # Second call hits cache
    cached = oracle.verify(c_path_ok)
    assert cached.cached is True
    assert cached.status == VerdictStatus.CURRENT


def test_regex_version_and_deprecated_assertions(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "demo"\ndependencies = ["httpx>=0.27.0"]\n',
        encoding="utf-8",
    )
    (tmp_path / "config.py").write_text("USE_NEW_ROUTER = True\n", encoding="utf-8")

    oracle = RepoOracle(tmp_path)

    assert (
        oracle.verify(
            _capsule("v_ok", Assertion("version_gte", "pyproject.toml", {"package": "httpx", "min_version": "0.27"}))
        ).status
        == VerdictStatus.CURRENT
    )
    assert (
        oracle.verify(
            _capsule("v_bad", Assertion("version_gte", "pyproject.toml", {"package": "httpx", "min_version": "1.0"}))
        ).status
        == VerdictStatus.CONTRADICTED
    )
    assert (
        oracle.verify(
            _capsule("rx_ok", Assertion("regex_present", "config.py", {"pattern": r"USE_NEW_ROUTER\s*=\s*True"}))
        ).status
        == VerdictStatus.CURRENT
    )
    assert (
        oracle.verify(
            _capsule("rx_bad", Assertion("regex_absent", "config.py", {"pattern": r"USE_NEW_ROUTER"}))
        ).status
        == VerdictStatus.CONTRADICTED
    )
    assert (
        oracle.verify(_capsule("prose", None)).status == VerdictStatus.UNVERIFIED
    )
    assert (
        oracle.verify(
            _capsule("dep", Assertion("path_exists", "config.py"), trust_tier=TrustTier.DEPRECATED)
        ).status
        == VerdictStatus.STALE
    )


def test_store_roundtrip_and_cli_audit(tmp_path: Path, capsys) -> None:
    (tmp_path / "ok.py").write_text("def run(): pass\n", encoding="utf-8")
    store_path = tmp_path / "capsules.json"
    store = CapsuleStore(
        [
            _capsule("ok", Assertion("symbol_exists", "ok.py", {"symbol": "run"})),
            _capsule("dead", Assertion("path_exists", "gone.py")),
        ]
    )
    store.save(store_path)

    exit_code = cli_main(["audit", str(tmp_path), "--store", str(store_path), "--json"])
    assert exit_code == 1
    out = json.loads(capsys.readouterr().out)
    assert out["summary"]["CURRENT"] == 1
    assert out["summary"]["DANGLING"] == 1
