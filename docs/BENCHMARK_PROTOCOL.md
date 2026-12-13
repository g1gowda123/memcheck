# 4-Arm Paired Benchmark Protocol

## Research Grounding
- **StaleBench (`2611.19752`)**: `Contamination@k` and backwards retrieval rankings.
- **StateAuditor (`2608.01619`)**: IPA gap (agents know state is outdated yet still plan around it) + deterministic provenance/chronology verification.
- **Evaluating `AGENTS.md` (`2602.11988`)**: Static repo context files add >20% token cost with negligible/negative success gain.
- **SPORE Perception (`chronicle-spore`)**: Late binding + unverified absence (`ABSENCE.md`).

## Experimental Arms (Paired, Byte-Identical Inputs)

| Arm | Context / Memory | Validity Bound | Purpose |
|---|---|---|---|
| **A (`A_none`)** | Empty `[]` | — | Lower-bound floor |
| **B (`B_static`)** | Full capsule pool (`AGENTS.md` dump) | Write-time | Industry default (`2602.11988`) |
| **C (`C_prose`)** | Top-`k` (`k=5`) from shared overlap retriever | Write-time | Unverified shared memory |
| **D (`D_memcheck`)** | Bounded over-fetch (`3k`), verified by `RepoOracle`, keep first `k` valid | **Act-time** | Proposed system |

## Two-Table Reporting Design
1. **Oracle Accuracy vs. Git Truth:** `precision`, `recall`, `F1` (`tp`, `fp`, `fn`, `tn`) measuring how accurately `RepoOracle` detects invalidated rules.
2. **Pipeline Quality:** `Compliance Rate` (all valid rules retrieved *and* zero stale rules in context), `Contamination@5` (stale fraction of shown context), `context_items_avg`, and `context_tokens_avg`.
3. **Pre-registered Primary Metric:** `Compliance Rate` on `D_memcheck` vs `C_prose`, tested via exact two-sided McNemar test + 2,000-resample bootstrap 95% CI on paired delta (`D - C`).
