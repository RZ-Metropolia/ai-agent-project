"""Simple TF-IDF RAG pipeline for restaurant policy documents.

Pipeline steps:
    1. Load Markdown files from `data/knowledge/` (`load_documents`).
    2. Split by `##` section headings with overlap for long sections (`chunk_document`).
    3. Tokenize and build L2-normalized TF-IDF vectors saved as JSON (`build_index`).
    4. Retrieve top-k chunks by cosine similarity with a minimum score cutoff (`retrieve`).
    5. Check whether an answer matches its retrieved sources (`check_grounding`).

Uses only the Python standard library so it runs anywhere with zero extra downloads.
"""

from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import re

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_KNOWLEDGE_DIR = PROJECT_ROOT / "data" / "knowledge"
DEFAULT_INDEX_PATH = PROJECT_ROOT / "data" / "rag_index.json"

INDEX_VERSION = 1
DEFAULT_MAX_CHARS = 500
DEFAULT_OVERLAP = 80
DEFAULT_MIN_SCORE = 0.12

WORD_RE = re.compile(r"[a-z0-9]+")
SOURCE_REF_RE = re.compile(r"\b([a-z0-9_]+\.md)\b", re.I)

STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "been", "being", "but", "by", "can", "could",
    "do", "does", "for", "from", "had", "has", "have", "how", "i", "if", "in", "into", "is",
    "it", "its", "may", "me", "my", "no", "not", "of", "on", "or", "our", "out", "please",
    "so", "some", "that", "the", "their", "them", "there", "these", "they", "this", "to",
    "up", "us", "was", "we", "were", "what", "when", "where", "which", "who", "will", "with",
    "would", "you", "your",
})

NO_EVIDENCE_PHRASES = (
    "do not have", "don't have", "does not cover", "doesn't cover", "not covered",
    "not mentioned", "no information", "no policy", "cannot confirm", "can't confirm",
    "not in our", "not in the", "not specified", "unavailable", "don't know", "do not know",
)


def _slug(text):
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug or "section"


def _stem(word):
    """Lightweight suffix stripping so singular/plural and common verb forms match."""
    if len(word) <= 3:
        return word
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            # Avoid turning words like 'cross' or 'glass' into 'cros' / 'glas'.
            if suffix == "s" and word.endswith("ss"):
                return word
            return word[: -len(suffix)]
    return word


def tokenize(text):
    """Turn text into normalized unigram and bigram terms for TF-IDF."""
    words = [_stem(w) for w in WORD_RE.findall((text or "").lower()) if w not in STOPWORDS]
    bigrams = [f"{words[i]} {words[i + 1]}" for i in range(len(words) - 1)]
    return words + bigrams


def load_documents(knowledge_dir=DEFAULT_KNOWLEDGE_DIR):
    """Load all Markdown policy files from `knowledge_dir`, sorted by filename."""
    directory = Path(knowledge_dir)
    if not directory.is_dir():
        raise FileNotFoundError(f"Knowledge directory not found: {directory}")

    documents = []
    for path in sorted(directory.glob("*.md")):
        raw = path.read_text(encoding="utf-8")
        title = path.stem.replace("_", " ").title()
        metadata = {}
        body_lines = []
        in_header = True

        for line in raw.splitlines():
            stripped = line.strip()
            if in_header and stripped.startswith("# "):
                title = stripped[2:].strip()
                continue
            if in_header and re.fullmatch(r"[a-z_]+:\s*.+", stripped):
                key, value = stripped.split(":", 1)
                metadata[key.strip()] = value.strip()
                continue
            if in_header and not stripped:
                continue
            in_header = False
            body_lines.append(line)

        documents.append(
            {
                "source": path.name,
                "title": title,
                "topic": metadata.get("topic", "general").lower(),
                "last_updated": metadata.get("last_updated", ""),
                "body": "\n".join(body_lines).strip(),
            }
        )
    return documents


