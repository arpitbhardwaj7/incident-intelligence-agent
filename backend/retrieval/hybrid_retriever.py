from typing import Optional

from retrieval.chroma_store import query_collection, get_collection
from retrieval.bm25_index import get_bm25_index

_RRF_K = 60  # standard RRF constant


def hybrid_search(
    query: str,
    collection_name: str,
    top_k: int = 5,
    filter_metadata: Optional[dict] = None,
    vector_weight: float = 0.6,
    bm25_weight: float = 0.4,
) -> list[dict]:
    """
    Reciprocal Rank Fusion over vector + BM25 results.
    Returns top_k docs with full metadata, sorted by rrf_score descending.
    For "runbooks" collection, re-sorts by step_number ascending after fusion.
    """
    # Step 1: BM25 top 20
    bm25_index = get_bm25_index(collection_name)
    bm25_results: list[tuple[str, float]] = bm25_index.search(query, top_k=20)

    # Step 2: Vector top 20
    vector_results: list[dict] = query_collection(
        collection_name, query, top_k=20, filter_metadata=filter_metadata
    )

    # Step 3: Build rank maps (rank 1 = best)
    bm25_ranks: dict[str, int] = {
        doc_id: rank + 1 for rank, (doc_id, _) in enumerate(bm25_results)
    }
    vector_ranks: dict[str, int] = {
        doc["id"]: rank + 1 for rank, doc in enumerate(vector_results)
    }

    # Step 4: All unique doc IDs from either list
    all_ids: set[str] = set(bm25_ranks) | set(vector_ranks)

    # Step 5: RRF scores — penalty rank for docs absent from a list
    penalty = 21
    rrf_scores: dict[str, float] = {}
    for doc_id in all_ids:
        v_rank = vector_ranks.get(doc_id, penalty)
        b_rank = bm25_ranks.get(doc_id, penalty)
        rrf_scores[doc_id] = (
            vector_weight * (1.0 / (_RRF_K + v_rank))
            + bm25_weight * (1.0 / (_RRF_K + b_rank))
        )

    # Step 6: Top k by RRF score
    sorted_ids = sorted(rrf_scores, key=lambda x: rrf_scores[x], reverse=True)[:top_k]

    # Step 7: Resolve full document metadata
    vector_by_id = {d["id"]: d for d in vector_results}
    collection = get_collection(collection_name)

    results: list[dict] = []
    for doc_id in sorted_ids:
        if doc_id in vector_by_id:
            doc = dict(vector_by_id[doc_id])
        else:
            raw = collection.get(ids=[doc_id])
            if not raw["ids"]:
                continue
            doc = {
                "id": doc_id,
                "text": raw["documents"][0] if raw["documents"] else "",
                "metadata": raw["metadatas"][0] if raw["metadatas"] else {},
                "distance": 0.0,
            }
        doc["rrf_score"] = rrf_scores[doc_id]
        results.append(doc)

    # For runbooks: restore procedural order after fusion
    if collection_name == "runbooks":
        results.sort(
            key=lambda d: int(d.get("metadata", {}).get("step_number", 999))
        )

    return results
