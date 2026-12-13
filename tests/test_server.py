"""Tests for the MemCheck Live Demo HTTP server."""

from __future__ import annotations

import json
import threading
import urllib.request
from pathlib import Path

from memcheck.models import Assertion, CapsuleStore, MemoryCapsule, Provenance
from memcheck.server import create_server


def test_server_endpoints(tmp_path: Path) -> None:
    (tmp_path / "main.py").write_text("def run(): return 1\n", encoding="utf-8")
    store_path = tmp_path / "capsules.json"
    CapsuleStore(
        [
            MemoryCapsule(
                id="c-live",
                claim="Keep run() in main.py",
                provenance=Provenance("abc", "agent-a", "2026-12-13T00:00:00Z"),
                assertion=Assertion("symbol_exists", "main.py", {"symbol": "run"}),
            ),
            MemoryCapsule(
                id="c-dead",
                claim="Keep old_run() in main.py",
                provenance=Provenance("abc", "agent-a", "2026-12-13T00:00:00Z"),
                assertion=Assertion("symbol_exists", "main.py", {"symbol": "old_run"}),
            ),
        ]
    ).save(store_path)

    server = create_server(tmp_path, store_path, host="127.0.0.1", port=0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/") as resp:
            assert resp.status == 200
            assert "MemCheck" in resp.read().decode("utf-8")

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/audit") as resp:
            audit_data = json.loads(resp.read().decode("utf-8"))
            assert len(audit_data["capsules"]) == 2

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health") as resp:
            health_data = json.loads(resp.read().decode("utf-8"))
            assert health_data["total"] == 2
            assert health_data["current"] == 1
            assert health_data["invalid"] == 1

        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/search",
            data=json.dumps({"query": "main.py", "include_stale": False}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            search_data = json.loads(resp.read().decode("utf-8"))
            assert search_data["filtered_stale_count"] == 1
            assert [h["capsule"]["id"] for h in search_data["hits"]] == ["c-live"]

        bench_req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/bench",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(bench_req)
            assert False, "Expected 400 when scenarios_path is unset"
        except urllib.error.HTTPError as exc:
            assert exc.code == 400
    finally:
        server.shutdown()
        server.server_close()
