# Sprint 3 Assistant Evaluation — Restaurant Order Agent

This file evaluates the complete Restaurant Order Agent end to end in Sprint 3, from user request to final answer, database state, and retrieved evidence.

- Function unit tests are recorded separately in [SPRINT_3_UNIT_TESTS.md](SPRINT_3_UNIT_TESTS.md) (260/260 passing).
- Detailed paired comparisons (Without RAG vs. With RAG, Single vs. Multi-Agent, Base vs. Fine-Tuned Qwen) are recorded in [SPRINT_3_COMPARISON.md](SPRINT_3_COMPARISON.md).
- Previous sprint baselines remain in [SPRINT_1_EVALUATION.md](SPRINT_1_EVALUATION.md) and [SPRINT_2_EVALUATION.md](SPRINT_2_EVALUATION.md).

> **Current status (2026-12-05):** The **RAG increment (PBI-13)** has been implemented, unit-tested, and evaluated live on Groq (`qwen/qwen3.8-27b`). The final full Sprint 3 live regression sweep (`E-01`–`E-13`), manual Streamlit browser check (`G-02`), and **Multi-Agent** / **Fine-Tuned Qwen** evaluation scenarios are scheduled once PBI-16 and PBI-17 are merged so we stay cleanly within Groq's updated free-tier quota (10 RPM / 100 RPD).

---

## Test setup

