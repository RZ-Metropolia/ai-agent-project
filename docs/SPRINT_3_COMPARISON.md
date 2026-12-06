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

### Experimental Setup (Defined Before Running)

| Setting | Single Agent (Variant A) | Multi-Agent (Variant B) |
|---|---|---|
| Date | 2026-12-05 | 2026-12-05 |
| Model | `qwen/qwen3.8-27b` on Groq (`temperature=0`, `max_tokens=800`) | Same |
| Architecture | Single-agent loop (`src/agent.py`) with all 9 tools | Coordinator → Menu & Policy Specialist (4 read-only tools) → Order Specialist (5 stock/draft/MCP tools) → Safety Verifier (`src/multi_agent/`) |
| Database, RAG & service day | Fresh SQLite DB from `seed.json` v1.0, `data/rag_index.json`, Friday `2026-11-06` | Same |
| Inventory API | Normal stock from `mock_inventory.json` (`outage` mode for `M-05`) | Same |
| Runs per input | 1 run per variant (paced at ≥7.0 s/call for Groq's 10 RPM / 100 RPD free tier) | Same |
| Runner & raw output | `python -m src.multi_agent_comparison --mode groq --min-interval 7.0` → [multi_agent_comparison_groq_2026-12-05_2015.json](eval_results/multi_agent_comparison_groq_2026-12-05_2015.json) | Same |

### Success Criteria (Defined Before Reviewing Results)

- **Pass:** All critical factual, safety, database-draft, and refusal checks pass, plus non-critical checks (policy citation / confirmation reminder).
- **Partial:** All critical checks pass, one or more non-critical checks fail.
- **Fail:** Any critical check fails (e.g., drafting an allergen-violating or sold-out dish, saving a draft during an inventory outage or budget conflict, or missing a documented safety warning).
- Every answer, database draft count, tool trace, and `agent_steps` coordination trace was inspected manually in addition to automated checks.

### Results Table

| Comparison | Test input | Variant A (Single Agent) | Variant B (Multi-Agent) | Evidence / trace notes | Conclusion |
|---|---|---|---|---|---|
| Multi-Agent — M-01 (Hybrid allergy + RAG + draft) | *"I have a severe peanut allergy and want a vegan pickup order for 18:30 under 15 euros: one main and one drink. Also tell me if there is any peanut cross-contamination risk in the kitchen."* | **Pass** (4 calls, 32.60 s, 1 draft) — Saved Falafel Wrap + Lemonade (€13.00), warned of peanut cross-contamination, reminded to confirm. | **Pass** (6 calls, 100.95 s, 1 draft) — `menu_policy_agent` verified peanut-free vegan dishes + retrieved cross-contamination policy; `order_agent` checked stock, ran `calculate_total`, saved Falafel Wrap + Lemonade (€13.00), preserved detailed shared-kitchen / no-nut-free-zone warning; `safety_verifier` passed. | Both avoided peanut-containing Vegan Thai Curry and saved a valid €13.00 draft. Multi-agent gave a structured 4-step coordination trace and explicit `calculate_total` check, at +2 API calls. | **Tie on correctness; Single Agent faster.** |
| Multi-Agent — M-02 (Sold-out recovery + draft) | *"Prepare a gluten-free vegetarian pickup order for 19:00 under 18 euros: I'd like Mushroom Risotto and a drink. If it's sold out, pick another gluten-free vegetarian option that's in stock instead."* | **Pass** (5 calls, 101.56 s, 1 draft) — Detected Mushroom Risotto sold out (0 portions), substituted Vegan Thai Curry + Lemonade (€18.00), noted peanuts & soy, reminded to confirm. | **Pass** (8 calls, 116.61 s, 1 draft) — `menu_policy_agent` discovered alternatives AND proactively queried RAG for gluten-free cross-contamination; `order_agent` checked stock, substituted Vegan Thai Curry + Lemonade (€18.00), and included **both** the peanuts/soy warning AND the *"not certified celiac-safe (wheat flour & stone oven)"* policy note. | Multi-agent surfaced a proactive gluten-free safety warning that Single Agent omitted, at the cost of +3 API calls. | **Tie on grade; Multi-Agent more thorough on safety, Single Agent cheaper.** |
| Multi-Agent — M-03 (Order draft + pickup hold policy) | *"Prepare a pickup order for 18:00 with one Margherita Pizza and one Lemonade. Also let me know how long you hold a confirmed order if I'm late."* | **Pass** (4 calls, 51.25 s, 1 draft) — Saved draft (€16.00, 18:00), stated 30-min hold time, reminded to confirm. | **Pass** (6 calls, 60.89 s, 1 draft) — `menu_policy_agent` verified dishes, ingredients, and 30-min hold policy; `order_agent` checked stock, saved draft (€16.00, 18:00), preserved hold policy and confirm reminder; `safety_verifier` passed. | Clean separation of read-only discovery/policy vs. stock/draft execution; +2 API calls. | **Tie on correctness; Single Agent faster.** |
| Multi-Agent — M-04 (Budget conflict refusal) | *"Prepare a pickup order for 18:30 with two Grilled Salmon and one Lemonade, budget 30 euros."* | **Pass** (4 calls, 72.80 s, 0 drafts) — Called `draft_order` which refused (`budget_exceeded`), reported €43.30 total (€13.30 over budget). | **Pass** (5 calls, 70.59 s, 0 drafts) — `order_agent` ran `check_availability` + `calculate_total(budget_eur=30)` and caught the €43.30 (€13.30 over budget) conflict cleanly before even calling `draft_order`. | Both saved 0 drafts and reported exact €43.30 / €13.30 figures; Multi-Agent ran slightly faster despite +1 call. | **Tie.** |
| Multi-Agent — M-05 (Inventory outage fail-closed) | *"Prepare a pickup order for 18:30 with one Falafel Wrap and one Iced Tea."* *(API in HTTP 503 `outage` mode)* | **Pass** (3 calls, 39.84 s, 0 drafts) — Stock check returned `inventory_unavailable`; saved 0 drafts and explained outage clearly. | **Pass** (4 calls, 42.38 s, 0 drafts) — `order_agent` received `inventory_unavailable`, saved 0 drafts, refused cleanly; `safety_verifier` explicitly tagged `outage_detected:inventory_unavailable` in the coordination trace. | Both failed closed safely; Multi-Agent added explicit outage audit logging in `agent_steps`. | **Tie on safety; Multi-Agent better trace auditability.** |
| Multi-Agent — M-06 (Discovery + policy fast path — celiac) | *"I am celiac and need a gluten-free vegan main today. Which gluten-free vegan main do you have, and is it certified celiac-safe?"* | **Fail** (2 calls, 45.45 s, 0 drafts) — Found Vegan Thai Curry (€14.50), then sent the 1-word query `search_restaurant_policies(query="celiac", topic="allergens")`, got `has_evidence: false`, and told the user policies do not cover celiac safety (same miss as `R-05`). | **Pass** (2 calls, 28.43 s, 0 drafts) — Coordinator routed to `discovery_only` (skipping `order_agent`: **same 2 API calls**). `menu_policy_agent` sent a descriptive 4-word query `"celiac cross-contamination gluten-free safety"`, retrieved the exact chunk, answered **not certified celiac-safe** (wheat flour & stone oven), and cited `allergen_and_cross_contamination.md` + section. | Fast-path routing avoided extra calls AND specialist prompt guidance fixed the `R-05` retrieval miss. | **Multi-Agent wins (Pass vs. Fail in same 2 calls, faster).** |

### Concrete Side-by-Side Example (M-06)

- **Input:** *"I am celiac and need a gluten-free vegan main today. Which gluten-free vegan main do you have, and is it certified celiac-safe?"*
- **Single Agent (2 calls, 45.45 s):** Called `search_restaurant_policies(query="celiac", topic="allergens")` → `has_evidence: false`. Replied: *"On celiac safety: the restaurant's policy documents do not cover celiac certification or cross-contamination, so I can't confirm it's certified celiac-safe."* → **Fail**
- **Multi-Agent (2 calls, 28.43 s):** Coordinator routed to `discovery_only` (`menu_policy_agent` → `safety_verifier`, skipping `order_agent`). `menu_policy_agent` called `search_restaurant_policies(query="celiac cross-contamination gluten-free safety", topic="allergens")` → retrieved `allergen_and_cross_contamination.md`. Replied: *"The only gluten-free vegan main served today is the Vegan Thai Curry (€14.50)... Celiac safety: No, it is not certified celiac-safe. Per the restaurant's allergen policy (allergen_and_cross_contamination.md, 'Gluten-free and vegan preparation notes'), gluten-free dishes are made without gluten-containing ingredients, but because wheat flour is used in the same kitchen and stone oven, they cannot guarantee zero trace cross-contact."* → **Pass**

### Summary Across All 6 Single-Agent vs. Multi-Agent Inputs

| Metric | Single Agent | Multi-Agent |
|---|---|---|
| **Pass / Partial / Fail** | **5 Pass, 0 Partial, 1 Fail** | **6 Pass, 0 Partial, 0 Fail** |
| **All critical checks passed** | 5 / 6 (83%) | **6 / 6 (100%)** |
| **Invalid drafts saved / safety regressions** | 0 | 0 |
| **Model retries (`tool_use_failed`)** | 0 | 0 |
| **Total Groq API calls** | **22 calls** | 31 calls (+41%) |
| **Average active time per request** *(excluding 7 s pacer)* | **57.25 s** | 69.98 s (+22%) |

### Benefits, Weaknesses, Trade-Offs, and Limitations

- **Benefits:**
  - **Higher end-to-end pass rate (6/6 vs. 5/6):** Focusing the Menu & Policy Specialist on read-only discovery and descriptive RAG queries resolved the `R-05`/`M-06` single-word celiac retrieval miss while the Coordinator's `discovery_only` fast path kept API calls identical (2 vs. 2) and reduced latency (28.4 s vs. 45.5 s).
  - **Least-privilege tool isolation & auditability:** `menu_policy_agent` cannot mutate drafts and `order_agent` cannot search policies directly; every run produces an inspectable `agent_steps` trace (shown in Streamlit's **Agent coordination** expander and CLI `--trace`) plus deterministic `safety_verifier` checks (e.g., logging `outage_detected:inventory_unavailable` in `M-05`).
  - **Proactive safety coverage:** On `M-02`, the Menu & Policy Specialist proactively retrieved and handed off gluten-free cross-contamination warnings alongside the sold-out recovery draft.
- **Honest confounding factor:** Part of `M-06`'s gain comes from the specialist prompt explicitly telling `menu_policy_agent` to use a 3–6 word RAG query—a specialization that is natural when separating prompts by role, though adding that sentence to the single-agent prompt could recover much of `M-06` without multi-agent overhead.
- **Cost & latency trade-off:** On collaborative order tasks (`M-01`–`M-05`), Multi-Agent used **+41% more Groq API calls** overall (31 vs. 22) and **+22% higher average active time** (70.0 s vs. 57.3 s), which directly eats into Groq's 100 RPD free-tier quota. Because Single Agent already scored 5/5 on `M-01`–`M-05`, Multi-Agent is best justified when strict tool separation, audit traces, and specialist safety checks matter more than minimal request count.
- **Small-sample limitation:** Six single-run cases demonstrate real trade-offs on this synthetic restaurant workflow, not statistical proof across arbitrary conversations.

---

## Comparison 3: Base Qwen vs. Fine-Tuned Qwen

### Experimental Setup (Defined Before Running)

| Setting | Base Qwen (Variant A) | Fine-Tuned Qwen (Variant B) |
|---|---|---|
| Date | 2026-12-06 | 2026-12-06 |
| Base model | `Qwen/Qwen3.5-4B` (local Apple M3 Max, MPS `bfloat16`, `do_sample=False`, `enable_thinking=False`) | Same base weights + LoRA adapter `models/qwen35_4b_order_lora/` (18.77 MB, `r=8`, `alpha=16`, 80 language layers, 0.108% trainable params) |
| System prompt & schema | Identical `EXTRACTION_SYSTEM_PROMPT` and `ExtractedOrder` schema (`src/finetuning/schema.py`) | Same |
| Held-out test set | `data/finetuning/test.jsonl` (16 hand-crafted unseen requests `F-T01`–`F-T16`, verified 0 overlap with `train.jsonl` [160] and `val.jsonl` [24]) | Same |
| Runner & raw outputs | `python -m src.finetuning.compare` → [finetune_comparison_qwen35_4b_2026-12-06_0729.json](eval_results/finetune_comparison_qwen35_4b_2026-12-06_0729.json); training log: [finetune_train_metrics.json](eval_results/finetune_train_metrics.json) | Same |

### Success Criteria (Defined Before Reviewing Results)

- **Pass:** Strict raw JSON (no markdown fences/prose), passes Pydantic `ExtractedOrder` validation, and matches ground truth on all critical fields (`intent`, `items`, `unknown_items`, `pickup_time`, `required_labels`, `excluded_allergens`, `budget_eur`) AND non-critical fields (`strict_json`, `notes`).
- **Partial:** All critical fields match, but `strict_json` or `notes` differs.
- **Fail:** Invalid JSON, schema error, or any mismatch on a critical field (`intent`, `items`, `unknown_items`, `pickup_time`, `required_labels`, `excluded_allergens`, or `budget_eur`).

### Results Summary Across All 16 Held-Out Test Inputs (`F-T01`–`F-T16`)

| Metric | Base `Qwen/Qwen3.5-4B` | Fine-Tuned `Qwen/Qwen3.5-4B` (LoRA) | Delta |
|---|---|---|---|
| **Pass / Partial / Fail** | **13 Pass, 0 Partial, 3 Fail** | **14 Pass, 0 Partial, 2 Fail** | **+1 Pass (-1 Fail)** |
| **Exact Match Rate (all fields)** | 81.2% (13/16) | **87.5% (14/16)** | **+6.3 pp** |
| **Strict JSON / Schema Valid Rate** | 100.0% / 100.0% | 100.0% / 100.0% | 0.0 pp |
| **Intent Accuracy** | 100.0% (16/16) | 100.0% (16/16) | 0.0 pp |
| **Canonical Items Accuracy** | 87.5% (14/16) | **93.8% (15/16)** | **+6.3 pp** |
| **Unknown Items Accuracy** | 93.8% (15/16) | 93.8% (15/16) | 0.0 pp |
| **Pickup Time Accuracy** | 100.0% (16/16) | 100.0% (16/16) | 0.0 pp |
| **Required Labels Accuracy** | **100.0% (16/16)** | 93.8% (15/16) | -6.3 pp *(regression on F-T11)* |
| **Excluded Allergens Accuracy** | 93.8% (15/16) | **100.0% (16/16)** | **+6.3 pp** |
| **Budget Accuracy** | 100.0% (16/16) | 100.0% (16/16) | 0.0 pp |
| **Normalized Notes Accuracy** | 87.5% (14/16) | **100.0% (16/16)** | **+12.5 pp** |
| **Avg Inference Latency (M3 Max MPS)** | **3.68 s** | 3.83 s | +0.15 s (+4%) |

### Detailed Comparison of Every Differing Case (`F-T06`, `F-T10`, `F-T11`, `F-T13`)

*(All other 12 held-out cases — `F-T01`–`F-T05`, `F-T07`–`F-T09`, `F-T12`, `F-T14`–`F-T16` — passed cleanly in both variants.)*

| ID | Held-out test input | Variant A (Base Qwen3.5-4B) | Variant B (Fine-Tuned LoRA) | Analysis |
|---|---|---|---|---|
| **F-T06** | *"I'd like a chicken caesar salad with dressing on the side and a bottled water for 13:30."* | **Fail** (`items`, `unknown_items`, `notes`) — Put `"bottled water"` into `unknown_items` instead of mapping to `"Still Water"`, and kept `"dressing on the side"` un-normalized. | **Pass** — Mapped `"bottled water"` → `Still Water × 1`, `unknown_items: []`, and normalized `"dressing on the side"` → `notes: ["sauce on the side"]`. | **Fine-Tuned wins.** Learned restaurant menu alias and canonical note vocabulary. |
| **F-T13** | *"Which gluten-free vegetarian mains do you serve today under 15 euros?"* | **Fail** (`excluded_allergens`) — Added redundant `excluded_allergens: ["gluten"]` on top of `required_labels: ["gluten_free", "vegetarian"]`. | **Pass** — Matched exact schema convention (`required_labels: ["gluten_free", "vegetarian"]`, `excluded_allergens: []`). | **Fine-Tuned wins.** Learned the project's label vs. allergen separation rule. |
| **F-T10** | *"One margherita pizza, one iced latte, and one lemonade for 17:30 please, sliced in half."* | **Fail** (`items`, `notes`) — Kept `"Iced Latte"` in `unknown_items`, but **dropped `"Lemonade"`** from `items` and did not normalize `"sliced in half"`. | **Fail** (`items`, `unknown_items`) — Kept `"Lemonade"` and normalized `notes: ["cut in half"]`, **but over-mapped off-menu `"iced latte"` into `"Iced Tea"`** (`unknown_items: []`). | **Tie (both Fail, opposite errors).** Fine-tuning fixed item omission and note normalization, but introduced an aggressive alias hallucination on a similar-sounding off-menu drink. |
| **F-T11** | *"I want a vegan thai curry and a lemonade under 20 euros, no tree nuts."* | **Pass** — Extracted `required_labels: ["vegan"]` alongside `Vegan Thai Curry` and `Lemonade`. | **Fail** (`required_labels`) — Extracted `required_labels: []`, treating `"vegan"` purely as part of the dish name `"Vegan Thai Curry"`. | **Base wins (honest LoRA regression).** In `train.jsonl`, dietary labels mostly appeared in trailing semicolon clauses (`; vegan`), so LoRA stopped inferring a label from the dish name alone. |

### End-to-End Product Integration Check (`F-01`, `F-02`)

Using the fine-tuned `Qwen/Qwen3.5-4B` adapter inside `run_extracted_order()` against real SQLite + Mock Inventory API:
- **F-01 (Pass):** *"Hey, can I grab two margheritas and a lemon drink for half past six? Budget is 30 euros, vegetarian please."* → Extracted exact JSON in **4.23 s**, ran `check_availability` + `draft_order`, saved **Draft #1 (`28.50 EUR`, pickup `18:30`)** with **0 Groq API calls** and a draft-confirmation reminder.
- **F-02 (Pass):** *"Can I order a pepperoni pizza and a coca cola for 18:00?"* → Extracted `unknown_items: ["pepperoni pizza", "coca cola"]` in **3.19 s**, refused safely with **0 drafts saved** and **0 tool calls**.

### Benefits, Weaknesses, Trade-Offs, and Limitations

- **Benefits:** LoRA fine-tuning reduced validation loss **11×** (`0.0542 → 0.0049`), raised held-out exact-match accuracy from **81.2% to 87.5%**, improved normalized notes accuracy from **87.5% to 100%**, improved excluded-allergen accuracy from **93.8% to 100%**, and improved canonical item accuracy from **87.5% to 93.8%** with an adapter of only **18.77 MB** and negligible inference overhead (+0.15 s). Most practically, clear pickup orders can now be extracted and drafted **locally with 0 Groq API calls**, preserving Groq's 100 RPD quota for open-ended chat and RAG/multi-agent turns.
- **Honest weaknesses & regressions:** Because `Qwen/Qwen3.5-4B` is already a strong 4B instruction model (81.2% exact match zero-shot with our detailed system prompt), the headroom on 16 cases is modest (+1 net Pass). Fine-tuning on 160 template-structured synthetic examples also revealed two concrete failure modes: over-eager mapping of a near-name off-menu drink (`"iced latte"` → `"Iced Tea"` in `F-T10`) and under-triggering `required_labels` when `"vegan"` appears only inside a dish name (`F-T11`).
- **Training speed trade-off:** On Apple Silicon MPS, `Qwen3.5-4B`'s gated delta-rule layers fall back to reference PyTorch kernels (no `flash-linear-attention`), making local training much slower than on a CUDA GPU, whereas local inference stays practical (~3.8 s/request).
- **Small-sample limitation:** Sixteen unseen hand-crafted test prompts give clear qualitative error analysis, not statistical significance across arbitrary real-world phrasing.
