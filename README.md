# Incident Intelligence Agent

Automated SRE triage system: paste a production alert, get a root cause explanation, confidence score, and a cited remediation plan — powered by a 5-agent LangGraph pipeline and hybrid RAG.

---

## What It Does

A production alert fires → a LangGraph pipeline of 5 specialised agents runs in sequence → the system returns a root cause category, a detailed explanation with confidence score (0–100%), and a step-by-step remediation plan where every action is cited to a real runbook step or historical incident postmortem. After resolution, a structured post-mortem is generated automatically.

Covers four services out of the box: **Redis**, **PostgreSQL**, **Kubernetes**, **Nginx**.

---

## Architecture

```
POST /api/analyze
        │
        ▼
┌──────────────┐     ┌───────────────┐     ┌──────────────┐
│ Triage Agent │────▶│Historian Agent│────▶│ Runbook Agent│
│  (GPT-4o)   │     │  (pure RAG)   │     │  (pure RAG)  │
└──────────────┘     └───────────────┘     └──────────────┘
                             │                      │
                             ▼                      ▼
                    ┌─────────────────────────────────────┐
                    │        Diagnostician Agent          │
                    │  (GPT-4o — root cause + confidence) │
                    └─────────────────────────────────────┘
                                      │
                                      ▼
                          ┌───────────────────────┐
                          │   Recommender Agent   │
                          │ (GPT-4o — cited plan) │
                          └───────────────────────┘
                                      │
                                      ▼
                               Pipeline END
                          (Post-mortem runs as
                           background task on
                           /resolve, not in graph)
```

| Agent | Model | Role |
|---|---|---|
| **Triage** | GPT-4o | Classifies service, severity (P0–P4), root cause category |
| **Historian** | Pure RAG | Retrieves top-5 similar postmortems via hybrid search — skipped for P3/P4 |
| **Runbook** | Pure RAG | Fetches relevant runbook steps filtered by service |
| **Diagnostician** | GPT-4o | Produces root cause explanation + confidence score from triage + retrieved context |
| **Recommender** | GPT-4o | Generates remediation plan; each step cited as RUNBOOK, INCIDENT, or HEURISTIC |
| **Post-Mortem** | GPT-4o | Structured markdown post-mortem, triggered after incident resolution |

---

## Key Design Decisions

**Hybrid RAG with Reciprocal Rank Fusion**
BM25 (keyword) and ChromaDB (vector) searches are run independently, then fused using RRF: `score = 0.6 × vector_rrf + 0.4 × bm25_rrf`. This outperforms either method alone on short, jargon-heavy alert text.

**Historian and Runbook use no LLM**
Retrieval alone is sufficient for these steps. Skipping the LLM call here saves ~2–3 seconds per pipeline run with no quality loss.

**Historian skipped for P3/P4**
Low-severity incidents don't justify the latency of historical lookup. The triage agent's `severity_int` gates this step automatically.

**Runbook steps re-sorted by `step_number` after fusion**
RRF ranking surfaces the most relevant steps but breaks procedure order. Re-sorting after retrieval preserves coherent runbook sequences.

**RAGAS evaluation on 20 held-out cases**
Measures faithfulness, context precision, and response relevancy using the actual pipeline output — not mocked responses.

**MCP server for Claude Desktop**
On-call engineers can query the system in natural language directly from Claude Desktop without opening the web UI.

---

## Tech Stack

| Component | Technology |
|---|---|
| Agent orchestration | LangGraph (StateGraph) |
| LLM | OpenAI GPT-4o |
| Vector store | ChromaDB (`all-MiniLM-L6-v2` embeddings) |
| Keyword search | BM25 (rank-bm25, pickle-persisted) |
| Retrieval fusion | Reciprocal Rank Fusion (custom implementation) |
| Backend API | FastAPI + asyncio |
| Database | SQLite via SQLAlchemy (async) |
| MCP server | FastMCP |
| Evaluation | RAGAS (faithfulness, context precision, response relevancy) |
| Frontend | Vanilla HTML/CSS/JS — no framework |
| Containerisation | Docker + docker-compose |

