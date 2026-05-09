"""
Pure RAG agent — no LLM. Retrieves relevant runbook steps for the affected service.
Results are already sorted by step_number ascending (done in hybrid_retriever).
"""
from retrieval.hybrid_retriever import hybrid_search


async def runbook_agent(state: dict) -> dict:
    service = state.get("service", "")
    category = state.get("root_cause_category", "")
    summary = state.get("triage_summary", "")
    query = f"{service} {category} {summary}".strip()

    results = hybrid_search(
        query,
        "runbooks",
        top_k=8,
        filter_metadata={"service": service} if service else None,
    )

    steps = []
    for doc in results:
        meta = doc.get("metadata", {})
        steps.append({
            "id": doc["id"],
            "service": meta.get("service", service),
            "procedure": meta.get("procedure", ""),
            "step_number": int(meta.get("step_number", 0)),
            "title": meta.get("title", ""),
            "description": meta.get("description", ""),
            "commands": meta.get("commands", "[]"),
            "expected_output": meta.get("expected_output", ""),
            "text": doc["text"][:400],
            "rrf_score": round(doc.get("rrf_score", 0.0), 4),
        })

    return {"runbook_steps": steps}
