import asyncio
import os
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import select

from config import settings
from db.models import AsyncSessionLocal, IncidentSession, init_db
from agents.pipeline import AGENT_NEXT, build_pipeline
from agents.postmortem_agent import postmortem_agent
from retrieval.bm25_index import invalidate_index
from retrieval.chroma_store import COLLECTION_NAMES, get_collection_count, upsert_documents


# ── Lifespan ──────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    yield


app = FastAPI(title="Incident Intelligence Agent", lifespan=lifespan)


# ── Pydantic request models ───────────────────────────────────────────────────

class AnalyzeRequest(BaseModel):
    alert_text: str


class IngestRequest(BaseModel):
    company: str
    url: str = ""
    description: str
    text: str


class SearchRequest(BaseModel):
    query: str
    collection: str = "postmortems"
    top_k: int = 5


# ── DB helpers ────────────────────────────────────────────────────────────────

async def _fetch_session(db, session_id: str) -> Optional[IncidentSession]:
    result = await db.execute(
        select(IncidentSession).where(IncidentSession.id == session_id)
    )
    return result.scalar_one_or_none()


async def _write_state(db, session_id: str, state: dict) -> None:
    row = await _fetch_session(db, session_id)
    if not row:
        return
    row.pipeline_status = state.get("pipeline_status", "running")
    row.current_agent = state.get("current_agent", "")
    row.service = state.get("service")
    row.severity = state.get("severity")
    row.root_cause_category = state.get("root_cause_category")
    row.confidence_score = state.get("confidence_score")
    if state.get("postmortem_draft"):
        row.postmortem_draft = state["postmortem_draft"]
    if state.get("pipeline_status") == "complete":
        try:
            row.completed_at = datetime.fromisoformat(state["completed_at"])
        except Exception:
            row.completed_at = datetime.utcnow()
    row.set_state(state)
    await db.commit()


# ── Background pipeline runner ────────────────────────────────────────────────

async def _run_pipeline(session_id: str, alert_text: str) -> None:
    async with AsyncSessionLocal() as db:
        merged: dict = {
            "alert_text": alert_text,
            "session_id": session_id,
            "pipeline_status": "running",
            "current_agent": "triage",
            "historical_incidents": [],
            "historian_skipped": False,
            "runbook_steps": [],
        }
        try:
            pipeline = build_pipeline()
            async for chunk in pipeline.astream(merged):
                for node_name, node_output in chunk.items():
                    merged.update(node_output)
                    merged["current_agent"] = AGENT_NEXT.get(node_name, "complete")
                    await _write_state(db, session_id, merged)

            merged["pipeline_status"] = "complete"
            merged["completed_at"] = datetime.utcnow().isoformat()
            await _write_state(db, session_id, merged)

        except Exception as exc:
            merged["pipeline_status"] = "error"
            merged["error"] = str(exc)
            await _write_state(db, session_id, merged)


async def _run_postmortem(session_id: str) -> None:
    async with AsyncSessionLocal() as db:
        row = await _fetch_session(db, session_id)
        if not row:
            return
        state = row.get_state()
        try:
            draft = await postmortem_agent(state)
            state["postmortem_draft"] = draft
            await _write_state(db, session_id, state)
        except Exception:
            pass  # post-mortem failure is non-fatal


# ── API routes ────────────────────────────────────────────────────────────────

@app.post("/api/analyze")
async def analyze(request: AnalyzeRequest):
    session_id = str(uuid.uuid4())
    initial_state = {
        "alert_text": request.alert_text,
        "session_id": session_id,
        "pipeline_status": "running",
        "current_agent": "triage",
    }
    async with AsyncSessionLocal() as db:
        row = IncidentSession(
            id=session_id,
            alert_text=request.alert_text,
            pipeline_status="running",
            current_agent="triage",
        )
        row.set_state(initial_state)
        db.add(row)
        await db.commit()

    asyncio.create_task(_run_pipeline(session_id, request.alert_text))
    return {"session_id": session_id, "status": "running"}


@app.get("/api/sessions/{session_id}/status")
async def get_status(session_id: str):
    async with AsyncSessionLocal() as db:
        row = await _fetch_session(db, session_id)
        if not row:
            raise HTTPException(status_code=404, detail="Session not found")
        state = row.get_state()
        return {
            "session_id": session_id,
            "pipeline_status": row.pipeline_status,
            "current_agent": row.current_agent,
            "service": row.service,
            "severity": row.severity,
            "root_cause_category": row.root_cause_category,
            "confidence_score": row.confidence_score,
            "historian_skipped": state.get("historian_skipped", False),
            "error": state.get("error"),
        }


@app.get("/api/sessions/{session_id}/result")
async def get_result(session_id: str):
    async with AsyncSessionLocal() as db:
        row = await _fetch_session(db, session_id)
        if not row:
            raise HTTPException(status_code=404, detail="Session not found")
        return row.get_state()


@app.post("/api/sessions/{session_id}/resolve")
async def resolve_session(session_id: str):
    async with AsyncSessionLocal() as db:
        row = await _fetch_session(db, session_id)
        if not row:
            raise HTTPException(status_code=404, detail="Session not found")
        if row.pipeline_status != "complete":
            raise HTTPException(status_code=400, detail="Pipeline not yet complete")
        row.resolved = True
        row.resolved_at = datetime.utcnow()
        await db.commit()

    asyncio.create_task(_run_postmortem(session_id))
    return {"session_id": session_id, "status": "resolved", "postmortem": "generating"}


@app.get("/api/sessions")
async def list_sessions():
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(IncidentSession)
            .order_by(IncidentSession.created_at.desc())
            .limit(50)
        )
        rows = result.scalars().all()
        return [
            {
                "session_id": r.id,
                "alert_text": (r.alert_text or "")[:120],
                "service": r.service,
                "severity": r.severity,
                "root_cause_category": r.root_cause_category,
                "confidence_score": r.confidence_score,
                "pipeline_status": r.pipeline_status,
                "resolved": r.resolved,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]


@app.get("/api/sessions/{session_id}")
async def get_session(session_id: str):
    async with AsyncSessionLocal() as db:
        row = await _fetch_session(db, session_id)
        if not row:
            raise HTTPException(status_code=404, detail="Session not found")
        return row.get_state()


@app.get("/api/health")
async def health():
    counts = {name: get_collection_count(name) for name in COLLECTION_NAMES}
    return {"status": "ok", "indexed_documents": counts}


@app.post("/api/search")
async def search(request: SearchRequest):
    from retrieval.hybrid_retriever import hybrid_search
    results = hybrid_search(request.query, request.collection, top_k=request.top_k)
    return {"query": request.query, "collection": request.collection, "results": results}


@app.post("/api/incidents")
async def ingest_incident(request: IngestRequest):
    doc_id = f"postmortem_api_{int(time.time())}"
    doc = {
        "id": doc_id,
        "company": request.company,
        "url": request.url,
        "description": request.description,
        "text": (
            f"{request.company}. {request.description}. {request.text}"
        )[:settings.max_postmortem_chars],
        "source": "api",
    }
    upsert_documents("postmortems", [doc])
    invalidate_index("postmortems")
    return {"id": doc_id, "status": "indexed", "collection": "postmortems"}


# ── Static frontend (must be last) ────────────────────────────────────────────

_frontend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "frontend"))
if os.path.isdir(_frontend_dir):
    app.mount("/", StaticFiles(directory=_frontend_dir, html=True), name="frontend")
