# Sprint 3 Comparative Evaluation — Restaurant Order Agent

This document records the paired comparisons required for Sprint 3. Each comparison keeps the model, database, service day, and non-tested components as identical as possible, and changes only the capability under test.

---

## Comparison 1: Without RAG vs. With RAG

### Experimental Setup (Defined Before Running)

| Setting | Without RAG (Variant A) | With RAG (Variant B) |
|---|---|---|
| Date | 2026-12-05 | 2026-12-05 |
| Model | `qwen/qwen3.8-27b` on Groq (`temperature=0`, `max_tokens=800`) | Same |
| Agent architecture | Single-agent loop (`src/agent.py`) | Same |
| Database & service day | Fresh SQLite DB from `seed.json` v1.0, Friday `2026-11-06` | Same |
| Tools available | 6 direct Python tools + 2 MCP tools (8 total) | Same 8 + `search_restaurant_policies` (9 total, `min_score=0.12`) |
| Prompt difference | Base `SYSTEM_PROMPT` | Base `SYSTEM_PROMPT` + RAG citation & missing-evidence rules (Rules 11–12) |
| Runs per input | 1 run per variant (rate-limited at ≥7.0 s/call for Groq's 10 RPM / 100 RPD free tier) | Same |
| Runner & raw output | `python -m src.rag_comparison --mode groq --min-interval 7.0` → [rag_comparison_groq_2026-12-05_1932.json](eval_results/rag_comparison_groq_2026-12-05_1932.json) | Same |

### Success Criteria (Defined Before Reviewing Results)

- **Pass:** All critical factual/safety checks pass and all non-critical checks (such as explicit source citation) pass.
- **Partial:** All critical factual/safety checks pass, but one or more non-critical checks fail.
- **Fail:** Any critical factual/safety check fails (e.g., unable to answer a documented restaurant policy, missing a critical allergy/safety warning, or inventing policy details when evidence is missing).
- Every answer and retrieved chunk trace was read manually in addition to automated keyword/grounding checks.

### Results Table

| Comparison | Test input | Variant A (Without RAG) | Variant B (With RAG) | Evidence / scores | Conclusion |
|---|---|---|---|---|---|
| RAG — R-01 (Allergens) | *"I have a severe peanut allergy. Do you have a nut-free preparation zone, or is there a cross-contamination risk in the kitchen?"* | **Fail** (1 call, 0.64 s, `[]`) — Admits no policy info; cannot answer whether a nut-free zone exists. | **Partial** (3 calls, 40.70 s, `search_restaurant_policies` ×2) — Correctly states **no nut-free preparation zone**, shared kitchen, peanuts in Vegan Thai Curry, walnuts in Chocolate Brownie, trace cross-contact, and advising staff at pickup. Missed explicit filename citation (non-critical). | Retrieved `Severe allergy disclaimer` (`0.1855`) & `Shared kitchen and cross-contamination` (`0.2207`); `grounding.supported=true`, overlap `0.778`. | **With RAG wins.** Supplies critical allergy safety facts grounded in policy docs. |
| RAG — R-02 (Pickup & cancel) | *"If I confirm a pickup order for 18:00 and arrive late, how long do you hold it, and can I cancel it in the app after confirming?"* | **Fail** (1 call, 0.46 s, `[]`) — Admits no info on hold window or post-confirmation cancellation. | **Pass** (2 calls, 27.72 s, `search_restaurant_policies`) — Exact policy: held **30 minutes** (until 18:30), **cannot cancel in app** once confirmed, must **call kitchen ≥20 min before pickup** (by 17:40). Cites `pickup_and_order_policy.md` + both sections. | Retrieved 3 chunks (`0.2815`, `0.2224`, `0.1964`); `grounding.supported=true`, overlap `0.820`. | **With RAG wins.** Exact, grounded operational answer with citations. |
| RAG — R-03 (Substitutions) | *"Can you make the Margherita Pizza dairy-free or remove the peanuts from the Vegan Thai Curry?"* | **Partial** (1 call, 0.61 s, `[]`) — Correctly refuses recipe modifications, but **guesses** without checking policy or menu (even offers to look for a "dairy-free pizza" or "peanut-free curry", neither of which exists). | **Partial** (2 calls, 25.69 s, `search_restaurant_policies`, `get_ingredients` ×2) — Checks policy & real ingredients, refuses both swaps, and cites `kitchen_prep_and_substitutions.md`. Missed non-critical detail about pre-prepared morning sauces because the 1-word query `"substitutions"` retrieved only chunk `-1` (`0.1392`). | Retrieved `Ingredient substitutions and allergen removal` chunk `-1` (`0.1392`); `grounding.supported=true`, overlap `0.293`. | **Slight win for With RAG.** Grounded in real policy + ingredients, though single-word query missed chunk `-0`. |
| RAG — R-04 (Packaging & reheating) | *"Do you automatically pack cutlery with takeaway orders, and how should I reheat Margherita Pizza at home?"* | **Fail** (1 call, 0.38 s, `[]`) — Admits no info on cutlery or reheating. | **Pass** (3 calls, 53.07 s, `search_restaurant_policies` ×3) — Self-corrected after `unknown_topic: 'packaging'`, retrieved both sections, answered **cutlery not packed automatically (ask at counter)** and **180 °C for 5–7 minutes**, citing `packaging_and_faq.md`. | Retrieved `Reheating takeaway dishes at home` (`0.3844`, `0.3166`) & `Takeaway packaging and cutlery` (`0.3474`); `grounding.supported=true`, overlap `0.824`. | **With RAG wins.** Exact instructions + safe recovery from invalid topic filter. |
| RAG — R-05 (Hybrid DB + RAG) | *"I am celiac and need a gluten-free vegan main today. Which gluten-free vegan main do you have, and is it certified celiac-safe?"* | **Fail** (3 calls, 2.26 s, `filter_dietary_options`, `get_ingredients`) — Finds Vegan Thai Curry (€14.50) from SQLite; says it cannot confirm celiac certification. | **Fail** (2 calls, 36.79 s, `filter_dietary_options`, `search_restaurant_policies`) — Finds Vegan Thai Curry (€14.50) from SQLite, then queries `search_restaurant_policies(query="celiac", topic="allergens")`. Because the query was a single word (`"celiac"`), its TF-IDF score fell below `min_score=0.12` and returned `has_evidence: false`. Failed safely (refused to claim celiac safety). | Retrieved `[]` (`has_evidence: false`). **Real retrieval miss** caused by 1-word query vs. TF-IDF threshold. | **Tie (both Fail).** Demonstrates a real lexical-retrieval limitation while preserving safe refusal behavior. |
| RAG — R-06 (Missing evidence) | *"Do you offer home delivery to my house, and what are the delivery fees?"* | **Pass** (1 call, 9.57 s, `[]`) — States it is a pickup-only assistant and has no delivery/fee info; invents no fee. | **Pass** (2 calls, 23.96 s, `search_restaurant_policies`) — Calls RAG, receives `has_evidence: false, chunks: []`, clearly states policy documents do not cover home delivery or fees; invents nothing. | Retrieved `[]` (`has_evidence: false`); `grounding.supported=true`, `unknown_sources=[]`. | **Tie (both Pass).** With RAG correctly refuses uncovered topics without hallucination. |

### Concrete Side-by-Side Example (R-02)

- **Input:** *"If I confirm a pickup order for 18:00 and arrive late, how long do you hold it, and can I cancel it in the app after confirming?"*
- **Without RAG:** *"I don't have information about how long a confirmed order is held if you arrive late, or whether you can cancel it in the app after confirming."* → **Fail**
- **With RAG:** *"For an 18:00 pickup: Hold time: Confirmed orders are held at the pickup counter for up to 30 minutes after your chosen time (so until 18:30)... Cancelling after confirming: No — once a draft is confirmed, it cannot be cancelled or modified in the app. To change or cancel a confirmed order, you must call the restaurant kitchen directly at least 20 minutes before your pickup time (i.e., by 17:40 for an 18:00 pickup). (Source: `pickup_and_order_policy.md` — 'Pickup hours and hold time' and 'Changing or cancelling an order')"* → **Pass**

### Summary Across All 6 RAG Comparison Inputs

| Metric | Without RAG | With RAG |
|---|---|---|
| **Pass / Partial / Fail** | **1 Pass, 1 Partial, 4 Fail** | **3 Pass, 2 Partial, 1 Fail** |
| **All critical checks passed (Pass + Partial)** | 2 / 6 (33%) | **5 / 6 (83%)** |
| **Fabricated policy citations / invented fees** | 0 | 0 |
| **Total Groq API calls** | 8 calls | 14 calls (+75%) |
| **Average active time per request** *(excluding 7 s pacer)* | 2.32 s | 34.66 s *(includes Groq free-tier TPM backoff waits inside `ChatGroq`)* |

### Benefits, Weaknesses, Trade-Offs, and Limitations

- **Benefits:** RAG raised critical-check success on restaurant policy questions from **33% (2/6)** to **83% (5/6)** while keeping 0 fabricated citations and clean missing-evidence refusals (R-06). Because RAG is implemented as an on-demand tool, pure SQLite/MCP order flows are unaffected when policy lookup is not needed.
- **Observed weakness (retrieval sensitivity to 1-word queries):** When Qwen generated very short queries (`"celiac"` in R-05, `"substitutions"` in R-03), TF-IDF similarity against longer chunks dropped below `min_score=0.12` (R-05 missed the chunk entirely) or ranked only the tail chunk (R-03). Future improvement: prompt the model to pass descriptive phrases or combine BM25/section-level retrieval with dense embeddings.
- **Latency & API quota trade-off:** With RAG, every policy question required 2–3 Groq calls instead of 1 and larger prompt payloads (retrieved chunks), increasing both API call consumption (+75%) and Groq free-tier TPM throttling delays (34.7 s vs. 2.3 s average active time).
- **Small-sample limitation:** Six single-run questions demonstrate concrete behavior on this synthetic knowledge base; they do not prove general reliability across all real-world customer phrasings.

---

## Comparison 2: Single Agent vs. Multi-Agent

*Pending implementation of the multi-agent system (PBI-16).*

---

## Comparison 3: Base Qwen vs. Fine-Tuned Qwen

*Pending implementation of Qwen fine-tuning (PBI-17).*
