"""Deterministic act-time assertion oracle against a live repository."""

from __future__ import annotations

import ast
import json
import re
import subprocess
import tomllib
from pathlib import Path
from typing import Callable

from memcheck.models import MemoryCapsule, TrustTier, VerdictStatus, VerificationResult


def _parse_version_tuple(raw: str) -> tuple[int, ...]:
    cleaned = raw.lstrip(">=^~< ")
    parts = [int(p) for p in re.findall(r"\d+", cleaned)]
    return tuple(parts)


class RepoOracle:
    """Evaluates MemoryCapsule assertions deterministically against a repo."""

    def __init__(self, repo_root: Path) -> None:
        self.repo_root = repo_root.resolve()
        self._cache: dict[tuple[str, str, str], VerificationResult] = {}
        self._handlers: dict[str, Callable[[MemoryCapsule, str], VerificationResult]] = {
            "path_exists": self._check_path_exists,
            "path_absent": self._check_path_absent,
            "symbol_exists": self._check_symbol_exists,
            "regex_present": self._check_regex_present,
            "regex_absent": self._check_regex_absent,
            "version_gte": self._check_version_gte,
        }

    def repo_state_key(self) -> tuple[str, str]:
        """Return (commit_sha, dirty_status_hash) for caching."""
        commit = self._git(["rev-parse", "HEAD"]) or "no-git"
        status = self._git(["status", "--porcelain"]) or ""
        return commit, str(hash(status))

    def verify(self, capsule: MemoryCapsule) -> VerificationResult:
        """Verify a single capsule against the current repository state."""
        commit_sha, dirty_hash = self.repo_state_key()
        cache_key = (commit_sha, dirty_hash, capsule.id)
        if cache_key in self._cache:
            cached = self._cache[cache_key]
            return VerificationResult(
                capsule_id=cached.capsule_id,
                status=cached.status,
                reason=cached.reason,
                commit_sha=cached.commit_sha,
                evidence=cached.evidence,
                cached=True,
            )

        result = self._evaluate(capsule, commit_sha)
        self._cache[cache_key] = result
        return result

    def audit(self, capsules: list[MemoryCapsule]) -> list[VerificationResult]:
        """Verify all capsules in order."""
        return [self.verify(c) for c in capsules]

    def _evaluate(self, capsule: MemoryCapsule, commit_sha: str) -> VerificationResult:
        if capsule.trust_tier == TrustTier.DEPRECATED:
            return VerificationResult(
                capsule_id=capsule.id,
                status=VerdictStatus.STALE,
                reason="Capsule is marked deprecated.",
                commit_sha=commit_sha,
            )

        if capsule.assertion is None:
            return VerificationResult(
                capsule_id=capsule.id,
                status=VerdictStatus.UNVERIFIED,
                reason="No executable assertion attached (prose-only memory).",
                commit_sha=commit_sha,
            )

        handler = self._handlers.get(capsule.assertion.type)
        if handler is None:
            return VerificationResult(
                capsule_id=capsule.id,
                status=VerdictStatus.UNVERIFIED,
                reason=f"Unsupported assertion type: {capsule.assertion.type}",
                commit_sha=commit_sha,
            )
        return handler(capsule, commit_sha)

    def _resolve_target(self, target: str) -> Path | None:
        resolved = (self.repo_root / target).resolve()
        if not resolved.is_relative_to(self.repo_root):
            return None
        return resolved

    def _check_path_exists(self, capsule: MemoryCapsule, commit_sha: str) -> VerificationResult:
        assert capsule.assertion is not None
        target = self._resolve_target(capsule.assertion.target)
        if target is None:
            return VerificationResult(
                capsule_id=capsule.id,
                status=VerdictStatus.DANGLING,
                reason=f"Target escapes repo root: {capsule.assertion.target}",
                commit_sha=commit_sha,
            )
        if target.exists():
            return VerificationResult(
                capsule_id=capsule.id,
                status=VerdictStatus.CURRENT,
                reason=f"Path exists: {capsule.assertion.target}",
                commit_sha=commit_sha,
            )
        last_commit = self._last_commit_for_path(capsule.assertion.target)
        return VerificationResult(
            capsule_id=capsule.id,
            status=VerdictStatus.DANGLING,
            reason=f"Path missing: {capsule.assertion.target}",
            commit_sha=commit_sha,
            evidence={"last_seen_commit": last_commit} if last_commit else {},
        )

    def _check_path_absent(self, capsule: MemoryCapsule, commit_sha: str) -> VerificationResult:
        assert capsule.assertion is not None
        target = self._resolve_target(capsule.assertion.target)
        if target is None or not target.exists():
            return VerificationResult(
                capsule_id=capsule.id,
                status=VerdictStatus.CURRENT,
                reason=f"Deprecated path remains absent: {capsule.assertion.target}",
                commit_sha=commit_sha,
            )
        return VerificationResult(
            capsule_id=capsule.id,
            status=VerdictStatus.CONTRADICTED,
            reason=f"Deprecated path was reintroduced: {capsule.assertion.target}",
            commit_sha=commit_sha,
        )

    def _check_symbol_exists(self, capsule: MemoryCapsule, commit_sha: str) -> VerificationResult:
        assert capsule.assertion is not None
        target = self._resolve_target(capsule.assertion.target)
        symbol = capsule.assertion.params.get("symbol", "")
        if target is None or not target.is_file():
            return VerificationResult(
                capsule_id=capsule.id,
                status=VerdictStatus.DANGLING,
                reason=f"Source file missing: {capsule.assertion.target}",
                commit_sha=commit_sha,
            )
        if not symbol:
            return VerificationResult(
                capsule_id=capsule.id,
                status=VerdictStatus.UNVERIFIED,
                reason="symbol_exists assertion missing 'symbol' param.",
                commit_sha=commit_sha,
            )

        tree = ast.parse(target.read_text(encoding="utf-8"), filename=str(target))
        defined = self._collect_python_symbols(tree)
        if symbol in defined:
            return VerificationResult(
                capsule_id=capsule.id,
                status=VerdictStatus.CURRENT,
                reason=f"Symbol '{symbol}' found in {capsule.assertion.target}",
                commit_sha=commit_sha,
            )
        return VerificationResult(
            capsule_id=capsule.id,
            status=VerdictStatus.STALE,
            reason=f"Symbol '{symbol}' no longer exists in {capsule.assertion.target}",
            commit_sha=commit_sha,
            evidence={"available_symbols_count": len(defined)},
        )

    def _check_regex_present(self, capsule: MemoryCapsule, commit_sha: str) -> VerificationResult:
        return self._check_regex(capsule, commit_sha, expect_present=True)

    def _check_regex_absent(self, capsule: MemoryCapsule, commit_sha: str) -> VerificationResult:
        return self._check_regex(capsule, commit_sha, expect_present=False)

    def _check_regex(
        self, capsule: MemoryCapsule, commit_sha: str, *, expect_present: bool
    ) -> VerificationResult:
        assert capsule.assertion is not None
        target = self._resolve_target(capsule.assertion.target)
        pattern = capsule.assertion.params.get("pattern", "")
        if target is None or not target.is_file():
            return VerificationResult(
                capsule_id=capsule.id,
                status=VerdictStatus.DANGLING,
                reason=f"Target file missing: {capsule.assertion.target}",
                commit_sha=commit_sha,
            )
        if not pattern:
            return VerificationResult(
                capsule_id=capsule.id,
                status=VerdictStatus.UNVERIFIED,
                reason="Regex assertion missing 'pattern' param.",
                commit_sha=commit_sha,
            )
        content = target.read_text(encoding="utf-8")
        matched = re.search(pattern, content, flags=re.MULTILINE) is not None
        if matched == expect_present:
            return VerificationResult(
                capsule_id=capsule.id,
                status=VerdictStatus.CURRENT,
                reason=f"Pattern check passed for {capsule.assertion.target}",
                commit_sha=commit_sha,
            )
        status = VerdictStatus.STALE if expect_present else VerdictStatus.CONTRADICTED
        verb = "not found" if expect_present else "matched forbidden pattern"
        return VerificationResult(
            capsule_id=capsule.id,
            status=status,
            reason=f"Pattern '{pattern}' {verb} in {capsule.assertion.target}",
            commit_sha=commit_sha,
        )

    def _check_version_gte(self, capsule: MemoryCapsule, commit_sha: str) -> VerificationResult:
        assert capsule.assertion is not None
        target = self._resolve_target(capsule.assertion.target)
        package = capsule.assertion.params.get("package", "")
        min_ver = str(capsule.assertion.params.get("min_version", ""))
        if target is None or not target.is_file():
            return VerificationResult(
                capsule_id=capsule.id,
                status=VerdictStatus.DANGLING,
                reason=f"Manifest file missing: {capsule.assertion.target}",
                commit_sha=commit_sha,
            )
        found_spec = self._extract_package_spec(target, package)
        if found_spec is None:
            return VerificationResult(
                capsule_id=capsule.id,
                status=VerdictStatus.STALE,
                reason=f"Package '{package}' not found in {capsule.assertion.target}",
                commit_sha=commit_sha,
            )
        if _parse_version_tuple(found_spec) >= _parse_version_tuple(min_ver):
            return VerificationResult(
                capsule_id=capsule.id,
                status=VerdictStatus.CURRENT,
                reason=f"{package} ({found_spec}) satisfies >= {min_ver}",
                commit_sha=commit_sha,
                evidence={"spec": found_spec},
            )
        return VerificationResult(
            capsule_id=capsule.id,
            status=VerdictStatus.CONTRADICTED,
            reason=f"{package} ({found_spec}) is below required {min_ver}",
            commit_sha=commit_sha,
            evidence={"spec": found_spec},
        )

    @staticmethod
    def _collect_python_symbols(tree: ast.AST) -> set[str]:
        symbols: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                symbols.add(node.name)
                if isinstance(node, ast.ClassDef):
                    for child in node.body:
                        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            symbols.add(f"{node.name}.{child.name}")
        return symbols

    @staticmethod
    def _extract_package_spec(manifest: Path, package: str) -> str | None:
        if manifest.name == "pyproject.toml":
            data = tomllib.loads(manifest.read_text(encoding="utf-8"))
            deps = list(data.get("project", {}).get("dependencies", []))
            for opt_deps in data.get("project", {}).get("optional-dependencies", {}).values():
                deps.extend(opt_deps)
            for dep in deps:
                name = re.split(r"[<>=!~\[\s]", dep, maxsplit=1)[0]
                if name.lower() == package.lower():
                    return dep[len(name) :].strip() or "0"
            return None
        if manifest.name == "package.json":
            data = json.loads(manifest.read_text(encoding="utf-8"))
            for section in ("dependencies", "devDependencies"):
                if package in data.get(section, {}):
                    return str(data[section][package])
            return None
        return None

    def _git(self, args: list[str]) -> str | None:
        try:
            proc = subprocess.run(
                ["git", "-C", str(self.repo_root), *args],
                check=True,
                capture_output=True,
                text=True,
            )
            return proc.stdout.strip()
        except (subprocess.CalledProcessError, FileNotFoundError):
            return None

    def _last_commit_for_path(self, rel_path: str) -> str | None:
        return self._git(["log", "-n", "1", "--format=%H", "--", rel_path]) or None
