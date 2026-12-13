# MemCheck Architecture

## Core Principle: Bind Validity at Act Time

Write-time memory systems assume a fact remains true until explicitly deleted. In active codebases, commits implicitly invalidate rules without anyone updating the memory store.

MemCheck separates **semantic retrieval** (handled by Meko) from **current-state validity** (handled deterministically at act time):

```text
Agent (Antigravity / OpenCode / Qwen 4 35B)
  │
  ├──► Meko MCP / REST (context_search, memory_add, knowledgebase, traces)
  │       └─ returns candidate Memory Capsules + match_quality + agent_hint
  │
  └──► MemCheck Oracle (act-time verification)
          ├─ Git / FS / AST / Version assertions (cached by commit_sha + tree_hash)
          ├─ YugabyteDB / Postgres assertion registry & audit receipts
          └─ Verdict: CURRENT | STALE | DANGLING | CONTRADICTED | UNVERIFIED
```

## Capsule Schema

Each memory capsule stores:
- `id`: unique capsule identifier
- `claim`: human/agent-readable rule or architecture decision
- `provenance`: `{commit_sha, file_hashes, author, as_of}`
- `assertion`: `{type, target, params}` (e.g. `path_exists`, `symbol_exists`, `version_gte`, `regex_present`, `regex_absent`)
- `trust_tier`: `proposed` | `ratified` | `deprecated`
- `supersedes`: optional ID of an earlier capsule

## Deterministic Oracle Types

1. `path_exists` — verifies a file or directory exists at the target commit/working tree.
2. `path_absent` — verifies a deprecated path is still absent (or flags if reintroduced).
3. `symbol_exists` — parses Python AST (extensible to JS/TS) to verify a class, function, or method exists in a file.
4. `version_gte` — checks `pyproject.toml` / `package.json` dependency constraints.
5. `regex_present` / `regex_absent` — verifies concrete pattern invariants in target files.

All checks are O(1) or single-file local reads, cached per `(commit_sha, working_tree_hash)` so repeated `context_search` calls add negligible latency.
