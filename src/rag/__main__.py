"""Build or rebuild the restaurant policy RAG index from `data/knowledge/`.

Run from the project root:
    python -m src.rag
"""

from src.rag.pipeline import DEFAULT_INDEX_PATH, DEFAULT_KNOWLEDGE_DIR, build_index


def main():
    index = build_index(DEFAULT_KNOWLEDGE_DIR, DEFAULT_INDEX_PATH)
    sources = sorted({chunk["source"] for chunk in index["chunks"]})
    print(f"Built {DEFAULT_INDEX_PATH} with {index['chunk_count']} chunks from {len(sources)} files:")
    for source in sources:
        count = sum(1 for chunk in index["chunks"] if chunk["source"] == source)
        print(f"  - {source}: {count} chunks")


if __name__ == "__main__":
    main()
