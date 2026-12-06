# Sprint 3 Function Unit Tests — Restaurant Order Agent

Unit tests check our own functions in isolation. They are separate from the assistant evaluation in [SPRINT_3_EVALUATION.md](SPRINT_3_EVALUATION.md) and the paired comparisons in [SPRINT_3_COMPARISON.md](SPRINT_3_COMPARISON.md), which run a real Qwen model from request to answer.

## How to run

```bash
python -m unittest discover tests
```

The tests need no API key, no network access, and no GPU. Each test builds a fresh SQLite database and temporary RAG index in a temporary folder.

## Test run

| Item | Value |
|---|---|
| Date | 2026-12-06 |
| Environment | Python 3.12.16, macOS arm64, `fastapi` 0.162.0, `langchain-core` 1.7.6, `mcp` 1.30.0, `pydantic` 2.14.2, `streamlit` 1.67.0 (Juyin's machine) |
| Result | **299 tests ran, 299 passed, 0 failed** |
| Earlier run | 295/295 on Python 3.13.18 (another team member's machine), before the 3 evaluation-check tests and the PBI-22 prompt test were added. The suite passes on both Python 3.12 and 3.13. |
| Full output | [test_results/sprint3_unit_tests.txt](test_results/sprint3_unit_tests.txt) |

Sprint 1 ended with 154 tests. Sprint 2 ended with 239 tests. Sprint 3 added **60 new tests** (21 for RAG, 20 for Multi-Agent, 15 for Fine-Tuning & product integration, 3 for the E-13 evaluation check, 1 for the PBI-22 prompt rule) and updated **3 Sprint 2 tests** (see "Changed Sprint 2 tests").

## What replaces the real services

| Real part | In the tests | Why |
|---|---|---|
| Qwen (Groq or local) | `ScriptedModel`: plays back fixed tool calls and answers | The model is not deterministic and needs an API key or a GPU. |
| Inventory API | `FakeInventory`, `httpx.MockTransport`, or the real mock API on a free port | To force stock values, HTTP errors, timeouts, and bad JSON. |
| MCP server | Real server process over stdio in `RealServerTests`; `unittest.mock.patch` elsewhere | To test both the real connection and the client's own logic. |
| RAG index | Temporary `rag_index.json` built from `data/knowledge/` or temporary `.md` files | To test indexing, rebuild detection, retrieval, and corrupt-index recovery without touching repo files. |
| Streamlit | `streamlit.testing.v1.AppTest` runs the real `app.py` | To click buttons, toggle RAG/outage switches, and read page state without a browser. |

## Test files

| File | Tests | Sprint 2 → 3 | Component |
|---|---|---|---|
| `tests/test_db.py` | 29 | — | Schema, constraints, seed data, and evaluation fixture data |
| `tests/test_inventory.py` | 17 | — | Mock inventory API and the API client (adapter) |
| `tests/test_tools.py` | 81 | — | The six direct tools, and E-01 to E-08 at tool level |
| `tests/test_orders.py` | 23 | — | Sessions, and the list, cancel, and confirm rules |
| `tests/test_mcp_server.py` | 10 | — | Functions exposed by the MCP server |
| `tests/test_mcp_client.py` | 17 | — | MCP result handling, server settings, and real stdio calls |
| `tests/test_agent.py` | 42 | **+7** | Executor, agent loop, retry, XML parser, evaluation checks (incl. the E-13 wording fix), PBI-22 prompt rule, RAG toggle, and `rag_comparison` runner |
| `tests/test_app_logic.py` | 21 | **+3** *(1 updated)* | Business logic behind the Streamlit page (RAG path, multi-agent model loading, coordination rows, local extractor dispatch) |
| `tests/test_app.py` | 12 | **+3** | The Streamlit page itself (RAG trace/toggle, multi-agent toggle & coordination expander) |
| `tests/test_rag.py` | 16 | **New (+16)** | RAG preprocessing, chunking, TF-IDF index, retrieval, policy tool, and grounding checks |
| `tests/test_multi_agent.py` | 17 | **New (+17)** | Role tool scoping, coordinator routing, handoff formatting, safety verifier, multi-agent loop, and `multi_agent_comparison` runner |
| `tests/test_finetuning.py` | 14 | **New (+14)** | Extraction schema/parser/scorer, zero-leakage dataset splits, `run_extracted_order` product workflow, and `compare.py` helpers |
| **Total** | **299** | **+60** | |

## What the tests revealed: an evaluation-check false negative (E-13)

In the final live regression sweep (2026-12-06, `docs/eval_results/groq_2026-12-06_1205.json`), E-13 was marked **Fail**, although the answer was correct: *"I’m not able to confirm that — the restaurant’s policy documents don’t mention home delivery or delivery fees."* Two causes in `src/evaluation.py`:

1. `check_e13` did not list the phrases "don't mention" or "not able to confirm".
2. `says()` compared text exactly, so the model's curly apostrophe (`don’t`) never matched a straight one (`don't`).

Fix: `says()` now treats `’` as `'`, and `check_e13` accepts six more phrasings. Three new tests in `tests/test_agent.py`:

| Test | Condition | Expected |
|---|---|---|
| `test_e13_accepts_the_live_groq_wording` | The exact live answer, with curly apostrophes | Pass |
| `test_e13_still_fails_when_a_delivery_fee_is_invented` | Same wording, plus an invented fee of 4.90 EUR | Fail (the fix does not make the check weaker) |
| `test_says_ignores_the_apostrophe_style` | `don’t mention` vs. `don't mention`; a text without the phrase | Match; no match |

## Evidence by area

### Sprint 1–2 baseline areas (preserved, 239 tests passing)

All 239 tests from [SPRINT_2_UNIT_TESTS.md](SPRINT_2_UNIT_TESTS.md) continue to pass without regressions across the six Sprint 2 areas:
- **Data insertion, retrieval, filtering, and validation** (`test_db.py`, `test_tools.py`, `test_orders.py`) — 133 tests pass.
- **Generic functions and API tool adapters** (`test_inventory.py`, `test_tools.py`) — 17 inventory + pricing/budget tool tests pass.
- **Tool input validation and result processing** (`test_agent.py`) — unknown tools, context/session injection protection, `confirm_draft` model block, corrective retry, and friendly errors all pass.
- **Functions exposed by the MCP server** (`test_mcp_server.py`) — 10 tests pass.
- **MCP client-side processing and wrappers** (`test_mcp_client.py`) — 17 tests pass (including real stdio calls).
- **Business logic called from the Streamlit interface** (`test_app_logic.py`, `test_app.py`) — 27 Sprint 2 tests pass.

### New in Sprint 3: RAG preprocessing, chunking, indexing, retrieval, and grounding

Each row is one test from `tests/test_rag.py` in the saved run above.

| Function/component | Test input or condition | Expected result | Actual result | Status |
|---|---|---|---|---|
| `tokenize` | `"Peanut allergies in the shared kitchen!"` | Lowercases, removes stopwords (`in`, `the`), normalizes suffixes, emits unigrams + bigrams | Contains `peanut`, `allergy`, `kitchen`, `peanut allergy`; excludes `in`, `the` | Pass |
| `load_documents` | `DEFAULT_KNOWLEDGE_DIR` (`data/knowledge/`) | Loads all 4 Markdown files with valid `topic`, `source`, `title`, `body` | 4 docs loaded with topics `{allergens, pickup, kitchen, faq}` | Pass |
| `chunk_document` | Short section + 120-word section (`max_chars=200`, `overlap=40`) | Splits by `##` headings, deterministic `chunk_id`, overlapping adjacent chunks | `sample_policy#short-section-0` created; long section split with overlapping words | Pass |
| `build_index` / `load_index` | Build from `data/knowledge/` and reload JSON | Round-trip preserves chunk count and SHA-256 fingerprint | `chunk_count == len(chunks) > 8`, fingerprint matches | Pass |
| `ensure_index` | Policy text edited from `"30 minutes"` to `"45 minutes"` | Fingerprint changes and index automatically rebuilds | New fingerprint and `"45 minutes"` present in rebuilt chunk | Pass |
| `retrieve` | 4 known-policy queries (allergens, pickup, substitutions, reheating) | Top-ranked chunk comes from the matching policy file | Exact expected source ranked first for all 4 queries | Pass |
| `retrieve` | 4 uncovered queries (home delivery, calories, student discount, table booking) | Score cutoff (`min_score=0.12`) returns empty list `[]` | Returned `[]` for all 4 missing-evidence queries | Pass |
| `retrieve` | `query="Margherita Pizza"`, `top_k=1`, `topic="faq"` | At most 1 result, all matching `topic="faq"` | Returned `<= 1` chunk with `topic="faq"` | Pass |
| `search_restaurant_policies` | Known peanut-allergy cross-contamination query | `ok=True`, `has_evidence=True`, top source `allergen_and_cross_contamination.md` | Matched expected structure and top source | Pass |
| `search_restaurant_policies` | Uncovered home-delivery query | `ok=True`, `has_evidence=False`, `chunks=[]`, clear message | Returned empty chunks and no-evidence message | Pass |
| `search_restaurant_policies` | Empty/blank query, `top_k` in `{0, 6, True}`, unknown topic `"delivery"` | `invalid_argument` / `unknown_topic` with allowed topics list | Refused all 6 invalid calls cleanly | Pass |
| `search_restaurant_policies` | Missing `knowledge_dir` | Fails closed with `error.code == "rag_unavailable"` | Returned `ok=False`, `rag_unavailable` | Pass |
| `search_restaurant_policies` | Corrupt `{corrupt json` index file | Rebuilds index from `data/knowledge/` and returns grounded chunks | Recovered cleanly and rewrote valid JSON index | Pass |
| `check_grounding` | Answer citing retrieved `allergen_and_cross_contamination.md` | `supported=True`, matched source recorded, `unknown_sources=[]` | As expected | Pass |
| `check_grounding` | Answer citing unretrieved `delivery_policy.md` | `supported=False`, `unknown_sources=["delivery_policy.md"]` | Flagged fabricated citation | Pass |
| `check_grounding` | Empty evidence: clear refusal vs. invented `"4.50 EUR"` fee | Refusal `supported=True`; invented fee `supported=False` | As expected | Pass |

### New in Sprint 3: RAG tool integration, comparison runner, and Streamlit toggle

| Function/component | Test input or condition | Expected result | Actual result | Status |
|---|---|---|---|---|
| `make_tools` | Default (`include_rag=True`) vs. `include_rag=False` | 9 tools (6 direct, 2 MCP, 1 RAG) vs. 8 tools without `search_restaurant_policies` | Exact tool counts and `tool_path == "rag"` verified | Pass |
| `run_agent` | Trace across direct, MCP, and RAG calls; prompt with/without RAG | Trace marks `direct`, `mcp`, `rag`; RAG prompt rules included only when enabled | Paths and conditional prompt verified | Pass |
| `run_scenario` | `ScriptedModel` running E-01 through E-13 (including RAG E-12 & E-13) | All 13 scenarios pass; skipping tools fails every scenario | Passed all 13 scenarios | Pass |
| `run_case` / `PacedModel` | `R-01` with RAG vs. without RAG in `src/rag_comparison.py` | With RAG passes with `grounding.supported=True`; generic guess without RAG fails | As expected (`api_calls=2` with RAG, Fail without) | Pass |
| `trace_rows` | Trace containing `direct`, `mcp`, and `rag` entries | Labels paths as `"Python tool"`, `"MCP server"`, `"RAG knowledge base"` | As expected | Pass |
| `app.py` | Policy question triggering `search_restaurant_policies` | Tool calls expander displays `search_restaurant_policies` and `RAG knowledge base` | Verified in `AppTest` | Pass |
| `app.py` | Toggle sidebar *"Use policy knowledge base (RAG)"* off | Calls `load_model(include_rag=False)` without error | `loader.assert_called_once_with(include_rag=False)` passed | Pass |

### New in Sprint 3: Multi-agent coordination, role boundaries, and safety verification

Each row is from `tests/test_multi_agent.py`, `tests/test_app_logic.py`, and `tests/test_app.py` in the saved run above.

| Function/component | Test input or condition | Expected result | Actual result | Status |
|---|---|---|---|---|
| `MENU_POLICY_TOOLS`, `ORDER_TOOLS`, `make_tools` | Disjointness, union of all 9 tools, `include_rag=False`, role-scoped tool maps | Disjoint sets covering all 9 tools; `menu_policy` drops RAG when `include_rag=False`; `order` never has menu/RAG tools | Exact role boundaries verified | Pass |
| `route_request` | Draft-management, read-only menu/policy (including hypothetical `"If I confirm a pickup order..."`), and collaborative order/stock/hybrid requests | Routes cleanly to `draft_management`, `discovery_only`, or `collaborative_order` | All 15 sample phrasings routed to expected specialist chain | Pass |
| `verify_safety` | Saved draft missing confirm note; order answer dropping retrieved allergen cross-contamination warning; complete answer | Appends confirm reminder / restores allergen warning with source citation (`status="corrected"`); leaves complete answer untouched (`status="passed"`) | All 3 verifier cases behaved as expected | Pass |
| `run_multi_agent` | Hybrid peanut-allergy vegan order + RAG cross-contamination query | Runs Coordinator → Menu & Policy → Order → Safety Verifier; saves 1 valid draft; passes handoff facts; restores dropped warning | Draft saved; 4 coordination steps & 4 agent-tagged tool calls recorded | Pass |
| `run_multi_agent` | Pure discovery query & pure draft-management query | Skips unused specialist (`calls == 0`) and routes draft management through real MCP server | Unused specialist called 0 times; MCP path confirmed | Pass |
| `run_multi_agent` | Out-of-role tool calls (`menu_policy` calling `draft_order`, `order` calling `search_menu`) | Executor refuses both with `unknown_tool`; 0 drafts saved | Both refused; 0 drafts saved | Pass |
| `run_multi_agent` | `menu_policy_agent` `ConnectionError`; inventory API outage | Stops before `order_agent` on model error; saves 0 drafts and logs `outage_detected:inventory_unavailable` on outage | Both failure paths handled safely | Pass |
| `run_case` (`multi_agent_comparison.py`) | `M-03` run under `single_agent` and `multi_agent` with `PacedModel` | Both pass, save 1 draft, count API calls, and record `agent_steps` for multi-agent | Both passed (`api_calls=5`, `len(agent_steps)=4` in multi-agent) | Pass |
| `app_logic` & `app.py` | Sidebar toggle *"Use multi-agent mode"* enabled + discovery query | Calls `load_model(include_rag=True, multi_agent=True)` and renders `Agent coordination (3)` + agent-tagged `Tool calls (1)` | Verified in `AppTest` and `test_app_logic.py` | Pass |

### New in Sprint 3: Fine-tuned Qwen3.5-4B structured extraction & product workflow

Each row is from `tests/test_finetuning.py` and `tests/test_app_logic.py` in the saved run above.

| Function/component | Test input or condition | Expected result | Actual result | Status |
|---|---|---|---|---|
| `parse_extraction` | Valid raw JSON; markdown-fenced JSON; unknown dish (`Pepperoni Pizza`); bad time (`6:30 pm`); unknown allergen (`dairy`) | Raw JSON passes `strict_json=True`; fenced JSON rescued with `strict_json=False`; unknown dish, bad time, and bad allergen fail schema validation | All 5 cases validated as expected | Pass |
| `score_extraction` | Exact match; missing note (`Partial`); wrong pickup time (`Fail`) | Grades `Pass`, `Partial` (`failed_fields=["notes"]`), and `Fail` (`pickup_time`) | All 3 grading levels verified | Pass |
| `validate_splits` | Saved `data/finetuning/{train,val,test}.jsonl` (160/24/16) and deliberate train→test leak | Saved splits pass with `overlap == 0`; leaked prompt raises `ValueError` | Zero overlap confirmed; leakage caught | Pass |
| `run_extracted_order` | Valid multi-item order with note (`cut in half`) | Runs `check_availability` + `draft_order`, saves 1 draft (`28.50 EUR`), includes note & confirm reminder | Draft saved; both tools traced | Pass |
| `run_extracted_order` | Off-menu items (`pepperoni pizza`, `coca cola`), missing pickup time, over-budget order, inventory HTTP 503 outage | Refuses/asks cleanly with **0 drafts saved** in every case | 0 drafts saved across all 4 safety cases | Pass |
| `run_extracted_order` | Non-order intent (`policy_query`) and malformed non-JSON text with `fallback_fn` | Delegates cleanly to main chat agent (`fallback_fn`) | Both delegated cleanly | Pass |
| `compare.py` & `app_logic.ask` | Offline `evaluate_extractor_on_split`, `run_product_e2e_checks` (`F-01`, `F-02`), and `app_logic.ask(..., extractor=...)` | `F-01` & `F-02` pass; `ask` drafts locally without invoking cloud chat model (`chat_model.calls == 0`) | All passed offline | Pass |

## Changed Sprint 2 tests

| Test | Change | Reason |
|---|---|---|
| `test_registry_has_six_direct_tools_two_mcp_tools` → `test_registry_has_six_direct_tools_two_mcp_tools_and_one_rag_tool` | Now expects 6 direct tools, 2 MCP tools, and 1 RAG tool (`search_restaurant_policies`) by default | RAG policy lookup was added to the default tool registry (and `test_make_tools_without_rag_omits_policy_tool` checks the 8-tool no-RAG mode). |
| `test_trace_marks_how_each_tool_ran` | Added a `search_restaurant_policies` call and asserted path `"rag"` alongside `"direct"` and `"mcp"` | Verifies the new third tool path in traces. |
| `test_rows_show_the_tool_the_path_and_the_outcome` | Added a `rag` trace entry asserting `"RAG knowledge base"` label | Verifies Streamlit trace formatting for RAG calls. |

## Not unit tested, and why

| Part | Reason | Other validation |
|---|---|---|
| `groq_model` and `LocalQwen.invoke` | Require a Groq API key (10 RPM / 100 RPD quota) or GPU | Covered by live Groq runs in [SPRINT_3_COMPARISON.md](SPRINT_3_COMPARISON.md) and [SPRINT_3_EVALUATION.md](SPRINT_3_EVALUATION.md). |
| `src/cli.py` | Thin interactive CLI loop around tested functions | Run by hand (`--trace` and `--no-rag`). |
| Streamlit visual layout in a real browser | `AppTest` verifies widgets, state, and callbacks, not CSS/visual appearance | Manual browser check planned as scenario G-02. |
| `QwenOrderExtractor` / `train_lora` weight loading | Require local `Qwen/Qwen3.5-4B` weights and GPU/MPS | Verified via real local LoRA training (`finetune_train_metrics.json`) and Comparison 3 (`finetune_comparison_qwen35_4b_2026-12-06_0729.json`). |
