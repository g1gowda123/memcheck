# MemCheck

**Live-repo grounded memory for coding agents — built on [Meko](https://mekodata.ai/) & YugabyteDB.**

Coding agents share rules and architecture decisions in memory, but codebases evolve. When a module is refactored or a dependency changes, write-time memories silently rot: agents retrieve dead rules with high semantic similarity and ship broken code or reject valid PRs.

**MemCheck** extends Meko with **act-time executable assertions**:
- Every stored rule is a **Memory Capsule** (`claim · provenance · assertion · trust_tier · supersedes`).
- Before an agent acts on a retrieved memory, MemCheck verifies its assertion deterministically against the live repository (git state, Python/JS AST, package versions) and caches the verdict in YugabyteDB/Postgres.
- Stale rules are flagged with the exact offending commit SHA and superseded in Meko—never silently followed.

## Quickstart

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# Run unit tests
pytest

# Audit a repository against a capsule store
memcheck audit /path/to/repo --store capsules.json
```

## Documentation

- [Project Brief & Hackathon Strategy](IDEA.md)
- [Architecture](docs/ARCHITECTURE.md)
- [4-Arm Benchmark Protocol](docs/BENCHMARK_PROTOCOL.md)
