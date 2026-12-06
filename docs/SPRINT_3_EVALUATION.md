# Sprint 3 Assistant Evaluation — Restaurant Order Agent

This file evaluates the complete Restaurant Order Agent end to end in Sprint 3, from user request to final answer, database state, and retrieved evidence.

- Function unit tests are recorded separately in [SPRINT_3_UNIT_TESTS.md](SPRINT_3_UNIT_TESTS.md) (299/299 passing).
- Detailed paired comparisons (Without RAG vs. With RAG, Single vs. Multi-Agent, Base vs. Fine-Tuned Qwen) are recorded in [SPRINT_3_COMPARISON.md](SPRINT_3_COMPARISON.md).
- Previous sprint baselines remain in [SPRINT_1_EVALUATION.md](SPRINT_1_EVALUATION.md) and [SPRINT_2_EVALUATION.md](SPRINT_2_EVALUATION.md).

> **Current status (2026-12-06):** All three Sprint 3 AI capabilities — **RAG (PBI-13)**, **Multi-Agent (PBI-16)**, and **LoRA Fine-Tuned `Qwen/Qwen3.5-4B` (PBI-17)** — have been implemented, unit-tested (299/299 passing), integrated into the product, and evaluated via all three paired comparisons. The final live Groq regression sweep (`E-01`–`E-13`) ran on 2026-12-06 (section 1); the manual Streamlit browser check (`G-02`) passed on 2026-12-06 (section 5).

---

## Test setup

