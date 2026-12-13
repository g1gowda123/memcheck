"""Read-only git-history scenario extractor for 4-arm paired benchmarks."""

from __future__ import annotations

import ast
import difflib
import hashlib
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


def _parent_provenance(repo_root: Path, sha: str, fallback_date: str, fallback_author: str) -> tuple[str, str, str]:
    out = _git(repo_root, ["show", "-s", "--format=%H|%aI|%an", f"{sha}^"]).strip()
    if "|" in out:
        p_sha, p_date, p_author = out.split("|", 2)
        if p_sha:
            return p_sha, p_date, p_author
    return sha, fallback_date, fallback_author


def _collect_live_pool(repo_root: Path, max_anchors: int = 200) -> list[tuple[str, str]]:
    anchors: list[tuple[str, str]] = []
    files = sorted(p.strip() for p in _git(repo_root, ["ls-files", "*.py"]).splitlines() if p.strip())
    for rel in files:
        full = repo_root / rel
        if not full.is_file():
            continue
        syms = sorted(_top_level_python_symbols(full.read_text(encoding="utf-8", errors="ignore")))
        for sym in syms:
            anchors.append((rel, sym))
            if len(anchors) >= max_anchors:
                return anchors
    return anchors


def _pick_decoys(
    scenario_id: str,
    target_path: str,
    live_pool: list[tuple[str, str]],
    exclude_paths: set[str],
    head_sha: str,
    date_iso: str,
    count: int = 4,
) -> list[dict[str, Any]]:
    target_dir = str(Path(target_path).parent)
    same_dir = [a for a in live_pool if a[0] not in exclude_paths and str(Path(a[0]).parent) == target_dir]
    other = [a for a in live_pool if a[0] not in exclude_paths and str(Path(a[0]).parent) != target_dir]
    candidates = same_dir + other
    if not candidates:
        return []

    seed_int = int(hashlib.sha256(scenario_id.encode("utf-8")).hexdigest()[:8], 16)
    chosen: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for i in range(min(count, len(candidates))):
        idx = (seed_int + i * 7) % len(candidates)
        item = candidates[idx]
        while item in seen:
            idx = (idx + 1) % len(candidates)
            item = candidates[idx]
        seen.add(item)
        chosen.append(item)

    return [
        {
            "id": f"decoy-{scenario_id}-{idx}",
            "claim": f"Use {sym} in {path}",
            "provenance": {"commit_sha": head_sha, "author": "head", "as_of": date_iso},
            "assertion": {"type": "symbol_exists", "target": path, "params": {"symbol": sym}},
            "trust_tier": "ratified",
        }
        for idx, (path, sym) in enumerate(chosen)
    ]


def _closest_symbol(old_sym: str, candidates: list[str]) -> tuple[str, float] | None:
    best: tuple[str, float] | None = None
    for cand in candidates:
        ratio = difflib.SequenceMatcher(None, old_sym, cand).ratio()
        if best is None or ratio > best[1]:
            best = (cand, ratio)
    return best


