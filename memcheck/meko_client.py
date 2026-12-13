"""Meko MCP & REST adapters with deterministic local fallback and act-time verification."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

from memcheck.models import CapsuleStore, MemoryCapsule, VerdictStatus, VerificationResult
from memcheck.oracle import RepoOracle
from memcheck.retrieval import rank_capsules


@dataclass(frozen=True)
class MekoConfig:
    """Connection settings for local Apache-2.0 Meko or Meko Cloud."""

    base_url: str = "http://127.0.0.1:7777"
    api_key: str = ""
    datapack_id: str = "default"
    conversation_id: str = ""

    @classmethod
    def from_env(cls) -> MekoConfig:
        return cls(
            base_url=os.environ.get("MEKO_BASE_URL", "http://127.0.0.1:7777").rstrip("/"),
            api_key=os.environ.get("MEKO_API_KEY", ""),
            datapack_id=os.environ.get("MEKO_DATAPACK_ID", "default"),
            conversation_id=os.environ.get("MEKO_CONVERSATION_ID", ""),
        )


def discover_local_meko_token() -> str:
    """Read local Meko Bearer token via `meko agent connect` if available."""
    try:
        out = subprocess.check_output(
            ["meko", "agent", "connect"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        )
    except (subprocess.SubprocessError, FileNotFoundError):
        return ""
    for line in out.splitlines():
        if line.strip().startswith("Token "):
            return line.strip().split()[-1]
    return ""


@dataclass(frozen=True)
class SearchHit:
    """A single retrieved memory capsule with act-time verification."""

    capsule: MemoryCapsule
    score: float
    verification: VerificationResult


@dataclass(frozen=True)
class VerifiedSearchResponse:
    """Act-time verified search output including match quality and shortfall info."""

    query: str
    match_quality: str  # "high" | "medium" | "low" | "empty"
    agent_hint: str
    hits: list[SearchHit] = field(default_factory=list)
    filtered_stale_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "match_quality": self.match_quality,
            "agent_hint": self.agent_hint,
            "filtered_stale_count": self.filtered_stale_count,
            "hits": [
                {
                    "capsule": h.capsule.to_dict(),
                    "score": h.score,
                    "verification": asdict(h.verification),
                }
                for h in self.hits
            ],
        }


class MekoBackend(Protocol):
    """Minimal interface shared by local offline store and live Meko."""

    def add_capsule(self, capsule: MemoryCapsule) -> dict[str, Any]: ...
    def search_capsules(self, query: str, limit: int = 5) -> dict[str, Any]: ...


class LocalCapsuleBackend:
    """Offline/test backend over CapsuleStore with token-overlap scoring."""

    def __init__(self, store_path: Path) -> None:
        self.store_path = store_path
        self.store = CapsuleStore.load(store_path) if store_path.exists() else CapsuleStore()

    def add_capsule(self, capsule: MemoryCapsule) -> dict[str, Any]:
        self.store.capsules = [c for c in self.store.capsules if c.id != capsule.id]
        self.store.capsules.append(capsule)
        self.store.save(self.store_path)
        return {"status": "ok", "id": capsule.id}

    def search_capsules(self, query: str, limit: int = 5) -> dict[str, Any]:
        top = rank_capsules(query, self.store.capsules, limit=limit)
        if not top:
            quality = "empty"
            hint = "No matching memories found; do not assume absence of repo conventions."
        elif top[0][0] >= 0.5:
            quality = "high"
            hint = "Strong match found; verify assertions against live repo before acting."
        else:
            quality = "low"
            hint = "Weak match only; check knowledge base or inspect repository directly."
        return {
            "match_quality": quality,
            "agent_hint": hint,
            "results": [{"score": s, "capsule": c.to_dict()} for s, c in top],
        }


class MekoMcpBackend:
    """Live Meko Streamable HTTP MCP client (`/mcp`: memory_add, context_search)."""

    def __init__(self, config: MekoConfig | None = None, timeout_s: float = 15.0) -> None:
        cfg = config or MekoConfig.from_env()
        token = cfg.api_key or discover_local_meko_token()
        self.config = MekoConfig(
            base_url=cfg.base_url,
            api_key=token,
            datapack_id=cfg.datapack_id,
            conversation_id=cfg.conversation_id,
        )
        self.timeout_s = timeout_s
        self._req_id = 0
        self._initialized = False
        self._conversation_id = cfg.conversation_id

    def ensure_conversation(self) -> str:
        if self._conversation_id:
            return self._conversation_id
        res = self._call_raw(
            "conversation_create",
            {"datapack_id": self.config.datapack_id, "title": "memcheck-session"},
        )
        cid = res.get("conversation_id") or res.get("id") or ""
        if not cid:
            raise RuntimeError(f"Meko conversation_create did not return conversation_id: {res}")
        self._conversation_id = str(cid)
        return self._conversation_id

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        args = dict(arguments)
        if name != "conversation_create" and "conversation_id" not in args:
            args["conversation_id"] = self.ensure_conversation()
        return self._call_raw(name, args)

    def _call_raw(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if not self._initialized:
            self._rpc(
                "initialize",
                {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "memcheck", "version": "0.1.0"},
                },
            )
            self._initialized = True
        res = self._rpc("tools/call", {"name": name, "arguments": arguments})
        if "error" in res:
            raise RuntimeError(f"Meko MCP tool '{name}' failed: {res['error']}")
        result = res.get("result", {})
        if result.get("isError"):
            raise RuntimeError(f"Meko MCP tool '{name}' error: {result}")
        for item in result.get("content", []):
            if item.get("type") == "text":
                try:
                    return json.loads(item["text"])
                except json.JSONDecodeError:
                    return {"text": item["text"]}
        return result

    def add_capsule(self, capsule: MemoryCapsule) -> dict[str, Any]:
        return self.call_tool(
            "memory_add",
            {
                "datapack_id": self.config.datapack_id,
                "text": capsule.claim,
                "metadata": {"memcheck_capsule": capsule.to_dict()},
            },
        )

    def promote_memories(self, memory_ids: list[str]) -> dict[str, Any]:
        """Promote verified memories into shared team knowledge."""
        return self.call_tool(
            "memory_promote",
            {"datapack_id": self.config.datapack_id, "memory_ids": memory_ids},
        )

    def upload_knowledge_file(self, file_path: Path) -> dict[str, Any]:
        """Upload a local ADR/style guide into Meko's knowledge base."""
        return self.call_tool(
            "knowledgebase_upload_file",
            {"datapack_id": self.config.datapack_id, "path": str(file_path.resolve())},
        )

    def log_decision_trace(
        self,
        *,
        input_text: str,
        output_text: str,
        plan: str = "",
        reasoning: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Record a decision receipt/reasoning trace in Meko's conversation log."""
        return self.call_tool(
            "conversation_add_message",
            {
                "datapack_id": self.config.datapack_id,
                "input": input_text,
                "output": output_text,
                "plan": plan,
                "reasoning": reasoning,
                "metadata": metadata or {},
            },
        )

    def put_artifact(
        self,
        filename: str,
        content: str,
        *,
        content_type: str = "application/json",
    ) -> dict[str, Any]:
        """Store a JSON/Markdown receipt or benchmark report as a Meko artifact."""
        encoded = base64.b64encode(content.encode("utf-8")).decode("ascii")
        return self.call_tool(
            "artifact_put",
            {
                "datapack_id": self.config.datapack_id,
                "filename": filename,
                "content_type": content_type,
                "content_base64": encoded,
            },
        )

    def search_capsules(self, query: str, limit: int = 5) -> dict[str, Any]:
        raw = self.call_tool(
            "context_search",
            {
                "datapack_id": self.config.datapack_id,
                "query": query,
                "limit": limit,
            },
        )
        raw_results = raw.get("results", [])
        if isinstance(raw_results, dict):
            candidates = raw_results.get("memory", [])
        elif isinstance(raw_results, list):
            candidates = raw_results
        else:
            candidates = raw.get("memories", [])

        results: list[dict[str, Any]] = []
        for item in candidates:
            if not isinstance(item, dict):
                continue
            meta = item.get("metadata") or {}
            cap_data = meta.get("memcheck_capsule")
            if isinstance(cap_data, dict):
                results.append(
                    {
                        "score": float(item.get("score", item.get("relevance", 0.0))),
                        "capsule": cap_data,
                    }
                )
        return {
            "match_quality": raw.get("match_quality", "empty" if not results else "medium"),
            "agent_hint": raw.get("agent_hint", ""),
            "results": results,
            "raw": raw,
        }

    def _rpc(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self._req_id += 1
        url = f"{self.config.base_url}/mcp"
        body = json.dumps(
            {"jsonrpc": "2.0", "id": self._req_id, "method": method, "params": params}
        ).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
            text = resp.read().decode("utf-8")
        for line in text.splitlines():
            if line.startswith("data: "):
                return json.loads(line[6:])
        return json.loads(text)


def search_verified(
    repo_root: Path,
    query: str,
    backend: MekoBackend,
    *,
    limit: int = 5,
    include_stale: bool = False,
) -> VerifiedSearchResponse:
    """Retrieve candidate memories from Meko and bind validity at act time."""
    raw = backend.search_capsules(query, limit=limit)
    oracle = RepoOracle(repo_root)

    hits: list[SearchHit] = []
    filtered_stale = 0
    invalid_statuses = {VerdictStatus.STALE, VerdictStatus.DANGLING, VerdictStatus.CONTRADICTED}

    for item in raw.get("results", []):
        cap = MemoryCapsule.from_dict(item["capsule"])
        ver = oracle.verify(cap)
        if ver.status in invalid_statuses and not include_stale:
            filtered_stale += 1
            continue
        hits.append(SearchHit(capsule=cap, score=float(item.get("score", 0.0)), verification=ver))

    quality = str(raw.get("match_quality", "empty" if not hits else "medium"))
    hint = str(raw.get("agent_hint", ""))
    if filtered_stale > 0 and not hits:
        quality = "empty"
        hint = (
            f"All {filtered_stale} retrieved candidate(s) were invalidated against "
            "current repo state; do not apply stale rules."
        )

    return VerifiedSearchResponse(
        query=query,
        match_quality=quality,
        agent_hint=hint,
        hits=hits,
        filtered_stale_count=filtered_stale,
    )
