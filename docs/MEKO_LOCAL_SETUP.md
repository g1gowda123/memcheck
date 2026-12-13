# Local Open-Source Meko Setup

Run **Meko** locally (Apache 2.0, zero cloud quota cost) for all development, schema verification, and 4-arm benchmarking. Reserve **Meko Cloud** strictly for the final hosted hackathon demo link.

---

## 1. Install & Start Meko

```bash
# Install into ~/.local/bin (no sudo required)
curl -fsSL https://mekodata.ai/install.sh | sh

# Or if you prefer manual start without login service:
curl -fsSL https://mekodata.ai/install.sh | sh -s -- --non-interactive --no-service
meko start
meko status
```

Once `Context engine` shows `ready`:
- **Web UI:** `http://127.0.0.1:7777` (`meko ui`)
- **MCP Endpoint (Streamable HTTP):** `http://127.0.0.1:7777/mcp`
- **REST API:** `http://127.0.0.1:7777/api/v1` (requires Bearer token)

---

## 2. Connect Coding Agents (Sequential Handoff)

### OpenCode (Free Tier)
```bash
meko agent connect opencode
```

### Antigravity (`agy`) or Other MCP Clients
Print the local Streamable HTTP URL and Bearer token:
```bash
meko agent connect
```

### List Datapacks & Get UUID
```bash
meko-cli datapacks --json
```

---

## 3. Verified Meko MCP Wire Details (`1.20261210.0`)

Tested live against `http://127.0.0.1:7777/mcp` via `memcheck.meko_client.MekoMcpBackend`:
- **`datapack_id` must be the UUID** (e.g. from `meko-cli datapacks --json`), not the human name `"default"`.
- **`conversation_id` is required** on MCP tool calls (`MekoMcpBackend.ensure_conversation()` calls `conversation_create` automatically if omitted).
- **`context_search`** returns `results: {"knowledge_base": [...], "memory": [...]}`; MemCheck reads `metadata.memcheck_capsule` from `results.memory` and verifies each capsule against the live repo before returning hits.
- **`memory_search`** returns `results: [...]` directly as a list.

---

## 4. Python Usage with Live Local Meko

```python
from pathlib import Path
from memcheck.meko_client import MekoConfig, MekoMcpBackend, search_verified

# Automatically reads local token via `meko agent connect`
backend = MekoMcpBackend(MekoConfig(datapack_id="<your-datapack-uuid>"))
verified = search_verified(Path("."), "auth token service", backend)
print(verified.to_dict())
```