---

## Quickstart

**Prerequisites:** Python 3.11, an OpenAI API key.

```bash
# 1. Clone and set up environment
git clone https://github.com/arpitbhardwaj7/incident-intelligence-agent.git
cd incident-intelligence-agent
py -3.11 -m venv venv
venv\Scripts\activate          # Windows
pip install -r backend/requirements.txt

# 2. Configure
cp .env.example .env
# Edit .env — add your OPENAI_API_KEY

# 3. Build data and indexes (calls GPT-4o-mini, takes ~3 minutes)
python ingestion/ingest_all.py

# 4. Run the backend
cd backend
uvicorn main:app --host 0.0.0.0 --port 8000 --reload
```

Open `http://localhost:8000` and paste an alert.

**Docker (full stack):**
```bash
python ingestion/ingest_all.py   # build data first
docker-compose up --build
# Backend: http://localhost:8000  |  MCP: http://localhost:8001/sse
```

### Example alerts to test

```
Redis on payments-service: used_memory 14.2GB / maxmemory 15GB (94.7%).
Evicted keys: 42000 in last 5m. Latency p99 increased from 2ms to 180ms.

PostgreSQL replica lag on orders-db has exceeded 5 minutes. Primary at 98% CPU.
Slow query log showing 400ms+ queries on transactions table. Connection pool at 95/100.

Kubernetes pod payments-api-7d9f8b in namespace production: CrashLoopBackOff.
OOMKilled 3 times in last 10 minutes. Last exit code: 137. Memory limit: 512Mi.

Nginx upstream errors on api-gateway: 502 rate 12% (normal < 0.1%).
upstream timed out (110: Connection timed out) in upstream response.
```

---

## API Reference

| Method | Endpoint | Description |
|---|---|---|
| `POST` | `/api/analyze` | Submit alert; returns `{session_id, status: "running"}` |
| `GET` | `/api/sessions/{id}/status` | Poll pipeline progress |
| `GET` | `/api/sessions/{id}/result` | Full result (meaningful when status = complete) |
| `POST` | `/api/sessions/{id}/resolve` | Mark resolved; triggers post-mortem generation |
| `GET` | `/api/sessions` | List recent sessions |
| `GET` | `/api/health` | Health check with indexed document counts |
| `POST` | `/api/search` | Direct hybrid search against a collection |
| `POST` | `/api/incidents` | Ingest a new postmortem into the live index |

---

## Evaluation

20 held-out test cases covering all four services and severity levels. Each case specifies expected service, severity, root cause category, expected runbook section, and relevant postmortem keywords.

```bash
cd backend
python eval/run_eval.py   # outputs eval/results.json
```

**Metrics:**

| Metric | Description |
|---|---|
| Category accuracy | Exact match on `root_cause_category` |
| Service accuracy | Exact match on classified service |
| Severity accuracy | Exact match on P0–P4 label |
| Runbook recall | Expected runbook section found in retrieved steps |
| Keyword recall | Fraction of expected postmortem keywords found in retrieved incidents |
| Faithfulness | RAGAS — LLM answer grounded in retrieved context |
| Context precision | RAGAS — retrieved chunks relevant to the query |
| Response relevancy | RAGAS — response addresses the alert |

---

## Project Structure

```
incident-intelligence-agent/
├── backend/
│   ├── agents/          # LangGraph pipeline + 5 agent modules
│   ├── retrieval/       # Hybrid retriever, ChromaDB store, BM25 index
│   ├── db/              # SQLAlchemy models (IncidentSession)
│   ├── eval/            # RAGAS evaluation (test_cases.json, run_eval.py)
│   ├── config.py        # Pydantic settings
│   └── main.py          # FastAPI app
├── frontend/            # Vanilla HTML/CSS/JS SPA
├── ingestion/           # Data generation + indexing scripts
├── mcp_server/          # FastMCP server (Claude Desktop integration)
├── data/                # Generated postmortems, runbooks, alert definitions
├── docker-compose.yml
├── Dockerfile.backend
└── Dockerfile.mcp
```

---

## Environment Variables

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
