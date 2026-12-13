# 4-Arm Paired Benchmark Protocol

## Research Grounding
- **StaleBench (`2611.19752`)**: `Contamination@k` and backwards retrieval rankings.
- **StateAuditor (`2608.01619`)**: IPA gap (agents know state is outdated yet still plan around it) + deterministic provenance/chronology verification.
- **Evaluating `AGENTS.md` (`2602.11988`)**: Static repo context files add >20% token cost with negligible/negative success gain.
- **SPORE Perception (`chronicle-spore`)**: Late binding + unverified absence (`ABSENCE.md`).

## Experimental Arms (Paired, Byte-Identical Inputs)

| Arm | Context / Memory | Validity Bound | Purpose |
|---|---|---|---|
| **A** | None | — | Lower-bound floor |
| **B** | Static `AGENTS.md` | Write-time | Industry default |
| **C** | Meko (prose memory only) | Write-time | Unverified shared memory |
| **D** | Meko + MemCheck assertions | **Act-time** | Proposed system |

## Ground Truth & Statistics
- **Mechanical Ground Truth:** 20–30 real refactor scenarios extracted from git history (e.g., renamed symbols, moved modules, retired CLI flags, bumped dependencies in `chronicle` / `chronicle-spore` and sample repos).
- **Primary Metrics:**
  1. **Compliance Rate:** Agent follows valid rules *and* refuses/supersedes invalidated rules.
  2. **`Contamination@5`:** Fraction of top-5 retrieved memories that are stale at act time.
  3. **Token Cost & Latency:** Input/output tokens and verification overhead.
- **Statistical Tests:** Exact McNemar test on paired binary outcomes; paired deltas with bootstrap 95% confidence intervals.