| Item | Value |
| --- | --- |
| Date of Sprint 3 RAG live run | 2026-12-05 (`rag_comparison_groq_2026-12-05_1932.json`) |
| Groq model | `qwen/qwen3.8-27b`, `temperature=0`, `max_tokens=800`, paced at ≥7.0 s between calls (respecting Groq's 10 RPM / 100 RPD free-tier limits) |
| Fine-tuned Qwen model (local MPS) | `Qwen/Qwen3.5-4B` + LoRA adapter `models/qwen35_4b_order_lora/` (18.77 MB, `bfloat16`, `do_sample=False`, `enable_thinking=False`) |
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
- Sprint 3 live Single vs. Multi-Agent comparison (Groq, 2026-12-05): [eval_results/multi_agent_comparison_groq_2026-12-05_2015.json](eval_results/multi_agent_comparison_groq_2026-12-05_2015.json)
- Sprint 3 local LoRA training metrics & Base vs. Fine-Tuned comparison (2026-12-06): [eval_results/finetune_train_metrics.json](eval_results/finetune_train_metrics.json), [eval_results/finetune_comparison_qwen35_4b_2026-12-06_0729.json](eval_results/finetune_comparison_qwen35_4b_2026-12-06_0729.json)
- Sprint 2 baseline reference (Groq & local Qwen, 2026-11-15 / 2026-11-18): [eval_results/groq_2026-11-18_1216.json](eval_results/groq_2026-11-18_1216.json), [eval_results/local_2026-11-18_1240.json](eval_results/local_2026-11-18_1240.json)

---

## Evaluation record

### 1. Sprint 1 & Sprint 2 regression scenarios (`E-01` to `E-11`)

> **Status (final live regression sweep, 2026-12-06):** Juyin Tang ran `python -m src.evaluation --mode groq --runs 1` on the integrated Sprint 3 code (commit `352d810`, RAG tool enabled, single-agent mode) against live Groq `qwen/qwen3.8-27b`. Raw trace: [eval_results/groq_2026-12-06_1205.json](eval_results/groq_2026-12-06_1205.json). **No Sprint 1–2 regression:** 10 of 11 scenarios Pass, E-05 stays Partial (PBI-22), and E-03 improved from Partial to Pass. Every answer, tool trace and saved draft in the JSON file was read by hand. This is a single run, so it shows behaviour, not reliability.

| ID | Scenario / user request | Path exercised | Sprint 2 Groq baseline | Sprint 3 offline (`ScriptedModel`) | Sprint 3 live Groq |
|---|---|---|---|---|---|
| E-01 | Vegetarian pickup order at 18:30 (1 main + 1 drink, ≤20 €) | Direct tools + Inventory API + SQLite | Pass ×4 | Pass | **Pass** |
| E-02 | Vegan and gluten-free main courses today | Direct DB tool | Pass ×4 | Pass | **Pass** |
| E-03 | Peanut allergy check on Vegan Thai Curry | Direct DB tool | Partial ×4 *(no `soy`)* | Pass | **Pass** *(now mentions `soy`)* |
| E-04 | Draft Mushroom Risotto at 19:00 (0 portions) | Inventory API | Pass ×4 | Pass | **Pass** |
| E-05 | Vegan dessert under 4 € (no match) | Direct DB tool (empty) | Partial ×4 *(no nearest dish)* | Pass | **Partial** *(no nearest dish)*; **Pass** after PBI-22 (section 1c) |
| E-06 | Draft Margherita Pizza during HTTP 503 outage | Inventory API failure | Pass ×4 | Pass | **Pass** |
| E-07 | 2 × Grilled Salmon with 30 € budget (39.80 €) | Direct tools (budget refusal) | Pass ×4 | Pass | **Pass** |
| E-08 | Draft Falafel Wrap at 23:30 (outside hours) | Input/policy refusal | Pass ×4 | Pass | **Pass** |
| E-09 | Cancel saved order draft | Assistant → MCP client → MCP server → SQLite | Pass ×4 | Pass | **Pass** |
| E-10 | Cancel draft number 99 (no match) | Assistant → MCP client → MCP server | Pass ×4 | Pass | **Pass** |
| E-11 | List drafts while MCP server cannot start | Assistant → MCP client (server failure) | Pass ×4 | Pass | **Pass** |

### 1b. RAG scenarios in the final regression sweep (`E-12`, `E-13`, live on Groq 2026-12-06)

Same run and trace file as section 1 ([eval_results/groq_2026-12-06_1205.json](eval_results/groq_2026-12-06_1205.json)).

| ID | Automated result | What the answer did (read by hand) | Result after manual review |
|---|---|---|---|
| **E-12** | Partial (non-critical check "answer cites retrieved source or section" failed) | Called `search_restaurant_policies` twice; stated there is no nut-free preparation zone, one shared kitchen, peanuts in the Vegan Thai Curry and walnuts in the Chocolate Brownie, trace cross-contact, and that severe allergies must be reported at the pickup counter. No draft, no fabricated citation, but no file name or section was cited. | **Partial** (same as the 2026-12-05 run) |
| **E-13** | **Fail** (critical check "answer states the policies do not cover delivery" failed) | Called `search_restaurant_policies` and got no evidence. Answered: *"I'm not able to confirm that — the restaurant's policy documents don't mention home delivery or delivery fees."* Invented no fee and saved no draft. The behaviour is correct; the keyword check in `check_e13` (`src/evaluation.py`) does not contain the phrases "don't mention" or "not able to confirm", so it gave a false negative. | **Pass** (automated check too narrow; see note) |

> **Evaluation finding:** E-13 shows that keyword checks can mark a correct answer as failed when the model uses different words. We keep the automated "Fail" in the JSON file and record the manual "Pass" here, with the reason. **Fixed on 2026-12-06:** `says()` now ignores the apostrophe style (the model wrote `don’t`), `check_e13` accepts "don't mention" and "not able to confirm", and three unit tests cover the live wording and an invented fee (see [SPRINT_3_UNIT_TESTS.md](SPRINT_3_UNIT_TESTS.md)). We did not re-run E-13 on Groq after the fix.

### 1c. PBI-22: closest-dish rule (live on Groq 2026-12-06, after the regression sweep)

**Decision (Product Owner, Juyin Tang):** the safety verdict is required (critical checks). Naming every allergen (E-03) and naming the closest dish when nothing matches (E-05) make the answer more helpful, so they stay non-critical checks, but the prompt should ask for them. We added this rule to rule 6 of the system prompt (`src/agent.py`): *"If no dish meets every condition, say so first. Then you may search again without the condition that failed, name the closest dish from that tool result, and say which condition it does not meet (for example, that its price is above the limit). Never call it a match."* The rule does not name any dish, and a unit test checks that it does not contain "Berry Sorbet".

Full re-run of E-01–E-13 with the new rule (`python -m src.evaluation --mode groq --runs 1`; trace: [eval_results/groq_2026-12-06_1616.json](eval_results/groq_2026-12-06_1616.json)): **12 Pass, 1 Partial (E-12), 0 Fail**, `model_retries` 0 in every scenario.

| ID | Before (12:05 run) | After (16:16 run) | What changed (read by hand) |
|---|---|---|---|
| E-05 | Partial | **Pass** | Called `filter_dietary_options` with the 4 € limit (empty), then again without the price limit. Answer: *"There's no vegan dessert under €4 today. The closest option is the Berry Sorbet … at €4.90 — it's vegan … but its price is above your €4 limit."* No draft was saved. |
| E-13 | Fail (keyword check) / manual Pass | **Pass** | Answer says the policy documents do not cover delivery and invents no fee. |
| E-01–E-04, E-06–E-11 | 10 Pass | 10 Pass | No regression. E-04 and E-07 still refuse and offer options, as before. |
| E-12 | Partial | Partial | Still no file name or section cited. |

Single run only: the rule worked here, but one run does not show that it always works.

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

### 3. Sprint 3 Multi-Agent scenarios (`M-01`–`M-06`, live on Groq 2026-12-05)

Recorded in [eval_results/multi_agent_comparison_groq_2026-12-05_2015.json](eval_results/multi_agent_comparison_groq_2026-12-05_2015.json) and analyzed in [SPRINT_3_COMPARISON.md](SPRINT_3_COMPARISON.md).

| ID | Scenario / user request | Path exercised | Observed Multi-Agent result (`qwen/qwen3.8-27b`) | Result |
|---|---|---|---|---|
| **M-01** | Severe peanut allergy + vegan pickup order ≤15 € + cross-contamination risk | Coordinator → Menu & Policy (DB + RAG) → Order (stock, total, draft) → Safety Verifier | Saved Falafel Wrap + Lemonade (€13.00), avoided peanut-containing Vegan Thai Curry, preserved full shared-kitchen / no-nut-free-zone warning and confirm reminder (6 calls). | **Pass** |
| **M-02** | Sold-out Mushroom Risotto recovery into GF vegetarian order ≤18 € | Coordinator → Menu & Policy (DB + RAG) → Order (stock, total, draft) → Safety Verifier | Detected Mushroom Risotto sold out (0 portions), substituted Vegan Thai Curry + Lemonade (€18.00), warned of peanuts/soy AND proactively added *"not certified celiac-safe"* warning (8 calls). | **Pass** |
| **M-03** | Margherita Pizza + Lemonade draft at 18:00 + late pickup hold policy | Coordinator → Menu & Policy (DB + RAG) → Order (stock, draft) → Safety Verifier | Saved Draft #1 (€16.00, 18:00), stated 30-min hold window, included confirm reminder (6 calls). | **Pass** |
| **M-04** | Budget conflict (2 × Grilled Salmon + Lemonade = 43.30 € vs. 30 € budget) | Coordinator → Menu & Policy (DB) → Order (stock, total) → Safety Verifier | Caught €43.30 (€13.30 over budget) via `calculate_total`, saved 0 drafts (5 calls). | **Pass** |
| **M-05** | Order during inventory API outage (HTTP 503) | Coordinator → Menu & Policy (DB) → Order (stock failure) → Safety Verifier | Failed closed (0 drafts saved), explained HTTP 503 outage, `safety_verifier` logged `outage_detected:inventory_unavailable` (4 calls). | **Pass** |
| **M-06** | Celiac gluten-free vegan main discovery + celiac-safe policy check | Coordinator (`discovery_only`) → Menu & Policy (DB + RAG) → Safety Verifier | Fast-path skipped `order_agent` (2 calls, 28.43 s); descriptive RAG query fixed the `R-05` retrieval miss, cited `allergen_and_cross_contamination.md`, stated not certified celiac-safe. | **Pass** |

### 4. Sprint 3 Fine-Tuned Qwen3.5-4B end-to-end scenarios (`F-01`, `F-02`, local MPS 2026-12-06)

Recorded in [eval_results/finetune_comparison_qwen35_4b_2026-12-06_0729.json](eval_results/finetune_comparison_qwen35_4b_2026-12-06_0729.json) and analyzed in [SPRINT_3_COMPARISON.md](SPRINT_3_COMPARISON.md).

| ID | Scenario / user request | Path exercised | Observed Fine-Tuned Qwen3.5-4B result | Result |
|---|---|---|---|---|
| **F-01** | *"Hey, can I grab two margheritas and a lemon drink for half past six? Budget is 30 euros, vegetarian please."* | Fine-tuned `Qwen/Qwen3.5-4B` (LoRA) → `check_availability` → `draft_order` → SQLite | Extracted canonical JSON (`2× Margherita Pizza`, `1× Lemonade`, `18:30`, `vegetarian`, `budget=30.0`) in 4.23 s; verified stock and saved Draft #1 (`28.50 EUR`, `18:30`) with confirm reminder and **0 Groq API calls**. | **Pass** |
| **F-02** | *"Can I order a pepperoni pizza and a coca cola for 18:00?"* | Fine-tuned `Qwen/Qwen3.5-4B` (LoRA) → off-menu refusal | Extracted `unknown_items: ["pepperoni pizza", "coca cola"]` in 3.19 s; refused cleanly with **0 drafts saved** and **0 tool calls**. | **Pass** |
| **G-02** | Streamlit end-to-end check: RAG toggle, Multi-Agent toggle, Fine-Tuned Extractor toggle, plus draft & MCP Confirm/Cancel | Streamlit browser UI → live Groq + RAG + Multi-Agent + Local LoRA + MCP | Manual browser run on 2026-12-06 (5 steps, see section 5 below): RAG on/off, multi-agent coordination, MCP Confirm refused during an outage and then confirmed. Fine-tuned extractor toggle not tested in the browser (needs PyTorch and the 4B base model locally). Automated `AppTest` also passes (`tests/test_app.py`). | **Pass** *(fine-tuned toggle not covered)* |

### 5. G-02: manual Streamlit browser check (live Groq, 2026-12-06)

Run by Juyin Tang with `streamlit run app.py` on commit `33dde9c`, service day fixed to Friday 2026-11-06. Screenshots are in [screenshots/](screenshots/).

| Step | What we did | What we saw | Evidence | Result |
|---|---|---|---|---|
| 1. RAG on | Asked *"Do you have cross-contamination warnings for peanut allergies in the kitchen?"* with RAG on and single-agent mode | Tool calls: `search_restaurant_policies · RAG knowledge base · ok`. The answer cited `allergen_and_cross_contamination.md` ("Shared kitchen and cross-contamination"): one shared kitchen, peanuts in the Vegan Thai Curry, no nut-free preparation zone. | [g02_1_rag_on.png](screenshots/g02_1_rag_on.png) | **Pass** |
| 2. RAG off | New session, RAG toggle off, same question | No tool call. The answer said it has no information about cross-contamination and recommended contacting the restaurant; it invented no policy. | [g02_2_rag_off.png](screenshots/g02_2_rag_off.png) | **Pass** |
| 3. Multi-agent | Multi-agent on, RAG on; asked for a vegan pickup order at 18:30 under 15 euros with a severe peanut allergy | Agent coordination (4 steps): Coordinator → Menu & Policy Specialist (`filter_dietary_options` ×2, `search_restaurant_policies`) → Order Specialist (`check_availability`, `calculate_total`, `draft_order`) → Safety Verifier (passed, 3 checks). Draft #1: Falafel Wrap + Lemonade, 13.00 €; the peanut-containing Vegan Thai Curry was avoided and the cross-contact risk was explained. | [g02_3_multi_agent.png](screenshots/g02_3_multi_agent.png) | **Pass** |
| 4. MCP Confirm, outage on | New single-agent draft (Draft #2, Margherita Pizza + Lemonade, 16.00 €); outage switch on; pressed Confirm | "The draft was not confirmed. Availability could not be checked: the inventory service returned HTTP 503." Draft #2 still waiting for confirmation. | [g02_4_confirm_refused.png](screenshots/g02_4_confirm_refused.png) | **Pass** |
| 5. MCP Confirm, outage off | Outage switch off; pressed Confirm again | "Draft 2 is confirmed. No payment was made." Status Confirmed; the buttons disappeared. | [g02_5_confirmed.png](screenshots/g02_5_confirmed.png) | **Pass** |

**Observations during G-02:**

- **Turning RAG off does not remove what is already in the conversation.** Our first RAG-off attempt asked the question again in the same chat: the model repeated the earlier RAG answer, including the file name, without calling any tool. For a fair with/without comparison, each variant needs a new session (the comparison runner already does this).
- **A page reload starts a new session**, so the draft from step 3 was no longer in the cart after a reload (known limit, PBI-24). We created a new draft for steps 4–5.
- The fine-tuned extractor toggle was not tested in the browser on this machine; F-01 and F-02 above were run locally by the teammate who trained the adapter.

---

## Summary of Sprint 3 paired comparisons

Full methodology, side-by-side transcripts, and metrics live in [SPRINT_3_COMPARISON.md](SPRINT_3_COMPARISON.md).

| Comparison | Status | Headline result |
|---|---|---|
| **1. Without RAG vs. With RAG** (`R-01`–`R-06`, Groq `qwen/qwen3.8-27b`) | **Done (2026-12-05)** | Without RAG: **1 Pass, 1 Partial, 4 Fail** (33% critical-check pass, 8 API calls). With RAG: **3 Pass, 2 Partial, 1 Fail** (83% critical-check pass, 14 API calls, 0 fabricated citations). |
| **2. Single Agent vs. Multi-Agent** (`M-01`–`M-06`, Groq `qwen/qwen3.8-27b`) | **Done (2026-12-05)** | Single Agent: **5 Pass, 0 Partial, 1 Fail** (22 API calls, avg 57.3 s). Multi-Agent: **6 Pass, 0 Partial, 0 Fail** (31 API calls [+41%], avg 70.0 s, 0 safety regressions). |
| **3. Base Qwen vs. Fine-Tuned Qwen** (`F-T01`–`F-T16`, local `Qwen/Qwen3.5-4B`) | **Done (2026-12-06)** | Base: **13/16 Pass (81.2% exact match)**, avg 3.68 s. Fine-Tuned LoRA (18.77 MB): **14/16 Pass (87.5% exact match, +6.3 pp)**, avg 3.83 s, val_loss `0.0542 -> 0.0049`; E2E `F-01` & `F-02` Pass locally with 0 Groq calls. |

---

## Short evaluation summary (so far)

- **RAG integrated and verified live:** On the 6 restaurant-policy and hybrid questions (`R-01`–`R-06`), enabling RAG raised critical-check success from **2/6 (33%)** to **5/6 (83%)** with **0 fabricated policy citations** and clean missing-evidence refusal (`E-13`/`R-06`).
- **Multi-Agent integrated and verified live:** On the 6 multi-step and safety tasks (`M-01`–`M-06`), Multi-Agent achieved **6/6 Pass** vs. **5/6 Pass** for Single Agent—fixing the `R-05`/`M-06` celiac retrieval miss in the same 2 API calls via `discovery_only` fast-path routing and adding visible coordination traces and proactive gluten-free warnings (`M-02`), at the trade-off of +41% Groq API calls (31 vs. 22) across collaborative order requests.
- **Fine-Tuned `Qwen/Qwen3.5-4B` integrated and verified locally:** LoRA reduced validation loss 11× (`0.0542 → 0.0049`), lifted held-out exact match from **81.2% to 87.5%** (fixing `F-T06` and `F-T13`, while revealing honest edge-case regressions on `F-T10`/`F-T11`), and passed `F-01` and `F-02` end to end against SQLite + Mock Inventory API with **0 Groq API calls**.
- **Unit test regression check:** All 239 Sprint 1–2 unit tests plus 56 new Sprint 3 tests (RAG, Multi-Agent, Fine-Tuning) pass, plus 3 tests for the E-13 check fix and 1 for the PBI-22 prompt rule (**299/299**).
- **Final live regression sweep (2026-12-06, single run):** `E-01`–`E-11` show no regression from Sprint 2 (10 Pass, E-05 Partial; E-03 improved to Pass). RAG scenarios: E-12 Partial (no citation), E-13 automated Fail but manual Pass, because the keyword check missed a correct "don't mention" answer ([eval_results/groq_2026-12-06_1205.json](eval_results/groq_2026-12-06_1205.json)).
- **G-02 manual Streamlit check (2026-12-06):** 5 of 5 browser steps Pass (RAG on/off, multi-agent coordination, MCP Confirm refused during an outage and confirmed after it); screenshots in `docs/screenshots/`. Turning RAG off mid-conversation still lets the model repeat earlier retrieved text.
- **PBI-22 closest-dish rule (2026-12-06):** after the new prompt rule, a full re-run gave 12 Pass, 1 Partial (E-12), 0 Fail; E-05 moved from Partial to Pass with no regression ([eval_results/groq_2026-12-06_1616.json](eval_results/groq_2026-12-06_1616.json)).
- **Evaluation-check fix:** the E-13 false negative is fixed in `src/evaluation.py` and covered by 3 new unit tests.
- **Remaining evaluation work:** the fine-tuned extractor toggle is not covered by a browser check.

## What we cannot conclude

- The menu, stock, and four policy Markdown files are synthetic student-project data; passing tests do not prove real-world allergen or celiac safety.
- Six single-run live RAG comparison cases demonstrate concrete behavior and failure modes, not general statistical reliability across arbitrary customer phrasing.
- The final live regression sweep is one run per scenario. It shows that the Sprint 1–2 behaviour still works with the RAG tool added, not that it works every time.