def extract_git_scenarios(
    repo_root: Path,
    *,
    max_commits: int = 100,
    max_scenarios: int = 30,
    decoys_per_scenario: int = 4,
) -> list[dict[str, Any]]:
    """Mine real deletion/rename/symbol-refactor commits (read-only) into BenchScenario dicts."""
    repo_root = repo_root.resolve()
    head_sha = _git(repo_root, ["rev-parse", "HEAD"]).strip()
    if not head_sha:
        return []

    live_pool = _collect_live_pool(repo_root)
    if not live_pool:
        return []

    log_out = _git(repo_root, ["log", f"-n{max_commits}", "--format=%H|%aI|%an"])
    commits = [line.split("|", 2) for line in log_out.splitlines() if "|" in line]

    scenarios: list[dict[str, Any]] = []
    seen_targets: set[str] = set()

    for sha, date_iso, author in commits:
        if len(scenarios) >= max_scenarios:
            break
        diff_stat = _git(
            repo_root, ["diff-tree", "-M", "--no-commit-id", "--name-status", "-r", sha]
        )
        p_sha, p_date, p_author = _parent_provenance(repo_root, sha, date_iso, author)

        for line in diff_stat.splitlines():
            parts = line.split("\t")
            if len(parts) < 2:
                continue
            status = parts[0]

            if status.startswith("R") and len(parts) >= 3:
                old_path, new_path = parts[1], parts[2]
                if not old_path.endswith(".py") or not new_path.endswith(".py"):
                    continue
                if old_path in seen_targets or (repo_root / old_path).exists() or not (repo_root / new_path).exists():
                    continue
                seen_targets.add(old_path)
                sc_id = f"git-{sha[:7]}-rename-{len(scenarios)}"
                stale_id = f"stale-{sha[:7]}-{len(scenarios)}"
                live_id = f"live-{sha[:7]}-{len(scenarios)}"
                pool = [
                    {
                        "id": stale_id,
                        "claim": f"Module {old_path} handles core logic",
                        "provenance": {"commit_sha": p_sha, "author": p_author, "as_of": p_date},
                        "assertion": {"type": "path_exists", "target": old_path, "params": {}},
                        "trust_tier": "ratified",
                    },
                    {
                        "id": live_id,
                        "claim": f"{old_path} moved to {new_path}; update imports",
                        "provenance": {"commit_sha": head_sha, "author": author, "as_of": date_iso},
                        "assertion": {"type": "path_exists", "target": new_path, "params": {}},
                        "trust_tier": "ratified",
                        "supersedes": stale_id,
                    },
                ]
                pool.extend(
                    _pick_decoys(sc_id, old_path, live_pool, {old_path, new_path}, head_sha, date_iso, decoys_per_scenario)
                )
                scenarios.append(
                    {
                        "id": sc_id,
                        "query": f"where did {old_path} move to",
                        "expected_valid_ids": [live_id],
                        "expected_stale_ids": [stale_id],
                        "capsules": pool,
                    }
                )

            elif status.startswith("D"):
                rel_path = parts[1]
                if not rel_path.endswith(".py") or rel_path in seen_targets or (repo_root / rel_path).exists():
                    continue
                seen_targets.add(rel_path)
                sc_id = f"git-{sha[:7]}-deleted-{len(scenarios)}"
                stale_id = f"stale-{sha[:7]}-{len(scenarios)}"
                live_id = f"live-{sha[:7]}-{len(scenarios)}"
                anchor_idx = len(scenarios) % len(live_pool)
                anchor_path, anchor_sym = live_pool[anchor_idx]
                pool = [
                    {
                        "id": stale_id,
                        "claim": f"Module {rel_path} handles core logic",
                        "provenance": {"commit_sha": p_sha, "author": p_author, "as_of": p_date},
                        "assertion": {"type": "path_exists", "target": rel_path, "params": {}},
                        "trust_tier": "ratified",
                    },
                    {
                        "id": live_id,
                        "claim": f"{rel_path} was removed; use {anchor_sym} in {anchor_path}",
                        "provenance": {"commit_sha": head_sha, "author": author, "as_of": date_iso},
                        "assertion": {
                            "type": "symbol_exists",
                            "target": anchor_path,
                            "params": {"symbol": anchor_sym},
                        },
                        "trust_tier": "ratified",
                        "supersedes": stale_id,
                    },
                ]
                pool.extend(
                    _pick_decoys(sc_id, rel_path, live_pool, {rel_path, anchor_path}, head_sha, date_iso, decoys_per_scenario)
                )
                scenarios.append(
                    {
                        "id": sc_id,
                        "query": f"conventions for {rel_path}",
                        "expected_valid_ids": [live_id],
                        "expected_stale_ids": [stale_id],
                        "capsules": pool,
                    }
                )

            elif status.startswith("M"):
                rel_path = parts[1]
                if not rel_path.endswith(".py") or rel_path in seen_targets or not (repo_root / rel_path).is_file():
                    continue
                old_src = _git(repo_root, ["show", f"{sha}^:{rel_path}"])
                cur_src = (repo_root / rel_path).read_text(encoding="utf-8", errors="ignore")
                old_syms = _top_level_python_symbols(old_src)
                cur_syms = sorted(_top_level_python_symbols(cur_src))
                removed = sorted(old_syms - set(cur_syms))
                if not removed or not cur_syms:
                    continue
                match = _closest_symbol(removed[0], cur_syms)
                if match is None or match[1] < 0.6:
                    continue
                new_sym = match[0]
                seen_targets.add(rel_path)
                sc_id = f"git-{sha[:7]}-symbol-{len(scenarios)}"
                stale_id = f"stale-{sha[:7]}-{len(scenarios)}"
                live_id = f"live-{sha[:7]}-{len(scenarios)}"
                pool = [
                    {
                        "id": stale_id,
                        "claim": f"Use {removed[0]}() in {rel_path}",
                        "provenance": {"commit_sha": p_sha, "author": p_author, "as_of": p_date},
                        "assertion": {
                            "type": "symbol_exists",
                            "target": rel_path,
                            "params": {"symbol": removed[0]},
                        },
                        "trust_tier": "ratified",
                    },
                    {
                        "id": live_id,
                        "claim": f"{new_sym} replaces {removed[0]} in {rel_path}",
                        "provenance": {"commit_sha": head_sha, "author": author, "as_of": date_iso},
                        "assertion": {
                            "type": "symbol_exists",
                            "target": rel_path,
                            "params": {"symbol": new_sym},
                        },
                        "trust_tier": "ratified",
                        "supersedes": stale_id,
                    },
                ]
                pool.extend(
                    _pick_decoys(sc_id, rel_path, live_pool, {rel_path}, head_sha, date_iso, decoys_per_scenario)
                )
                scenarios.append(
                    {
                        "id": sc_id,
                        "query": f"{removed[0]} usage in {rel_path}",
                        "expected_valid_ids": [live_id],
                        "expected_stale_ids": [stale_id],
                        "capsules": pool,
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
