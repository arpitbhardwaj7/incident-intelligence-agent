import os
import pickle
import sys
from typing import Optional

from rank_bm25 import BM25Okapi

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from config import settings

_indexes: dict = {}


class BM25Index:
    def __init__(self, collection_name: str):
        self.collection_name = collection_name
        self.pickle_path = os.path.join(
            settings.chroma_persist_dir, f"bm25_{collection_name}.pkl"
        )
        self._bm25: Optional[BM25Okapi] = None
        self._doc_ids: list[str] = []
        self._load_from_pickle()

    def _tokenize(self, text: str) -> list[str]:
        return text.lower().split()

    def _load_from_pickle(self) -> None:
        if os.path.exists(self.pickle_path):
            try:
                with open(self.pickle_path, "rb") as f:
                    data = pickle.load(f)
                self._bm25 = data["bm25"]
                self._doc_ids = data["doc_ids"]
            except Exception:
                self._bm25 = None
                self._doc_ids = []

    def _save(self) -> None:
        os.makedirs(os.path.dirname(self.pickle_path), exist_ok=True)
        with open(self.pickle_path, "wb") as f:
            pickle.dump({"bm25": self._bm25, "doc_ids": self._doc_ids}, f)

    def build(self, documents: list[dict]) -> None:
        """documents: list of {id, text, ...}"""
        if not documents:
            return
        self._doc_ids = [d["id"] for d in documents]
        corpus = [self._tokenize(d["text"]) for d in documents]
        self._bm25 = BM25Okapi(corpus)
        self._save()

    def rebuild_from_chroma(self) -> None:
        from retrieval.chroma_store import get_all_documents
        docs = get_all_documents(self.collection_name)
        if docs:
            self.build(docs)

    def search(self, query: str, top_k: int = 20) -> list[tuple[str, float]]:
        """Returns list of (doc_id, score) sorted descending by score."""
        if self._bm25 is None or not self._doc_ids:
            return []
        tokens = self._tokenize(query)
        scores = self._bm25.get_scores(tokens)
        ranked = sorted(
            zip(self._doc_ids, scores), key=lambda x: x[1], reverse=True
        )
        return ranked[:top_k]

    @property
    def is_built(self) -> bool:
        return self._bm25 is not None and len(self._doc_ids) > 0


def get_bm25_index(collection_name: str) -> BM25Index:
    if collection_name not in _indexes:
        idx = BM25Index(collection_name)
        if not idx.is_built:
            idx.rebuild_from_chroma()
        _indexes[collection_name] = idx
    return _indexes[collection_name]


def invalidate_index(collection_name: str) -> None:
    """Force rebuild on next access (call after upsert)."""
    _indexes.pop(collection_name, None)
    pickle_path = os.path.join(
        settings.chroma_persist_dir, f"bm25_{collection_name}.pkl"
    )
    if os.path.exists(pickle_path):
        os.remove(pickle_path)
