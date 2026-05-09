"""
Master ingestion script. Run once from repo root:
    python ingestion/ingest_all.py

Runs all data generation scripts, then indexes everything into ChromaDB + BM25.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))

from config import settings
from retrieval.chroma_store import upsert_documents, reset_collection, get_collection_count, COLLECTION_NAMES
from retrieval.bm25_index import invalidate_index, get_bm25_index


async def main():
    print("=" * 60)
    print("Incident Intelligence Agent — Full Ingestion Pipeline")
    print("=" * 60)

    # ── Step 1: Scrape / generate post-mortems ──────────────────
    print("\n[1/4] Post-mortems")
    from ingestion.scrape_postmortems import scrape
    postmortem_docs = await scrape()

    # ── Step 2: Generate runbooks ───────────────────────────────
    print("\n[2/4] Runbooks")
    from ingestion.generate_runbooks import generate_all
    runbook_docs = await generate_all()

    # ── Step 3: Generate alert definitions ─────────────────────
    print("\n[3/4] Alert definitions")
    from ingestion.generate_alerts import generate
    alert_docs = await generate()

    # ── Step 4: Index into ChromaDB + BM25 ─────────────────────
    print("\n[4/4] Indexing into ChromaDB + BM25")

    collections_data = {
        "postmortems": postmortem_docs,
        "runbooks": runbook_docs,
        "alerts": alert_docs,
    }

    for collection_name, docs in collections_data.items():
        if not docs:
            print(f"  ⚠ No documents for {collection_name}, skipping")
            continue

        print(f"  Resetting {collection_name} collection…")
        reset_collection(collection_name)

        print(f"  Upserting {len(docs)} documents into ChromaDB:{collection_name}…")
        # Batch upsert to avoid memory spikes with large embedding batches
        batch_size = 50
        for i in range(0, len(docs), batch_size):
            batch = docs[i : i + batch_size]
            upsert_documents(collection_name, batch)
            print(f"    … {min(i + batch_size, len(docs))}/{len(docs)}")

        print(f"  Rebuilding BM25 index for {collection_name}…")
        invalidate_index(collection_name)
        idx = get_bm25_index(collection_name)
        print(f"  ✓ {collection_name}: {get_collection_count(collection_name)} docs in ChromaDB, {len(idx._doc_ids)} in BM25")

    print("\n" + "=" * 60)
    print("Ingestion complete. Document counts:")
    for name in COLLECTION_NAMES:
        count = get_collection_count(name)
        print(f"  {name}: {count}")
    print("=" * 60)


if __name__ == "__main__":
    # Allow importing as package when run from repo root
    repo_root = os.path.dirname(os.path.abspath(__file__))
    parent = os.path.dirname(repo_root)
    if parent not in sys.path:
        sys.path.insert(0, parent)

    asyncio.run(main())
