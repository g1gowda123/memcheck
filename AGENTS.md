# AGENTS.md

Minimal, high-signal instructions for coding agents (**OpenCode**, **Antigravity**) working on `memcheck`.

## Commands
- Run all tests: `python3 -m pytest -q`
- Audit a repo: `python3 -m memcheck.cli audit <repo> --store <capsules.json>`
- Gate workspace diff: `python3 -m memcheck.cli gate <repo> --store <capsules.json>`
- Start live demo UI: `python3 -m memcheck.cli serve <repo> --store <capsules.json>`

## Architecture Map
- `memcheck/models.py` — `MemoryCapsule`, `Provenance`, `Assertion`, `VerdictStatus`, `CapsuleStore`
- `memcheck/oracle.py` — `RepoOracle` (deterministic act-time checks: `path_exists`, `path_absent`, `symbol_exists`, `regex_present`, `regex_absent`, `version_gte`)
- `memcheck/gate.py` — `extract_git_diff()`, `evaluate_gate()`, `DecisionReceipt`
- `memcheck/meko_client.py` — `MekoMcpBackend`, `LocalCapsuleBackend`, `search_verified()`
- `memcheck/retrieval.py` — shared `tokenize()`, `overlap_score()`, `rank_capsules()`
- `memcheck/registry.py` — `SQLiteRegistry` & `PostgresRegistry` (YugabyteDB/Postgres schema for capsules + receipts)
- `memcheck/bench.py` — 4-arm paired benchmark + exact McNemar test
- `memcheck/server.py` — stdlib HTTP server + `memcheck/static/index.html`

## Invariants
- Sequential handoff only: one agent works on this repo at a time; run `audit`/`gate` at session boundaries.
- Keep core package zero-dependency (Python 3.11+ stdlib only); `psycopg` is optional for YugabyteDB/Postgres.
- Never let `RepoOracle` resolve paths outside `repo_root`.
- Every PR/commit must pass `python3 -m pytest -q` before handoff.
