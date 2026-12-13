# MemCheck

**Live-repo grounded memory for coding agents — built on [Meko](https://mekodata.ai/) & YugabyteDB.**

Coding agents share rules and architecture decisions in memory, but codebases evolve. When a module is refactored or a dependency changes, write-time memories silently rot: agents retrieve dead rules with high semantic similarity and ship broken code or reject valid PRs.

**MemCheck** extends Meko with **act-time executable assertions**:
- Every stored rule is a **Memory Capsule** (`claim · provenance · assertion · trust_tier · supersedes`).
- Before an agent acts on a retrieved memory, MemCheck verifies its assertion deterministically against the live repository (git state, Python AST, regex invariants, package versions) and logs verifications & receipts to **YugabyteDB / Postgres** (with zero-dependency SQLite fallback).
- Stale rules are flagged with the exact offending commit SHA, blocked at PR/commit time, and superseded in Meko—never silently followed.

---

## Quickstart

```bash
# 1. Run unit tests (zero third-party runtime dependencies)
python3 -m pytest -q

# 2. Run the 45-second failure-and-save demo
python3 examples/run_demo.py

# 3. Launch the interactive Live Demo Web UI (mid-refactor state)
python3 examples/run_demo.py --serve --port 8765

# 4. Self-audit this repository
python3 -m memcheck.cli audit . --store capsules.json
python3 -m memcheck.cli health . --store capsules.json
python3 -m memcheck.cli gate . --store capsules.json
```

---

## CLI Reference

| Command | Purpose |
|---|---|
| `memcheck init <repo> [--hook]` | Initialize `capsules.json` and optional `.git/hooks/pre-commit` gate |
| `memcheck audit <repo> --store <file>` | Verify all capsules (`CURRENT`, `STALE`, `DANGLING`, `CONTRADICTED`, `UNVERIFIED`) |
| `memcheck gate <repo> --store <file>` | Block diffs citing dead memories or violating ratified rules; emit `DecisionReceipt` |
| `memcheck review <repo> --store <file>` | Run PR review via Strata (`Qwen 4 35B`) or deterministic fallback |
| `memcheck health <repo> --store <file>` | Print assertion coverage & stale rate summary |
| `memcheck extract-scenarios <repo> --out <file>` | Mine real deletion/refactor commits (read-only) into benchmark scenarios |
| `memcheck bench <repo> --scenarios <file> [--markdown]` | Run 4-arm paired benchmark (`A`–`D`) + exact McNemar test |
| `memcheck serve <repo> --store <file>` | Start the live demo web UI (`/api/audit`, `/api/health`, `/api/search`, `/api/gate`) |

---

## Measured Retrieval + Oracle Benchmark (30 Real `chronicle-spore` Git Scenarios)

Run via `memcheck extract-scenarios` + `memcheck bench --markdown` (paired, 6-capsule pools, `k=5`, `3x` bounded over-fetch):

- **Oracle vs Git Truth:** `P=1.0000 · R=1.0000 · F1=1.0000` (`tp=30, fp=0, fn=0, tn=150`)

| Arm | Compliance | Compliant/Total | Contamination@5 | Avg Items | Avg Tokens |
|---|---:|---:|---:|---:|---:|
| `A_none` | 0.00% | 0/30 | 0.00% | 0.00 | 0.0 |
| `B_static` | 0.00% | 0/30 | 16.67% | 6.00 | 143.7 |
| `C_prose` | 0.00% | 0/30 | 20.00% | 5.00 | 122.0 |
| `D_memcheck` | 100.00% | 30/30 | 0.00% | 5.00 | 119.2 |

- **Exact McNemar `p` (`C` vs `D`):** `< 1e-6` (`30/30` discordant pairs favoring `D`) · **Paired Delta 95% CI:** `[+1.0000, +1.0000]`

---

## Sequential ADLC Handoff

Only one coding agent works on the repository at a time, sharing one Meko datapack across sessions:
1. **Antigravity (`agy`)** — designs/ratifies architectural capsules.
2. **OpenCode (free tier)** — picks up the next task cold, runs `memcheck audit` / `memcheck gate`.
3. **Qwen 4 35B (via Strata)** — runs `memcheck review` against verified-current memories and emits a trace receipt.

See [docs/MEKO_LOCAL_SETUP.md](docs/MEKO_LOCAL_SETUP.md), [docs/OPENCODE_SETUP.md](docs/OPENCODE_SETUP.md), [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), and [docs/BENCHMARK_PROTOCOL.md](docs/BENCHMARK_PROTOCOL.md).
