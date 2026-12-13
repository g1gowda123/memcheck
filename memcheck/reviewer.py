"""PR reviewer agent powered by Strata (local Qwen 4 35B) with offline fallback."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from memcheck.gate import DecisionReceipt, DiffInfo, evaluate_gate, extract_git_diff
from memcheck.meko_client import MekoBackend, search_verified
from memcheck.models import CapsuleStore


@dataclass(frozen=True)
class StrataConfig:
    """OpenAI-compatible endpoint settings for Strata (local Qwen 4 35B)."""

    base_url: str = "http://127.0.0.1:8000/v1"
    model: str = "qwen4-35b"
    api_key: str = ""

    @classmethod
    def from_env(cls) -> StrataConfig:
        return cls(
            base_url=os.environ.get("STRATA_BASE_URL", "http://127.0.0.1:8000/v1").rstrip("/"),
            model=os.environ.get("STRATA_MODEL", "qwen4-35b"),
            api_key=os.environ.get("STRATA_API_KEY", ""),
        )


@dataclass(frozen=True)
class ReviewVerdict:
    """Trace-backed PR review combining deterministic gate + LLM summary."""

    action: str  # "APPROVE" | "REQUEST_CHANGES"
    summary: str
    receipt: dict[str, Any]
    verified_memories_used: list[str] = field(default_factory=list)
    filtered_stale_count: int = 0
    model_used: str = "deterministic-fallback"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _call_strata(prompt: str, config: StrataConfig, timeout_s: float = 15.0) -> str | None:
    url = f"{config.base_url}/chat/completions"
    payload = {
        "model": config.model,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are a concise code reviewer. Only cite verified-current "
                    "memories provided in the prompt. Never apply filtered stale rules."
                ),
            },
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.1,
        "max_tokens": 300,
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
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return str(data["choices"][0]["message"]["content"]).strip()
    except (urllib.error.URLError, TimeoutError, KeyError, IndexError, json.JSONDecodeError):
        return None


def review_workspace(
    repo_root: Path,
    store_path: Path,
    backend: MekoBackend,
    *,
    staged: bool = False,
    cited_ids: list[str] | None = None,
    strata_config: StrataConfig | None = None,
    use_llm: bool = True,
) -> ReviewVerdict:
    """Run MemCheck gate + verified search, then summarize with Strata Qwen (or fallback)."""
    store = CapsuleStore.load(store_path)
    diff: DiffInfo = extract_git_diff(repo_root, staged=staged)
    receipt: DecisionReceipt = evaluate_gate(
        repo_root, store.capsules, diff, cited_ids=cited_ids
    )

    query = " ".join(diff.changed_files) if diff.changed_files else "project standards"
    verified = search_verified(repo_root, query, backend, limit=5, include_stale=False)
    used_ids = [h.capsule.id for h in verified.hits]

    action = "REQUEST_CHANGES" if receipt.decision == "BLOCK" else "APPROVE"
    summary: str | None = None
    model_used = "deterministic-fallback"

    if use_llm:
        cfg = strata_config or StrataConfig.from_env()
        prompt = (
            f"Changed files: {diff.changed_files}\n"
            f"Gate decision: {receipt.decision}\n"
            f"Blocked reasons: {receipt.blocked_reasons}\n"
            f"Verified current memories: {[h.capsule.claim for h in verified.hits]}\n"
            f"Filtered stale count: {verified.filtered_stale_count}\n"
            f"Diff snippet:\n{diff.diff_text[:2000]}"
        )
        llm_out = _call_strata(prompt, cfg)
        if llm_out:
            summary = llm_out
            model_used = cfg.model

    if summary is None:
        if receipt.decision == "BLOCK":
            summary = "Blocked by MemCheck gate: " + "; ".join(receipt.blocked_reasons)
        else:
            summary = (
                f"Approved ({len(diff.changed_files)} changed file(s), "
                f"{len(used_ids)} verified rule(s) checked, "
                f"{verified.filtered_stale_count} stale rule(s) filtered)."
            )

    return ReviewVerdict(
        action=action,
        summary=summary,
        receipt=receipt.to_dict(),
        verified_memories_used=used_ids,
        filtered_stale_count=verified.filtered_stale_count,
        model_used=model_used,
    )
