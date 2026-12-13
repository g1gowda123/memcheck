# OpenCode + Antigravity + Strata Setup

This project uses **sequential session handoff**: **one agent works on the repo at a time** (**Antigravity (`agy`)**, **OpenCode (free tier)**, or local **Qwen 4 35B via Strata**), sharing one **Meko** datapack across sessions.

## 1. Connect Meko MCP (Shared Memory)
Point both OpenCode and Antigravity at the same Meko MCP server (local Apache-2.0 Meko on `http://127.0.0.1:7777/mcp` for iteration, or Meko Cloud `https://mcp.mekodata.ai/mcp` for the hosted demo).

```bash
# Verify local Meko status
curl -s http://127.0.0.1:7777/api/v1/status
```

## 2. Token-Saving Workflow for OpenCode Free Tier
1. Read `AGENTS.md` first (kept intentionally short to avoid context bloat).
2. Before modifying a module, query MemCheck-verified memories instead of dumping whole files:
   ```bash
   python3 -m memcheck.cli audit . --store capsules.json
   ```
3. Before finishing a task, run the gate + test suite:
   ```bash
   python3 -m memcheck.cli gate . --store capsules.json
   python3 -m pytest -q
   ```

## 3. YugabyteDB / Postgres Registry (Optional)
By default, `memcheck` uses SQLite (`.memcheck/registry.db`) for zero-setup local runs. To use YugabyteDB/Postgres:
```bash
pip install -e ".[postgres]"
export MEMCHECK_DATABASE_URL="postgresql://yugabyte:yugabyte@127.0.0.1:5433/yugabyte"
```
