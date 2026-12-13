"""Read-only git-history scenario extractor for 4-arm paired benchmarks."""

from __future__ import annotations

import ast
import json
import subprocess
from pathlib import Path
from typing import Any


def _git(repo_root: Path, args: list[str]) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), *args],
        check=False,
        capture_output=True,
        text=True,
    )
    return proc.stdout if proc.returncode == 0 else ""


def _top_level_python_symbols(source: str) -> set[str]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set()
    return {
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    }


def extract_git_scenarios(
    repo_root: Path,
    *,
    max_commits: int = 100,
    max_scenarios: int = 30,
) -> list[dict[str, Any]]:
    """Mine real refactor/deletion commits (read-only) into BenchScenario dicts.

    Each scenario pairs:
    - a stale capsule anchored to a symbol/path that existed in `parent` but is
      absent in the current `HEAD`, and
    - a current capsule anchored to a live symbol/path in `HEAD`.
    """
    repo_root = repo_root.resolve()
    head_sha = _git(repo_root, ["rev-parse", "HEAD"]).strip()
    if not head_sha:
        return []

    log_out = _git(repo_root, ["log", f"-n{max_commits}", "--format=%H|%aI|%an"])
    commits = [line.split("|", 2) for line in log_out.splitlines() if "|" in line]

    # Pick one live anchor from current HEAD to pair with each stale historical rule
    live_files = [
        p
        for p in _git(repo_root, ["ls-files", "*.py"]).splitlines()
        if p.strip()
    ]
    live_anchor: tuple[str, str] | None = None
    for rel in live_files:
        full = repo_root / rel
        if full.is_file():
            syms = sorted(_top_level_python_symbols(full.read_text(encoding="utf-8", errors="ignore")))
            if syms:
                live_anchor = (rel, syms[0])
                break

    if live_anchor is None:
        return []

    scenarios: list[dict[str, Any]] = []
    seen_targets: set[str] = set()

    for sha, date_iso, author in commits:
        if len(scenarios) >= max_scenarios:
            break
        diff_stat = _git(repo_root, ["diff-tree", "--no-commit-id", "--name-status", "-r", sha])
        for line in diff_stat.splitlines():
            parts = line.split("\t")
            if len(parts) < 2:
                continue
            status, rel_path = parts[0], parts[1]
            if not rel_path.endswith(".py") or rel_path in seen_targets:
                continue

            if status.startswith("D") and not (repo_root / rel_path).exists():
                seen_targets.add(rel_path)
                stale_id = f"stale-{sha[:7]}-{len(scenarios)}"
                live_id = f"live-{sha[:7]}-{len(scenarios)}"
                scenarios.append(
                    {
                        "id": f"git-{sha[:7]}-deleted-{len(scenarios)}",
                        "query": f"conventions for {rel_path}",
                        "expected_valid_ids": [live_id],
                        "expected_stale_ids": [stale_id],
                        "capsules": [
                            {
                                "id": stale_id,
                                "claim": f"Module {rel_path} handles core logic",
                                "provenance": {"commit_sha": sha, "author": author, "as_of": date_iso},
                                "assertion": {"type": "path_exists", "target": rel_path, "params": {}},
                                "trust_tier": "ratified",
                            },
                            {
                                "id": live_id,
                                "claim": f"Use {live_anchor[1]} in {live_anchor[0]}",
                                "provenance": {"commit_sha": head_sha, "author": "head", "as_of": date_iso},
                                "assertion": {
                                    "type": "symbol_exists",
                                    "target": live_anchor[0],
                                    "params": {"symbol": live_anchor[1]},
                                },
                                "trust_tier": "ratified",
                            },
                        ],
                    }
                )
            elif status.startswith("M") and (repo_root / rel_path).is_file():
                old_src = _git(repo_root, ["show", f"{sha}^:{rel_path}"])
                cur_src = (repo_root / rel_path).read_text(encoding="utf-8", errors="ignore")
                removed = sorted(_top_level_python_symbols(old_src) - _top_level_python_symbols(cur_src))
                current_syms = sorted(_top_level_python_symbols(cur_src))
                if removed and current_syms:
                    seen_targets.add(rel_path)
                    stale_id = f"stale-{sha[:7]}-{len(scenarios)}"
                    live_id = f"live-{sha[:7]}-{len(scenarios)}"
                    scenarios.append(
                        {
                            "id": f"git-{sha[:7]}-symbol-{len(scenarios)}",
                            "query": f"symbol in {rel_path}",
                            "expected_valid_ids": [live_id],
                            "expected_stale_ids": [stale_id],
                            "capsules": [
                                {
                                    "id": stale_id,
                                    "claim": f"Use {removed[0]} in {rel_path}",
                                    "provenance": {"commit_sha": sha, "author": author, "as_of": date_iso},
                                    "assertion": {
                                        "type": "symbol_exists",
                                        "target": rel_path,
                                        "params": {"symbol": removed[0]},
                                    },
                                    "trust_tier": "ratified",
                                },
                                {
                                    "id": live_id,
                                    "claim": f"Use {current_syms[0]} in {rel_path}",
                                    "provenance": {"commit_sha": head_sha, "author": "head", "as_of": date_iso},
                                    "assertion": {
                                        "type": "symbol_exists",
                                        "target": rel_path,
                                        "params": {"symbol": current_syms[0]},
                                    },
                                    "trust_tier": "ratified",
                                },
                            ],
                        }
                    )
            if len(scenarios) >= max_scenarios:
                break

    return scenarios


def write_scenarios_file(repo_root: Path, out_path: Path, **kwargs: Any) -> int:
    scenarios = extract_git_scenarios(repo_root, **kwargs)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({"scenarios": scenarios}, indent=2) + "\n", encoding="utf-8")
    return len(scenarios)
