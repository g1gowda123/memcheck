# Project Brief — "MemCheck": Live-Repo Grounded Memory for Coding Agents

> **Event:** ContextCon: Remember Everything (YugabyteDB / Meko, HackerEarth)
> **Deadline:** 17 Jan 2027 · **Theme:** Theme 1 — *"One Memory, Every Coding Agent"* (ADLC)
> **Agent Stack:** Antigravity (`agy` / Google AI Pro) · OpenCode (free tier) · Local quantized Qwen 4 35B (via Strata) for automated PR review & benchmark runs

---

## 1. The Product Story (Why a Judge Cares in 45 Seconds)

Every team using multiple coding agents hits the same silent failure:
1. **Agent A** (e.g., Antigravity) learns an architecture rule or convention and saves it to shared Meko memory.
2. Days later, a commit refactors a module, renames a symbol, or bumps a dependency.
3. **Without MemCheck:** **Agent B** (e.g., OpenCode) starts a new task, retrieves the old rule from semantic memory with high similarity, and **confidently writes broken code or rejects a valid PR** because the memory silently rotted.
4. **With MemCheck (built on Meko + YugabyteDB/Postgres):** MemCheck binds memory validity **at act time** against the live repository (git + AST + dependency state). It flags the dead rule as `STALE` with the exact offending commit SHA, supersedes it in Meko, and gives the PR reviewer / coding agent a verified, auditable decision receipt.

**Core Thesis:** *Every other memory layer binds validity at write time. MemCheck extends Meko with sparse, deterministic act-time assertions—so coding agents never act on dead rules or mistake an empty search for "no rule applies."*

---

## 2. How It Elevates Meko (30% Judging Criterion)

Rather than competing with Meko, **MemCheck turns Meko into a live-repo-grounded ADLC engine**:

| Meko / YugabyteDB Surface | How MemCheck Uses It |
|---|---|
| **Datapacks** | Shared project datapack + org-standards datapack across **OpenCode**, **Antigravity (`agy`)**, and local **Qwen 4 35B** PR reviewer |
| **Knowledge base** | ADRs and style guides uploaded (`knowledgebase_upload_document`) and cross-checked against repo state |
| **Memory & Learnings** | Structured **Memory Capsules** (`claim · provenance · assertion · trust_tier · supersedes`); human/maintainer ratification promotes verified learnings |
| **`context_search` (`match_quality` + `agent_hint`)** | Distinguishes a *weak/empty* search from a *clean* one so agents don't hallucinate "no convention exists" (false absence) |
| **YugabyteDB / Postgres** | Assertion registry, verification cache `(commit_sha, tree_hash)`, and audit receipts stored in YugabyteDB/Postgres (local/sidecar if Meko Cloud hides raw SQL) |
| **Decision Traces & Artifacts** | Every PR gate and review outputs a trace-backed receipt: *which memories were retrieved, which assertions passed/failed at commit `SHA`, and why the diff was allowed or blocked* |

> **Day-1 Verification Gate:** Inspect the local open-source Meko MCP server (`github.com/yugabyte/meko`) to confirm exact tool names (`context_search`, `memory_add`, `knowledgebase_upload_document`, self-learning/trace/token tools) before building the Meko adapter.

---

## 3. What Gets Built

### A. Core Engine (`memcheck` CLI + Python library)
- `memcheck audit <repo>` — Checks all Meko memory capsules against the live repo (`CURRENT` / `STALE` / `DANGLING` / `CONTRADICTED` / `UNVERIFIED`), citing exact commit SHAs and AST/file evidence.
- `memcheck gate` — Pre-commit / PR-review gate that checks a diff against **verified-current** Meko memories and blocks changes that violate live rules (or flags justifications citing dead rules).
- `memcheck bench --arms=4` — Paired, byte-identical evaluation harness.

### B. Thin Live Web Demo (Required Submission Demo Link)
A lightweight, zero-framework web UI (`memcheck serve`, deployable as a live link) where a judge can interactively:
1. Switch between repo commits (before and after a breaking refactor),
2. Watch Meko capsules flip from `CURRENT` → `STALE` with exact git/AST proof,
3. Trigger a live **OpenCode / Qwen 4 35B PR Review** and inspect the trace-backed decision receipt and 4-arm comparison chart.

### C. Cross-Agent Sequential ADLC Workflow (One Agent at a Time)
- **Session 1 (Antigravity / `agy`):** Designs/documents an ADR and stores the capsule in Meko.
- **Session 2 (OpenCode, sequential handoff):** Picks up the next task cold from the same Meko datapack, implements code, and runs `memcheck gate`.
- **Session 3 (Local Qwen 4 35B PR Reviewer via Strata):** Reviews the diff against Meko memories + MemCheck assertion verdicts and emits a trace receipt.

---

## 4. Research Grounding & Evaluation Design

Grounded in 2026 memory-staleness literature (`StaleBench` 2611.19752, `StateAuditor` 2608.01619, `STALE` 2605.06527, `StateMem` 2608.19652, and the ETH `AGENTS.md` study 2602.11988) and transferring the *late-binding* & *unverified-absence* findings from the author's **SPORE Perception** work:

| Arm | Setup | Validity Bound | Role in Eval |
|---|---|---|---|
| **A** | No memory | — | Floor |
| **B** | Static `AGENTS.md` | Write-time, monolithic | Industry default (`2602.11988`: +20% cost, no gain) |
| **C** | Meko (prose only, no assertions) | Write-time | Baseline shared memory |
| **D** | **Meko + MemCheck assertions** | **Act-time (git/AST/Postgres)** | **Our contribution** |

**Primary Headline Metric:** **Compliance Rate** (retrieved rule followed *and* dead rule rejected) + **`Contamination@5`** (stale rules in top-5 retrieved context), paired on **20–30 real git-history scenarios** (including real refactors from `chronicle` / `chronicle-spore`) with exact McNemar test and bootstrap 95% CIs.

---

## 5. Five-Week Execution Plan

- **Week 1 (Now):** Verify local Meko MCP tools · Build Capsule & Assertion schema · Build deterministic Git/AST/Version oracle (`path_exists`, `symbol_exists`, `module_exports`, `version_gte`, `regex_absent`) · Unit tests on real repos.
- **Week 2:** Meko REST/MCP client + YugabyteDB/Postgres assertion registry · `memcheck audit` & `memcheck gate` · Cross-agent setup (`agy` + `opencode` + `qwen`).
- **Week 3:** `match_quality` / false-absence handling + maintainer ratification flow + Qwen 4 35B PR reviewer.
- **Week 4:** Thin Live Demo Web UI (`memcheck serve`) + 4-arm paired benchmark on 20–30 real git scenarios + charts.
- **Week 5 (Feature freeze Day 28):** Hosted demo deployment · <5 min demo video (opening with the 45-second failure-and-save) · Deck · Public repo polish.
