from typing import Optional
import chromadb
from chromadb.utils.embedding_functions import SentenceTransformerEmbeddingFunction
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from config import settings

_client: Optional[chromadb.PersistentClient] = None
_embedding_fn: Optional[SentenceTransformerEmbeddingFunction] = None
_collections: dict = {}

COLLECTION_NAMES = ("postmortems", "runbooks", "alerts")


def _get_client() -> chromadb.PersistentClient:
    global _client
    if _client is None:
        os.makedirs(settings.chroma_persist_dir, exist_ok=True)
        _client = chromadb.PersistentClient(path=settings.chroma_persist_dir)
    return _client


def _get_embedding_fn() -> SentenceTransformerEmbeddingFunction:
    global _embedding_fn
    if _embedding_fn is None:
        _embedding_fn = SentenceTransformerEmbeddingFunction(
            model_name=settings.embedding_model
        )
    return _embedding_fn


def get_collection(name: str) -> chromadb.Collection:
    global _collections
    if name not in _collections:
        _collections[name] = _get_client().get_or_create_collection(
            name=name,
            embedding_function=_get_embedding_fn(),
            metadata={"hnsw:space": "cosine"},
        )
    return _collections[name]


def upsert_documents(collection_name: str, documents: list[dict]) -> None:
    """
    Each document dict must have "id" and "text" keys.
    "text" is the content that gets embedded; all other keys become metadata.
    """
    if not documents:
        return
    collection = get_collection(collection_name)
    ids = [d["id"] for d in documents]
    texts = [d["text"] for d in documents]
    metadatas = [
        {k: (str(v) if not isinstance(v, (str, int, float, bool)) else v)
         for k, v in d.items() if k not in ("id", "text")}
        for d in documents
    ]
    collection.upsert(ids=ids, documents=texts, metadatas=metadatas)


def query_collection(
    collection_name: str,
    query_text: str,
    top_k: int = 20,
    filter_metadata: Optional[dict] = None,
) -> list[dict]:
    """Returns list of {id, text, metadata, distance}, sorted by distance ascending."""
    collection = get_collection(collection_name)
    count = collection.count()
    if count == 0:
        return []
    n = min(top_k, count)
    kwargs: dict = {"query_texts": [query_text], "n_results": n}
    if filter_metadata:
        kwargs["where"] = {k: {"$eq": v} for k, v in filter_metadata.items()}

    results = collection.query(**kwargs)
    docs = []
    if results["ids"] and results["ids"][0]:
        for i, doc_id in enumerate(results["ids"][0]):
            docs.append({
                "id": doc_id,
                "text": results["documents"][0][i] if results["documents"] else "",
                "metadata": results["metadatas"][0][i] if results["metadatas"] else {},
                "distance": results["distances"][0][i] if results["distances"] else 0.0,
            })
    return docs


def get_all_documents(collection_name: str) -> list[dict]:
    """Returns all documents in a collection as {id, text, metadata}."""
    collection = get_collection(collection_name)
    if collection.count() == 0:
        return []
    raw = collection.get()
    docs = []
    for i, doc_id in enumerate(raw["ids"]):
        docs.append({
            "id": doc_id,
            "text": raw["documents"][i] if raw["documents"] else "",
            "metadata": raw["metadatas"][i] if raw["metadatas"] else {},
        })
    return docs


def get_collection_count(collection_name: str) -> int:
    try:
        return get_collection(collection_name).count()
    except Exception:
        return 0


def reset_collection(collection_name: str) -> None:
    client = _get_client()
    try:
        client.delete_collection(collection_name)
    except Exception:
        pass
    _collections.pop(collection_name, None)
    get_collection(collection_name)
