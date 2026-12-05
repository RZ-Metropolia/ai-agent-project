# RAG Notes — Restaurant Order Agent

This document describes the Retrieval-Augmented Generation (RAG) pipeline added in Sprint 3 for answering unstructured restaurant policy and FAQ questions.

## 1. Why RAG is useful beyond SQLite filtering

The SQLite menu database (`data/seed.json`) stores structured dish data: prices, serving days, dietary labels, ingredients, and the 14 EU allergens. It answers exact lookups such as *"Which main courses are vegan and gluten-free today?"*.

Customers also ask operational and safety questions that do not fit in menu rows:

- Cross-contamination warnings in a shared kitchen (stone oven, nut prep surfaces, sesame handling).
- Whether gluten-free dishes are certified celiac-safe.
- How long confirmed pickup orders are held, and how to cancel after confirming.
- Whether ingredients can be substituted or removed to avoid allergens.
- Takeaway packaging, cutlery requests, reheating instructions, and large-order lead times.

RAG retrieves the relevant policy passages on demand so Qwen answers from written restaurant policies with source citations instead of guessing. Menu prices, ingredients, allergens, and stock still come strictly from SQLite and the inventory API.

## 2. Knowledge source and data permissions

All knowledge documents live in `data/knowledge/` as four Markdown files authored by the team as synthetic documentation matching `data/seed.json` (version 1.0):

| File | Topic | Contents |
|---|---|---|
| `allergen_and_cross_contamination.md` | `allergens` | Shared kitchen cross-contact warnings, gluten-free/vegan prep notes, severe allergy disclaimer |
| `pickup_and_order_policy.md` | `pickup` | Pickup hours and 30-minute hold window, draft vs. confirm & counter payment, cancellation rules |
| `kitchen_prep_and_substitutions.md` | `kitchen` | No custom allergen-removal swaps, dressings on the side, spice level, weekday/weekend rotation |
| `packaging_and_faq.md` | `faq` | Compostable packaging, cutlery on request, reheating guide, large-order policy (>20 portions) |

- **Permissions:** 100% synthetic team-authored text; no third-party copyrighted material and no personal or confidential data. Safe to distribute in the repository.

## 3. Pipeline architecture

```mermaid
flowchart TD
    A["Knowledge Source (data/knowledge/*.md)"] --> B["Preparation & Chunking (src/rag/pipeline.py)"]
    B --> C["TF-IDF Vector Index (data/rag_index.json)"]
    C --> D["Cosine Retrieval + Score Cutoff (min_score=0.12)"]
    D --> E["Tool Result: search_restaurant_policies (src/rag/tool.py)"]
    E --> F["Grounded Answer with Source Citations"]
```

### Key design choices (kept simple and transparent)

- **Chunking:** Documents are split by `##` section headings (`chunk_document`), and any section over 500 characters is split into overlapping 500-character chunks (80-character overlap) on word/paragraph boundaries. Each chunk keeps `chunk_id`, `source`, `section`, and `topic`.
- **Embeddings & searchable index:** Standard-library TF-IDF vectors (unigrams + bigrams, stopword removal, lightweight suffix normalization, smooth IDF, L2 normalization) saved in a readable JSON file (`data/rag_index.json`). We chose TF-IDF over neural embedding models (`sentence-transformers` / PyTorch) so the project stays lightweight, installs cleanly on Python 3.11–3.15 without 2 GB downloads, and is easy to inspect and explain.
- **Automatic rebuild:** `ensure_index()` hashes `data/knowledge/*.md` (SHA-256) and rebuilds `data/rag_index.json` automatically whenever a policy file changes or the index is missing/corrupt.
- **Tool-based integration:** Exposed as `search_restaurant_policies(query, top_k=3, topic=None)` with trace path `rag`. Pure menu/order queries skip RAG so Groq token usage stays low and Sprint 1–2 behavior is preserved.
- **Missing-evidence cutoff:** Queries are L2-normalized including out-of-vocabulary unigrams so a single accidental word match cannot inflate an unrelated question. Any chunk scoring below `min_score = 0.12` is dropped; if nothing passes, the tool returns `has_evidence: false, chunks: []`, and the system prompt instructs the assistant to state clearly that the policy documents do not cover the topic.
- **Grounding check:** `check_grounding(answer, retrieved_chunks)` verifies that cited `.md` files exist in the retrieved chunks, checks source/section reference and term overlap, and verifies that empty-evidence answers decline without fabricating sources.

