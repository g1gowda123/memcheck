"""Lightweight stdlib HTTP server for the MemCheck Live Demo UI."""

from __future__ import annotations

import json
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from memcheck.gate import DiffInfo, evaluate_gate, extract_git_diff
from memcheck.lifecycle import compute_memory_health
from memcheck.meko_client import LocalCapsuleBackend, search_verified
from memcheck.models import CapsuleStore
from memcheck.oracle import RepoOracle

STATIC_DIR = Path(__file__).parent / "static"


class MemCheckHandler(BaseHTTPRequestHandler):
    """Serves the static demo UI and JSON API endpoints."""

    def __init__(
        self,
        *args: Any,
        repo_root: Path,
        store_path: Path,
        **kwargs: Any,
    ) -> None:
        self.repo_root = repo_root
        self.store_path = store_path
        super().__init__(*args, **kwargs)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/" or self.path == "/index.html":
            html = (STATIC_DIR / "index.html").read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)
            return

        if self.path == "/api/audit":
            store = CapsuleStore.load(self.store_path)
            results = RepoOracle(self.repo_root).audit(store.capsules)
            self._send_json(
                {
                    "repo": str(self.repo_root.resolve()),
                    "capsules": [
                        {
                            "capsule": cap.to_dict(),
                            "verification": {
                                "status": res.status.value,
                                "reason": res.reason,
                                "commit_sha": res.commit_sha,
                                "evidence": res.evidence,
                            },
                        }
                        for cap, res in zip(store.capsules, results)
                    ],
                }
            )
            return

        if self.path == "/api/health":
            store = CapsuleStore.load(self.store_path)
            health = compute_memory_health(self.repo_root, store.capsules)
            self._send_json(health.to_dict())
            return

        self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}

        if self.path == "/api/search":
            query = str(body.get("query", ""))
            include_stale = bool(body.get("include_stale", False))
            backend = LocalCapsuleBackend(self.store_path)
            resp = search_verified(
                self.repo_root,
                query,
                backend,
                include_stale=include_stale,
            )
            self._send_json(resp.to_dict())
            return

        if self.path == "/api/gate":
            store = CapsuleStore.load(self.store_path)
            changed = body.get("changed_files")
            if isinstance(changed, list):
                diff = DiffInfo(changed_files=[str(x) for x in changed], diff_text="")
            else:
                diff = extract_git_diff(self.repo_root)
            cited = [str(x) for x in body.get("cited_ids", [])]
            receipt = evaluate_gate(self.repo_root, store.capsules, diff, cited_ids=cited)
            self._send_json(receipt.to_dict())
            return

        self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)

    def _send_json(self, payload: dict[str, Any], status: HTTPStatus = HTTPStatus.OK) -> None:
        raw = json.dumps(payload, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def create_server(
    repo_root: Path,
    store_path: Path,
    host: str = "127.0.0.1",
    port: int = 8765,
) -> ThreadingHTTPServer:
    handler = partial(MemCheckHandler, repo_root=repo_root, store_path=store_path)
    return ThreadingHTTPServer((host, port), handler)
