# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

---

## Project Overview

**Incident Intelligence Agent** is an automated SRE triage system. A production alert fires → a 6-agent LangGraph pipeline runs → returns a root cause explanation (with confidence score), a cited remediation plan, and (after resolution) a post-mortem draft.

Target roles demonstrated: GenAI Developer, RAG Engineer, SDE — LangGraph agents, Hybrid RAG, RAGAS evaluation, MCP server, FastAPI, Docker.

---

## Recommended Build Order

`ingestion → retrieval layer → agents → FastAPI → frontend → MCP → Docker → eval`

---

## Development Commands

```bash
# Setup
python -m venv venv && venv\Scripts\activate   # Windows
pip install -r backend/requirements.txt
pip install -r mcp_server/requirements.txt
cp .env.example .env   # then add OPENAI_API_KEY

# First-time data + index build (run once, from repo root)
python ingestion/ingest_all.py

# Backend (hot reload)
cd backend && uvicorn main:app --host 0.0.0.0 --port 8000 --reload

# MCP server
python mcp_server/server.py

# RAGAS evaluation
cd backend && python eval/run_eval.py   # outputs eval/results.json

# Docker (full stack)
docker-compose up --build
# Backend: http://localhost:8000  |  MCP: http://localhost:8001/sse

# Re-index after data changes
python ingestion/ingest_all.py   # wipes and rebuilds ChromaDB + BM25

# Test a single agent in isolation (run from backend/)
python -c "
import asyncio
from agents.triage_agent import triage_agent
state = {'alert_text': 'Redis memory at 95%', 'session_id': 'test-123'}
print(asyncio.run(triage_agent(state)))
"
```

### Example alert texts for testing
```
Redis on payments-service: used_memory 14.2GB / maxmemory 15GB (94.7%). Evicted keys: 42000 in last 5m. Latency p99 increased from 2ms to 180ms.

PostgreSQL replica lag on orders-db has exceeded 5 minutes. Primary at 98% CPU. Slow query log showing 400ms+ queries on transactions table. Connection pool at 95/100.

Kubernetes pod payments-api-7d9f8b in namespace production: CrashLoopBackOff. OOMKilled 3 times in last 10 minutes. Last exit code: 137. Memory limit: 512Mi.

Nginx upstream errors on api-gateway: 502 rate 12% (normal < 0.1%). upstream timed out (110: Connection timed out) in upstream response.
```

---

## Environment Variables (`.env`)

```
OPENAI_API_KEY=sk-...
EMBEDDING_MODEL=all-MiniLM-L6-v2
CHROMA_PERSIST_DIR=./chroma_db
SQLITE_DB_PATH=./incidents.db
BACKEND_HOST=0.0.0.0
BACKEND_PORT=8000
MCP_PORT=8001
MAX_POSTMORTEM_CHARS=8000
SCRAPE_CONCURRENCY=10
```

Loaded via `pydantic_settings.BaseSettings` in `backend/config.py`.

---

## Architecture

### Request flow

```
POST /api/analyze
  → creates IncidentSession (async SQLite via SQLAlchemy)
  → launches asyncio.Task: build_pipeline().invoke(state)
  → returns {session_id, status: "running"}

Frontend polls GET /api/sessions/{id}/status every 1500ms
  → on complete: GET /api/sessions/{id}/result

POST /api/sessions/{id}/resolve
  → launches postmortem_agent as asyncio.Task (background, not in graph)
```

### LangGraph pipeline graph

```
triage → historian → runbook → diagnostician → recommender → END
```

Post-mortem is **NOT in the graph** — it runs as a background `asyncio.Task` after `/resolve`.

### Non-obvious design decisions

- **Historian and Runbook are pure RAG (no LLM)** — demonstrates knowing when not to use an LLM; retrieval alone is sufficient for these steps.
- **Historian is skipped for P3/P4** (`severity_int >= 3`) — not worth the latency for low-severity incidents; sets `historian_skipped: true`.
- **Runbook results are re-sorted by `step_number` ascending** after RRF fusion — preserves coherent procedure order.
- **Post-mortem runs after resolution**, not during — it requires full incident context including resolution details.