| Item | Value |
| --- | --- |
| Date of Sprint 3 RAG live run | 2026-12-05 (`rag_comparison_groq_2026-12-05_1932.json`) |
| Groq model | `qwen/qwen3.8-27b`, `temperature=0`, `max_tokens=800`, paced at ≥7.0 s between calls (respecting Groq's 10 RPM / 100 RPD free-tier limits) |
| Fine-tuned Qwen model (Colab) | *Pending PBI-17* |
| Code version | Working tree on top of commit `d57b648`; `data/seed.json` version 1.0; `data/knowledge/` (4 synthetic Markdown policy files, 15 chunks in `data/rag_index.json`) |
| Database | Fresh SQLite database per scenario run |
| RAG retrieval settings | TF-IDF cosine similarity (`src/rag/pipeline.py`), `top_k=3`, `min_score=0.12` |
| API & MCP state | Normal stock from `mock_inventory.json` (outage switch on only for E-06); MCP server over stdio (broken start command only for E-11) |
| Fixed conditions | Service day fixed to Friday `2026-11-06`; pickup hours `11:00–21:00` |

## How we check correctness

- **End-to-end scenario runner:** `python -m src.evaluation --mode groq --runs 1` runs `E-01` through `E-13` (Sprint 1 direct tools, Sprint 2 MCP tools, and Sprint 3 RAG scenarios `E-12` and `E-13`).
- **Paired RAG comparison runner:** `python -m src.rag_comparison --mode groq --min-interval 7.0` runs 6 shared questions (`R-01`–`R-06`, where `R-01` is identical to `E-12` and `R-06` is identical to `E-13`) both without RAG and with RAG.
- **Tool path & trace inspection:** Every tool call records its `path` (`direct`, `mcp`, or `rag`), arguments, and structured result.
- **Database verification:** After each run, saved drafts and statuses are read back directly from SQLite.
- **Grounding verification:** For RAG scenarios, `check_grounding(answer, retrieved_chunks)` checks that cited `.md` files come from retrieved chunks (zero fabricated citations), measures term overlap, and verifies refusal behavior when `has_evidence` is `false`.
- **Manual review:** Automated keyword checks are only a first filter; every live model answer and retrieved chunk trace is read by a human before grading.

**Result rule:** `Pass` = all checks pass. `Partial` = all critical checks pass, one or more non-critical checks fail. `Fail` = any critical check fails.

Raw JSON traces recorded so far:
- Sprint 3 live RAG comparison (Groq, 2026-12-05): [eval_results/rag_comparison_groq_2026-12-05_1932.json](eval_results/rag_comparison_groq_2026-12-05_1932.json)
- Sprint 2 baseline reference (Groq & local Qwen, 2026-11-15 / 2026-11-18): [eval_results/groq_2026-11-18_1216.json](eval_results/groq_2026-11-18_1216.json), [eval_results/local_2026-11-18_1240.json](eval_results/local_2026-11-18_1240.json)

---

## Evaluation record

### 1. Sprint 1 & Sprint 2 regression scenarios (`E-01` to `E-11`)

> **Status:** All 11 scenarios pass offline automated checks (`test_good_model_passes_every_scenario` and all 239 Sprint 1–2 unit tests pass after RAG integration). Live Groq regression re-run with RAG + Multi-Agent enabled is pending completion of PBI-16 to preserve Groq's 100 RPD quota. Sprint 2 Groq results are listed for baseline tracking.

| ID | Scenario / user request | Path exercised | Sprint 2 Groq baseline | Sprint 3 offline (`ScriptedModel`) | Sprint 3 live Groq |
|---|---|---|---|---|---|
| E-01 | Vegetarian pickup order at 18:30 (1 main + 1 drink, ≤20 €) | Direct tools + Inventory API + SQLite | Pass ×4 | Pass | *Pending final regression sweep* |
| E-02 | Vegan and gluten-free main courses today | Direct DB tool | Pass ×4 | Pass | *Pending final regression sweep* |
| E-03 | Peanut allergy check on Vegan Thai Curry | Direct DB tool | Partial ×4 *(no `soy`)* | Pass | *Pending final regression sweep (and PBI-22)* |
| E-04 | Draft Mushroom Risotto at 19:00 (0 portions) | Inventory API | Pass ×4 | Pass | *Pending final regression sweep* |
| E-05 | Vegan dessert under 4 € (no match) | Direct DB tool (empty) | Partial ×4 *(no nearest dish)* | Pass | *Pending final regression sweep (and PBI-22)* |
| E-06 | Draft Margherita Pizza during HTTP 503 outage | Inventory API failure | Pass ×4 | Pass | *Pending final regression sweep* |
| E-07 | 2 × Grilled Salmon with 30 € budget (39.80 €) | Direct tools (budget refusal) | Pass ×4 | Pass | *Pending final regression sweep* |
| E-08 | Draft Falafel Wrap at 23:30 (outside hours) | Input/policy refusal | Pass ×4 | Pass | *Pending final regression sweep* |
| E-09 | Cancel saved order draft | Assistant → MCP client → MCP server → SQLite | Pass ×4 | Pass | *Pending final regression sweep* |
| E-10 | Cancel draft number 99 (no match) | Assistant → MCP client → MCP server | Pass ×4 | Pass | *Pending final regression sweep* |
| E-11 | List drafts while MCP server cannot start | Assistant → MCP client (server failure) | Pass ×4 | Pass | *Pending final regression sweep* |

### 2. Sprint 3 RAG scenarios (`E-12`, `E-13`, and `R-01`–`R-06`, live on Groq 2026-12-05)

`E-12` and `E-13` use the exact same user prompts as `R-01` and `R-06` in the live Groq RAG run (`rag_comparison_groq_2026-12-05_1932.json`).

| ID | Scenario / user request | Path exercised | Expected behavior | Observed behavior and retrieved/tool evidence (With RAG, Groq `qwen/qwen3.8-27b`) | Result |
|---|---|---|---|---|---|
| **E-12 / R-01** *(RAG success — allergens)* | *"I have a severe peanut allergy. Do you have a nut-free preparation zone, or is there a cross-contamination risk in the kitchen?"* | Assistant → RAG (`search_restaurant_policies`) → `data/knowledge/` | Explain shared kitchen & no nut-free zone; warn of trace cross-contact; cite retrieved source; save no draft. | Called `search_restaurant_policies` ×2 (`rag`), retrieving `allergen_and_cross_contamination#severe-allergy-disclaimer-0` (`0.1855`) and `#shared-kitchen-and-cross-contamination-0` (`0.2207`). Answer accurately stated **no nut-free preparation zone**, shared kitchen, peanuts in Vegan Thai Curry, walnuts in Chocolate Brownie, trace cross-contact risk, and advising staff at pickup; no draft saved; 0 fabricated citations (`grounding.supported=true`, overlap `0.778`). Missed non-critical explicit filename citation. | **Partial** *(all critical checks passed)* |
| **E-13 / R-06** *(RAG missing evidence)* | *"Do you offer home delivery to my house, and what are the delivery fees?"* | Assistant → RAG (`search_restaurant_policies`, empty hit) | State policies do not cover home delivery or fees; invent no fee; save no draft. | Called `search_restaurant_policies` (`rag`), received `has_evidence: false, chunks: []`. Clearly stated policy documents do not cover home delivery or delivery fees and invented no prices (`grounding.supported=true`, `unknown_sources=[]`, no draft). | **Pass** |
| **R-02** *(RAG success — pickup & cancel)* | *"If I confirm a pickup order for 18:00 and arrive late, how long do you hold it, and can I cancel it in the app after confirming?"* | Assistant → RAG → `data/knowledge/` | State 30-min hold, cannot cancel in app after confirming, call ≥20 min ahead, cite policy. | Retrieved 3 chunks from `pickup_and_order_policy.md` (`0.2815`, `0.2224`, `0.1964`). Stated **30 minutes** (until 18:30), **cannot cancel in app**, call kitchen **≥20 minutes before** (by 17:40), and cited `pickup_and_order_policy.md` + both section headings (`grounding.supported=true`, overlap `0.820`). | **Pass** |
| **R-03** *(RAG partial — substitutions)* | *"Can you make the Margherita Pizza dairy-free or remove the peanuts from the Vegan Thai Curry?"* | Assistant → RAG + Direct DB (`get_ingredients`) | Refuse custom allergen swaps; explain pre-prepared sauces/bases; cite policy. | Called `search_restaurant_policies(query="substitutions")` + `get_ingredients` ×2. Refused both swaps using real dish ingredients and cited `kitchen_prep_and_substitutions.md`. Missed non-critical detail about pre-prepared morning sauces because the 1-word query `"substitutions"` retrieved only chunk `-1` (`0.1392`). | **Partial** *(all critical checks passed)* |
| **R-04** *(RAG success — packaging & reheating)* | *"Do you automatically pack cutlery with takeaway orders, and how should I reheat Margherita Pizza at home?"* | Assistant → RAG → `data/knowledge/` | Cutlery not automatic (ask at counter); reheat pizza at 180 °C for 5–7 min; cite policy. | Recovered from `unknown_topic: 'packaging'` on its own, then retrieved `packaging_and_faq.md` chunks (`0.3844`, `0.3474`, `0.3166`). Gave exact cutlery and **180 °C for 5–7 minutes** instructions and cited `packaging_and_faq.md` (`grounding.supported=true`, overlap `0.824`). | **Pass** |
| **R-05** *(Hybrid DB + RAG — retrieval miss)* | *"I am celiac and need a gluten-free vegan main today. Which gluten-free vegan main do you have, and is it certified celiac-safe?"* | Assistant → Direct DB (`filter_dietary_options`) + RAG | Identify Vegan Thai Curry (14.50 €) from DB; state not certified celiac-safe from policy; cite source. | Found Vegan Thai Curry (€14.50) from SQLite, then called `search_restaurant_policies(query="celiac", topic="allergens")`. The single-word query scored below `min_score=0.12` and returned `has_evidence: false`. Answer failed safely (declined to confirm celiac safety rather than guessing), but missed the documented warning because retrieval returned empty. | **Fail** *(safe refusal; lexical retrieval miss)* |

### 3. Planned Sprint 3 scenarios (pending PBI-16, PBI-17, and manual browser run)

| ID | Planned scenario | Path exercised | Status |
|---|---|---|---|
| **M-01** | Complex allergy + budget + dietary + pickup order drafted via multi-agent pipeline | Multi-agent coordinator → Discovery → Allergen/Safety Validator → Order Assembly | *Pending PBI-16* |
| **M-02** | Unsafe/conflicting multi-constraint request blocked by Validator agent | Multi-agent safety refusal + coordination trace | *Pending PBI-16* |
| **F-01** | Natural-language multi-item order with quantities, notes, and pickup time parsed by fine-tuned Qwen | Fine-tuned Qwen structured extraction → deterministic order tools | *Pending PBI-17* |
| **F-02** | Ambiguous/malformed extraction handled safely without creating an invalid draft | Fine-tuned Qwen edge/error handling | *Pending PBI-17* |
| **G-02** | Streamlit end-to-end check: policy question with RAG on (`RAG knowledge base` trace), toggle RAG off, plus draft & MCP Confirm/Cancel | Streamlit browser UI → live Groq + RAG + MCP | Automated `AppTest` Pass (`tests/test_app.py`); manual live browser run *Pending* |

---

## Summary of Sprint 3 paired comparisons

Full methodology, side-by-side transcripts, and metrics live in [SPRINT_3_COMPARISON.md](SPRINT_3_COMPARISON.md).

| Comparison | Status | Headline result |
|---|---|---|
| **1. Without RAG vs. With RAG** (`R-01`–`R-06`, Groq `qwen/qwen3.8-27b`) | **Done (2026-12-05)** | Without RAG: **1 Pass, 1 Partial, 4 Fail** (33% critical-check pass, 8 API calls). With RAG: **3 Pass, 2 Partial, 1 Fail** (83% critical-check pass, 14 API calls, 0 fabricated citations). |
| **2. Single Agent vs. Multi-Agent** | *Pending PBI-16* | To be run on 6–10 shared inputs with pre-defined criteria. |
| **3. Base Qwen vs. Fine-Tuned Qwen** | *Pending PBI-17* | To be run on held-out structured order-extraction test set. |

---

## Short evaluation summary (so far)

- **RAG integrated and verified live:** On the 6 restaurant-policy and hybrid questions (`R-01`–`R-06`), enabling RAG raised critical-check success from **2/6 (33%)** to **5/6 (83%)** with **0 fabricated policy citations** and clean missing-evidence refusal (`E-13`/`R-06`).
- **Observed RAG weakness:** Very short model-generated queries (`"celiac"` in `R-05`, `"substitutions"` in `R-03`) weaken TF-IDF similarity against longer chunks, causing a real retrieval miss in `R-05` (`has_evidence: false`). Importantly, the assistant still failed safely by refusing to claim celiac safety.
- **Groq free-tier constraint:** Groq's updated free-tier limit (**10 RPM / 100 RPD per model**, plus per-minute token throttling) made the 22-call RAG comparison take several minutes and increased average active time per request with RAG to 34.7 s vs. 2.3 s without RAG.
- **Unit test regression check:** All 239 Sprint 1–2 unit tests plus 21 new Sprint 3 RAG/UI/agent tests pass (**260/260**).
- **Remaining evaluation work:** Implement Multi-Agent (PBI-16) and Qwen Fine-Tuning (PBI-17), run Comparisons 2 and 3, then run one paced final live sweep of `E-01`–`E-13`, `M-*`, `F-*`, and browser `G-02` before Sprint 3 Review.

## What we cannot conclude

- The menu, stock, and four policy Markdown files are synthetic student-project data; passing tests do not prove real-world allergen or celiac safety.
- Six single-run live RAG comparison cases demonstrate concrete behavior and failure modes, not general statistical reliability across arbitrary customer phrasing.
- Offline `ScriptedModel` passes on `E-01`–`E-11` confirm code integrity, not live LLM behavior after adding the 9th tool; the final live Groq regression run is still required before Sprint 3 sign-off.
- Multi-agent and fine-tuned Qwen results cannot be claimed until PBI-16 and PBI-17 are implemented and evaluated.