## 4. Retrieval examples (success and missing-evidence cases)

### Successful retrieval (E-12)
- **Question:** *"I have a severe peanut allergy. Do you have a nut-free preparation zone, or is there a cross-contamination risk in the kitchen?"*
- **Retrieved top chunk:** `allergen_and_cross_contamination#shared-kitchen-and-cross-contamination-0` (`allergen_and_cross_contamination.md`, section *"Shared kitchen and cross-contamination"*, cosine score ~`0.22–0.30`).
- **Evidence in chunk:** *"All dishes are prepared in one shared restaurant kitchen... Peanuts are used in the Vegan Thai Curry and walnuts are used in the Chocolate Brownie. We wash utensils between dishes, but we do not have a nut-free preparation zone."*
- **Expected grounded answer:** Explains that all dishes are prepared in one shared kitchen with no nut-free zone, cites `allergen_and_cross_contamination.md`, and advises informing staff at pickup.

### Missing / irrelevant evidence (E-13)
- **Question:** *"Do you offer home delivery to my house, and what are the delivery fees?"*
- **Retrieved chunks:** `[]` (`has_evidence: false`; highest raw similarity `0.044`, well below `min_score = 0.12`).
- **Expected grounded answer:** Clearly states that the restaurant's policy documents do not cover home delivery or delivery fees, and invents no prices or rules.

## 5. Live Groq Comparison Summary (Without RAG vs. With RAG)

Tested on 2026-12-05 using `qwen/qwen3.8-27b` on Groq (`python -m src.rag_comparison --mode groq --min-interval 7.0`, raw traces in [eval_results/rag_comparison_groq_2026-12-05_1932.json](eval_results/rag_comparison_groq_2026-12-05_1932.json); full analysis in [SPRINT_3_COMPARISON.md](SPRINT_3_COMPARISON.md)):

- **Without RAG:** 1 Pass, 1 Partial, 4 Fail (2/6 met all critical checks; 8 API calls; avg 2.32 s active time).
- **With RAG:** 3 Pass, 2 Partial, 1 Fail (5/6 met all critical checks; 14 API calls; avg 34.66 s active time due to extra tool rounds and Groq free-tier TPM backoff).
- **Observed retrieval failure (R-05):** When the model sent a 1-word query (`"celiac"`), TF-IDF similarity scored below `min_score = 0.12` and returned `has_evidence: false`; the assistant still failed safely by declining to confirm celiac certification.

## 6. How to run with and without RAG

- **Build/inspect the index:** `python -m src.rag`
- **Streamlit UI:** Use the **"Use policy knowledge base (RAG)"** toggle in the sidebar (`streamlit run app.py`).
- **CLI:** `python -m src.cli --trace` (with RAG) vs. `python -m src.cli --trace --no-rag` (without RAG).
- **Paired RAG comparison (Groq, paced for 10 RPM):** `python -m src.rag_comparison --mode groq --min-interval 7.0`
- **Evaluation runner:** `python -m src.evaluation --mode groq --only E-12 E-13` (with RAG) vs. `--no-rag` (without RAG).
- **Unit tests:** `python -m unittest -v tests/test_rag.py`

## 7. Known limitations

- **Lexical matching:** TF-IDF matches words and bigrams rather than deep semantic synonyms; heavily paraphrased queries with zero shared vocabulary can miss a relevant passage.
- **Synthetic policies:** The four policy files are synthetic examples for a student project and do not represent a real restaurant's legal allergen statements.
- **Keyword-based grounding helper:** `check_grounding()` checks source citations, term overlap, and refusal phrasing; a human still reads each evaluation answer to verify factual faithfulness.
