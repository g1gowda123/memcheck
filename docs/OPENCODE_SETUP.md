# OpenCode + Antigravity + Strata Setup

This project uses **sequential session handoff**: **one agent works on the repo at a time** (**Antigravity (`agy`)**, **OpenCode (free tier)**, or local **Qwen 4 35B via Strata**), sharing one **Meko** datapack across sessions.

## 1. Connect Meko MCP (Shared Memory)
Run open-source Meko locally first (zero cloud quota cost — see [MEKO_LOCAL_SETUP.md](MEKO_LOCAL_SETUP.md)):

```bash
meko start
meko status
meko agent connect opencode
```

To inspect the MCP URL and Bearer token for **Antigravity (`agy`)** or custom scripts:
```bash
meko agent connect
meko-cli datapacks --json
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