### Shared pipeline state (`PipelineState` TypedDict in `agents/pipeline.py`)

```python
# Input
alert_text: str
session_id: str

# Triage output
service: str           # "redis" | "postgresql" | "kubernetes" | "nginx"
severity: str          # "P0"–"P4"
severity_int: int      # 0–4
root_cause_category: str
triage_summary: str

# Historian output
historical_incidents: list[dict]   # empty list for P3/P4
historian_skipped: bool

# Runbook output
runbook_steps: list[dict]          # sorted by step_number ascending

# Diagnostician output
root_cause_explanation: str
confidence_score: float            # 0.0–1.0
confidence_label: str              # "High" | "Medium" | "Low"

# Recommender output
remediation_plan: list[dict]       # {step_number, action, citation_type, citation_ref}
# citation_type: "RUNBOOK" | "INCIDENT" | "HEURISTIC"

# Post-mortem output
postmortem_draft: Optional[str]    # structured markdown

# Pipeline metadata
pipeline_status: str               # "running" | "complete" | "error"
current_agent: str
error: Optional[str]
completed_at: Optional[str]
```

### Agent summary

| Agent | Type | Key behavior |
|---|---|---|
| **Triage** | LLM (GPT-4o) | Returns strict JSON: service, severity, severity_int, root_cause_category, triage_summary |
| **Historian** | Pure RAG, no LLM | Skipped for P3/P4. `hybrid_search(query, "postmortems", top_k=5)` |
| **Runbook** | Pure RAG, no LLM | `hybrid_search(query, "runbooks", top_k=8, filter_metadata={"service": state["service"]})` |
| **Diagnostician** | LLM (GPT-4o) | Input: triage + historical_incidents + runbook_steps → root_cause_explanation + confidence_score |
| **Recommender** | LLM (GPT-4o) | Generates remediation_plan; each step tagged RUNBOOK, INCIDENT, or HEURISTIC |
| **Post-Mortem** | LLM (GPT-4o) | Background task after resolve. Structured markdown from full pipeline state |

---

## Hybrid Retrieval (`retrieval/hybrid_retriever.py`)

**Reciprocal Rank Fusion (RRF):**
1. BM25 search top 20 (pickle-persisted: `{CHROMA_PERSIST_DIR}/bm25_{collection}.pkl`)
2. ChromaDB vector search top 20 (3 collections: `postmortems`, `runbooks`, `alerts`)
3. Normalize both to ranks (1 = best)
4. `rrf_score = 0.6 × vector_rrf + 0.4 × bm25_rrf`
5. Sort descending → fetch full metadata for top k

BM25 auto-rebuilds from ChromaDB if pickle is missing. Embedding model: `all-MiniLM-L6-v2`.

---

## Data Sources

| Source | Script | Output |
|---|---|---|
| Real post-mortems scraped from `danluu/post-mortems` | `ingestion/scrape_postmortems.py` | `data/postmortems/postmortem_{index:04d}.json` (150–250 files) + `manifest.json` |
| GPT-4o runbooks (4 services × ~6 failure modes = 24) | `ingestion/generate_runbooks.py` | `data/runbooks/{service}_{procedure}.json` |
| GPT-4o alert definitions | `ingestion/generate_alerts.py` | `data/alerts/alert_definitions.json` |

**Scraper fallback:** if `<50` post-mortems scraped, GPT-4o writes 300–600 word post-mortems for hardcoded famous incidents (GitHub 2012 MySQL split-brain, Amazon EBS 2011, Cloudflare 2019 BGP, etc.).

**Runbook coverage:** Redis (high_memory_response, connection_exhaustion, replication_lag, cluster_failover, ...), PostgreSQL (slow_query, connection_pool_exhaustion, replication_lag, disk_full, deadlock, vacuum_bloat), Kubernetes (crashloopbackoff, oomkilled, node_not_ready, pv_issue, hpa_not_scaling, evicted_pods), Nginx (502_bad_gateway, high_latency, ssl_expiry, rate_limit, upstream_health, config_reload).