def _split_long_text(text, max_chars, overlap):
    """Split text longer than `max_chars` into overlapping windows on word boundaries."""
    cleaned = re.sub(r"\n{3,}", "\n\n", text.strip())
    if len(cleaned) <= max_chars:
        return [cleaned] if cleaned else []

    pieces = []
    start = 0
    step_back = max(0, min(overlap, max_chars // 2))
    while start < len(cleaned):
        end = min(len(cleaned), start + max_chars)
        if end < len(cleaned):
            # Prefer breaking on a paragraph or sentence/space boundary.
            cut = cleaned.rfind("\n\n", start + max_chars // 2, end)
            if cut == -1:
                cut = cleaned.rfind(" ", start + max_chars // 2, end)
            if cut > start:
                end = cut
        piece = cleaned[start:end].strip()
        if piece:
            pieces.append(piece)
        if end >= len(cleaned):
            break
        start = max(start + 1, end - step_back)
    return pieces


def chunk_document(doc, max_chars=DEFAULT_MAX_CHARS, overlap=DEFAULT_OVERLAP):
    """Split one Markdown document by `##` sections and sub-split long sections."""
    sections = []
    current_heading = doc["title"]
    current_lines = []

    for line in doc["body"].splitlines():
        if line.startswith("## "):
            if current_lines:
                sections.append((current_heading, "\n".join(current_lines).strip()))
            current_heading = line[3:].strip()
            current_lines = []
        else:
            current_lines.append(line)
    if current_lines:
        sections.append((current_heading, "\n".join(current_lines).strip()))

    stem = Path(doc["source"]).stem
    chunks = []
    for heading, section_text in sections:
        for part_index, piece in enumerate(_split_long_text(section_text, max_chars, overlap)):
            chunks.append(
                {
                    "chunk_id": f"{stem}#{_slug(heading)}-{part_index}",
                    "source": doc["source"],
                    "title": doc["title"],
                    "section": heading,
                    "topic": doc["topic"],
                    "text": piece,
                }
            )
    return chunks


def _fingerprint(knowledge_dir):
    """SHA-256 fingerprint of all Markdown files in `knowledge_dir`."""
    digest = hashlib.sha256()
    for path in sorted(Path(knowledge_dir).glob("*.md")):
        digest.update(path.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def _tfidf_vector(terms, idf, default_idf=None):
    """Build an L2-normalized sparse TF-IDF vector {term: weight}.

    When `default_idf` is set (used for queries), out-of-vocabulary query terms still contribute
    to the L2 norm so a single accidental word match cannot inflate an unrelated query's score.
    """
    if not terms:
        return {}
    counts = Counter(terms)
    total = len(terms)
    in_vocab = {
        term: (count / total) * idf[term]
        for term, count in counts.items()
        if term in idf
    }
    oov_sq = 0.0
    if default_idf is not None:
        # Only penalize unseen unigrams; different word orders naturally produce unseen bigrams.
        oov_sq = sum(
            ((count / total) * default_idf) ** 2
            for term, count in counts.items()
            if term not in idf and " " not in term
        )
    norm = math.sqrt(sum(w * w for w in in_vocab.values()) + oov_sq)
    if norm == 0.0:
        return {}
    return {term: round(weight / norm, 6) for term, weight in in_vocab.items()}


def build_index(
    knowledge_dir=DEFAULT_KNOWLEDGE_DIR,
    index_path=DEFAULT_INDEX_PATH,
    max_chars=DEFAULT_MAX_CHARS,
    overlap=DEFAULT_OVERLAP,
):
    """Chunk all documents, compute TF-IDF vectors, and optionally save the JSON index."""
    documents = load_documents(knowledge_dir)
    if not documents:
        raise ValueError(f"No Markdown policy documents found in {knowledge_dir}")

    chunks = []
    for doc in documents:
        chunks.extend(chunk_document(doc, max_chars=max_chars, overlap=overlap))

    # Index heading + text together so section titles strengthen retrieval.
    chunk_terms = [tokenize(f"{chunk['section']} {chunk['text']}") for chunk in chunks]
    doc_freq = Counter()
    for terms in chunk_terms:
        doc_freq.update(set(terms))

    n_chunks = len(chunks)
    idf = {
        term: round(math.log((n_chunks + 1) / (df + 1)) + 1.0, 6)
        for term, df in sorted(doc_freq.items())
    }

    indexed_chunks = [
        {**chunk, "vector": _tfidf_vector(terms, idf)}
        for chunk, terms in zip(chunks, chunk_terms)
    ]
    index = {
        "version": INDEX_VERSION,
        "fingerprint": _fingerprint(knowledge_dir),
        "chunk_count": len(indexed_chunks),
        "idf": idf,
        "chunks": indexed_chunks,
    }
    if index_path is not None:
        path = Path(index_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(index, indent=2, ensure_ascii=False), encoding="utf-8")
    return index


def load_index(index_path=DEFAULT_INDEX_PATH):
    """Load and validate a saved JSON index."""
    data = json.loads(Path(index_path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("version") != INDEX_VERSION:
        raise ValueError("Invalid or incompatible RAG index format.")
    if not isinstance(data.get("idf"), dict) or not isinstance(data.get("chunks"), list):
        raise ValueError("RAG index is missing required fields.")
    return data


def ensure_index(knowledge_dir=DEFAULT_KNOWLEDGE_DIR, index_path=DEFAULT_INDEX_PATH):
    """Load the index if it matches the current knowledge files; otherwise rebuild it."""
    current_fp = _fingerprint(knowledge_dir)
    path = Path(index_path)
    if path.exists():
        try:
            index = load_index(path)
            if index.get("fingerprint") == current_fp:
                return index
        except (OSError, ValueError, json.JSONDecodeError):
            pass
    return build_index(knowledge_dir, index_path=path)


def _cosine_similarity(vec_a, vec_b):
    if not vec_a or not vec_b:
        return 0.0
    if len(vec_a) > len(vec_b):
        vec_a, vec_b = vec_b, vec_a
    return sum(weight * vec_b.get(term, 0.0) for term, weight in vec_a.items())


def retrieve(index, query, top_k=3, topic=None, min_score=DEFAULT_MIN_SCORE):
    """Return the top-k chunks whose cosine similarity with `query` is at least `min_score`."""
    default_idf = math.log(len(index["chunks"]) + 1) + 1.0
    query_vec = _tfidf_vector(tokenize(query), index["idf"], default_idf=default_idf)
    if not query_vec:
        return []

    scored = []
    for chunk in index["chunks"]:
        if topic and chunk.get("topic") != topic:
            continue
        score = _cosine_similarity(query_vec, chunk["vector"])
        if score >= min_score:
            scored.append((score, chunk))

    scored.sort(key=lambda pair: (-pair[0], pair[1]["chunk_id"]))
    return [
        {
            "chunk_id": chunk["chunk_id"],
            "source": chunk["source"],
            "section": chunk["section"],
            "topic": chunk["topic"],
            "score": round(score, 4),
            "text": chunk["text"],
        }
        for score, chunk in scored[:top_k]
    ]


def check_grounding(answer, retrieved_chunks):
    """Simple grounding check comparing an answer against its retrieved chunks.

    - Checks whether cited `.md` filenames actually appear in `retrieved_chunks`.
    - When chunks were retrieved, checks source/section reference and term overlap.
    - When no chunks were retrieved, checks that the answer declines without citing fake sources.
    """
    text = answer or ""
    lower = text.lower()
    available_sources = {chunk["source"] for chunk in retrieved_chunks}
    cited_files = sorted({match.lower() for match in SOURCE_REF_RE.findall(text)})
    unknown_sources = [name for name in cited_files if name not in available_sources]

    if not retrieved_chunks:
        declines = any(phrase in lower for phrase in NO_EVIDENCE_PHRASES)
        return {
            "supported": declines and not unknown_sources,
            "has_evidence": False,
            "matched_sources": [],
            "unknown_sources": unknown_sources,
            "overlap_ratio": 0.0,
        }

    matched_sources = sorted({
        chunk["source"]
        for chunk in retrieved_chunks
        if chunk["source"].lower() in lower or chunk["section"].lower() in lower
    })
    answer_terms = {t for t in tokenize(text) if " " not in t}
    chunk_terms = {
        t
        for chunk in retrieved_chunks
        for t in tokenize(f"{chunk['section']} {chunk['text']}")
        if " " not in t
    }
    overlap = len(answer_terms & chunk_terms) / len(answer_terms) if answer_terms else 0.0
    supported = not unknown_sources and (bool(matched_sources) or overlap >= 0.25)
    return {
        "supported": supported,
        "has_evidence": True,
        "matched_sources": matched_sources,
        "unknown_sources": unknown_sources,
        "overlap_ratio": round(overlap, 3),
    }
