"""Agent tool wrapper for searching restaurant policy documents with RAG.

Follows the same contract as `src/tools.py`: never raises to the caller, validates all inputs,
and fails closed with `rag_unavailable` if the knowledge base or index cannot be read.
"""

import json

from src.rag.pipeline import ensure_index, retrieve

TOPICS = ("allergens", "pickup", "kitchen", "faq")
MAX_TOP_K = 5


class _PolicyError(Exception):
    def __init__(self, code, message, **extra):
        super().__init__(message)
        self.code = code
        self.message = message
        self.extra = extra


def _validate_query(query):
    if not isinstance(query, str) or not query.strip():
        raise _PolicyError("invalid_argument", "query must be a non-empty text string.")
    return query.strip()


def _validate_top_k(top_k):
    if isinstance(top_k, bool) or not isinstance(top_k, int) or not (1 <= top_k <= MAX_TOP_K):
        raise _PolicyError(
            "invalid_argument", f"top_k must be a whole number between 1 and {MAX_TOP_K}."
        )
    return top_k


def _validate_topic(topic):
    if topic is None:
        return None
    if not isinstance(topic, str) or not topic.strip():
        raise _PolicyError("invalid_argument", "topic must be a text string.")
    cleaned = topic.strip().lower()
    if cleaned not in TOPICS:
        raise _PolicyError(
            "unknown_topic",
            f"Unknown policy topic: {topic!r}. Allowed: {', '.join(TOPICS)}.",
            allowed=list(TOPICS),
        )
    return cleaned


def search_restaurant_policies(ctx, query, top_k=3, topic=None):
    """Search the restaurant's written policy documents and FAQs."""
    try:
        query = _validate_query(query)
        top_k = _validate_top_k(top_k)
        topic = _validate_topic(topic)

        try:
            index = ensure_index(ctx.knowledge_dir, ctx.rag_index_path)
        except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
            raise _PolicyError(
                "rag_unavailable",
                f"The restaurant policy knowledge base is not available right now: {exc}",
            ) from exc

        chunks = retrieve(index, query, top_k=top_k, topic=topic, min_score=ctx.rag_min_score)
        if not chunks:
            return {
                "ok": True,
                "has_evidence": False,
                "chunks": [],
                "message": "No relevant restaurant policy was found for this question.",
            }
        return {
            "ok": True,
            "has_evidence": True,
            "chunks": chunks,
        }
    except _PolicyError as exc:
        return {"ok": False, "error": {"code": exc.code, "message": exc.message}, **exc.extra}