---

## FastAPI Endpoints (`backend/main.py`)

| Method | Path | Notes |
|---|---|---|
| `POST` | `/api/analyze` | Creates session, starts pipeline as asyncio.Task, returns `{session_id, status: "running"}` |
| `GET` | `/api/sessions/{id}/status` | Returns current_agent, pipeline_status, service, severity, etc. |
| `GET` | `/api/sessions/{id}/result` | Full PipelineState dict (only meaningful when status = "complete") |
| `POST` | `/api/sessions/{id}/resolve` | Launches postmortem_agent as background asyncio.Task |
| `GET` | `/api/sessions` | List all sessions (history sidebar) |
| `GET` | `/api/sessions/{id}` | Single session full state (history row click) |
| `GET` | `/api/health` | `{status: "ok", indexed_documents: {postmortems: N, runbooks: M, alerts: K}}` |
| `POST` | `/api/incidents` | MCP: ingest new post-mortem into live index |

Frontend served from `../frontend/` via `StaticFiles` mount — `http://localhost:8000/` is the SPA, `/api/` is the API.

### Database model (`db/models.py`)

`IncidentSession` table: id (UUID), alert_text, service, severity, root_cause_category, confidence_score, pipeline_status, current_agent, full_state (JSON blob of full PipelineState), postmortem_draft, resolved, created_at, completed_at, resolved_at.

---

## Frontend (`frontend/`)

Plain HTML5/CSS3/vanilla JS (ES6+). Terminal dark theme (GitHub dark palette, JetBrains Mono). No build tools.

Polling: `POST /api/analyze` → get session_id → `setInterval(1500ms)` on `/status` → on complete: `/result` → render + refresh history sidebar. Citation badges: RUNBOOK = blue, INCIDENT = purple, HEURISTIC = gray.

---

## MCP Server (`mcp_server/server.py`)

FastMCP on port 8001. Proxies to backend. Register in Claude Desktop:
```json
{"mcpServers": {"incident-intelligence": {"url": "http://localhost:8001/sse"}}}
```

Tools exposed: `search_incidents`, `analyze_alert`, etc. Lets on-call engineers query via natural language in Claude Desktop.

---

## RAGAS Evaluation (`backend/eval/`)

20 held-out cases in `eval/test_cases.json`. Each case has: `id`, `alert_text`, `expected_service`, `expected_severity`, `expected_root_cause_category`, `expected_runbook_section`, `relevant_postmortem_keywords`.

Metrics in `eval/run_eval.py`:
1. **Category Accuracy** — `root_cause_category` exact match (score out of 20)
2. **Faithfulness** — LLM answers grounded in retrieved chunks
3. **Context Precision** — retrieved chunks relevant to query
4. **Context Recall** — retrieved chunks contain expected keywords

Output: `eval/results.json`.

---

## Docker

Two services in `docker-compose.yml`:
- **backend** (`Dockerfile.backend`): python:3.11-slim, port 8000, mounts `chroma_db/` as volume
- **mcp** (`Dockerfile.mcp`): python:3.11-slim, port 8001, `BACKEND_URL=http://backend:8000`

---

## End-to-End Verification Checklist

- [ ] `ingest_all.py` runs without error; reports document counts > 0
- [ ] `GET /api/health` returns `{status: "ok"}` with document counts > 0
- [ ] `POST /api/analyze` returns a `session_id`
- [ ] Polling `/status` shows `current_agent` advancing
- [ ] A P3 alert has `historian_skipped: true`
- [ ] `/result` contains a `remediation_plan` with at least one `RUNBOOK` citation
- [ ] `POST /resolve` triggers post-mortem generation
- [ ] History sidebar populates; clicking a row loads that session
- [ ] `eval/results.json` exists with RAGAS scores
- [ ] Claude Desktop can call `search_incidents("redis OOM")` and get results
- [ ] `docker-compose up` starts both services cleanly
