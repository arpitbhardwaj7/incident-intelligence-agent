"""
Pure RAG agent — no LLM. Finds similar historical incidents.
Skipped for P3/P4 alerts (severity_int >= 3).
"""
from retrieval.hybrid_retriever import hybrid_search


async def historian_agent(state: dict) -> dict:
    severity_int = state.get("severity_int", 2)

    if severity_int >= 3:
        return {
            "historical_incidents": [],
            "historian_skipped": True,
        }

    service = state.get("service", "")
    category = state.get("root_cause_category", "")
    summary = state.get("triage_summary", "")
    query = f"{service} {category} {summary}".strip()

    results = hybrid_search(query, "postmortems", top_k=5)

    incidents = []
    for doc in results:
        meta = doc.get("metadata", {})
        incidents.append({
            "id": doc["id"],
            "company": meta.get("company", "Unknown"),
            "description": meta.get("description", ""),
            "url": meta.get("url", ""),
            "text": doc["text"][:600],
            "rrf_score": round(doc.get("rrf_score", 0.0), 4),
        })

    return {
        "historical_incidents": incidents,
        "historian_skipped": False,
    }
