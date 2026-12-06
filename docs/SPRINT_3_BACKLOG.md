# Sprint 3 Backlog — Restaurant Order Agent

## Sprint Goal

**"Extend the Restaurant Order Agent with three integrated AI capabilities—RAG over restaurant policy documents, a multi-agent workflow, and a fine-tuned Qwen model—while preserving all Sprint 1–2 functionality and evaluating every addition with paired comparisons and unit tests."**

- **Sprint:** 3 (2026-11-19 to 2026-12-06)

## Roles

- Zongru Li (Z)
- Rui Zhao (R)
- Juyin Tang (J)

> Roles rotated in Sprint 3: Juyin Tang (J) became Product Owner and Zongru Li (Z) became Scrum Master. In Sprint 2, Z was Product Owner and J was Scrum Master.

| Role | Person | Planned focus in Sprint 3 |
|---|---|---|
| Product Owner | J | Prioritize Sprint 3 PBIs (RAG, Multi-Agent, Fine-Tuning, PBI-22), define pre-run comparison criteria, and validate acceptance evidence before marking items Done. |
| Scrum Master | Z | Track task due dates (Sprint 2 retrospective action), manage Groq's updated free-tier rate limit (10 RPM / 100 RPD), and coordinate final integration and review readiness. |
| Developers | Z, R, J | All three implement modules, paired comparisons, unit tests, and documentation (see owners below). |

### Sprint 2 Retrospective Improvement Applied

At the Sprint 2 Retrospective, the team agreed to assign each task an **owner**, an **estimate**, and a **target due date**, and merge items incrementally instead of concentrating work on the last day of the sprint. RAG (PBI-13) has been implemented, unit-tested, and live-compared first as an independent vertical slice.

## Selected items and tasks

| Product Backlog item | Implementation tasks | Owner(s) | Estimate | Target date | Status | Acceptance evidence |
|---|---|---|---|---|---|---|
| Sprint 1–2 baseline | Preserve all 6 direct tools, SQLite DB, mock inventory API, MCP server/client, and Streamlit page; re-run unit tests and E-01–E-11 regression evaluation | Z, R, J | — | End of sprint | **Done** | All 239 Sprint 1–2 unit tests still pass inside the 299-test suite. Final live Groq regression sweep on 2026-12-06 (`docs/eval_results/groq_2026-12-06_1205.json`, single run): E-01–E-11 show no regression (10 Pass, E-05 Partial as in Sprint 2; E-03 improved to Pass). See `SPRINT_3_EVALUATION.md` section 1. |
| **PBI-13 (RAG)** | Author 4 synthetic policy docs (`data/knowledge/`); build TF-IDF chunker/indexer/retriever + `search_restaurant_policies` tool (`src/rag/`); integrate with agent, CLI (`--no-rag`), and Streamlit sidebar toggle; write `docs/RAG_NOTES.md` and `tests/test_rag.py` | R (J: tested in the regression sweep and G-02) | 5 SP | 2026-12-05 | **Done** | `data/knowledge/*.md`, `data/rag_index.json`, `src/rag/`, `docs/RAG_NOTES.md`, `docs/CONTRACT.md`, `README.md`; 21 new unit tests pass (`tests/test_rag.py`, `test_agent.py`, `test_app.py`). |
| **PBI-13 (Comparison 1)** | Run paired **Without RAG vs. With RAG** evaluation live on Groq (`qwen/qwen3.8-27b`, paced at ≥7.0 s/call) on 6 shared policy/hybrid/missing-evidence inputs; save raw traces and write comparison analysis | R | 2 SP | 2026-12-05 | **Done** | `src/rag_comparison.py`; `docs/eval_results/rag_comparison_groq_2026-12-05_1932.json`; `docs/SPRINT_3_COMPARISON.md` (Without RAG: 1 Pass, 1 Partial, 4 Fail; With RAG: 3 Pass, 2 Partial, 1 Fail; 0 fabricated citations). |
| **PBI-16 (Multi-Agent System)** | Design and implement cooperating agents with distinct roles/tools (Coordinator, Menu & Policy Specialist, Order Specialist, Safety Verifier), coordination trace, and preserved single-agent baseline; integrate mode switch in CLI (`--multi-agent`) and Streamlit sidebar; add unit tests (`tests/test_multi_agent.py`) and `docs/MULTI_AGENT_NOTES.md` | R (lead), Z | 8 SP | 2026-12-05 | **Done** | `src/multi_agent/` (`roles.py`, `coordinator.py`), `src/cli.py`, `src/app_logic.py`, `app.py`, `docs/MULTI_AGENT_NOTES.md`; 20 new unit tests pass (`tests/test_multi_agent.py`, `test_app_logic.py`, `test_app.py`). |
| **PBI-16 (Comparison 2)** | Run paired **Single Agent vs. Multi-Agent** evaluation live on Groq on 6 shared inputs (`M-01`–`M-06`) with pre-defined criteria; record traces, latency/API calls, and trade-offs in `docs/SPRINT_3_COMPARISON.md` | R, Z | 2 SP | 2026-12-05 | **Done** | `src/multi_agent_comparison.py`; `docs/eval_results/multi_agent_comparison_groq_2026-12-05_2015.json`; `docs/SPRINT_3_COMPARISON.md` (Single Agent: 5 Pass, 1 Fail, 22 calls; Multi-Agent: 6 Pass, 0 Fail, 31 calls). |
| **PBI-17 (Qwen Fine-Tuning)** | Build zero-leakage structured order-extraction dataset (`train=160`, `val=24`, `test=16`); run local LoRA fine-tuning on `Qwen/Qwen3.5-4B` (reproducible script + saved 18.77 MB PEFT adapter `models/qwen35_4b_order_lora/`); connect real inference into product workflow (CLI `--extractor` & Streamlit toggle); add unit tests (`tests/test_finetuning.py`) and `docs/FINETUNING_NOTES.md` | R | 8 SP | 2026-12-06 | **Done** | `data/finetuning/*.jsonl`, `src/finetuning/`, `models/qwen35_4b_order_lora/`, `docs/FINETUNING_NOTES.md`, `docs/eval_results/finetune_train_metrics.json` (val_loss `0.0542 -> 0.0049`); 15 new unit tests pass (`tests/test_finetuning.py`, `test_app_logic.py`). |
| **PBI-17 (Comparison 3)** | Run paired **Base Qwen3.5-4B vs. Fine-Tuned Qwen3.5-4B (LoRA)** evaluation on the 16-case held-out test set (`F-T01`–`F-T16`) + E2E workflow checks (`F-01`, `F-02`); record metrics and error analysis in `docs/SPRINT_3_COMPARISON.md` | R | 2 SP | 2026-12-06 | **Done** | `src/finetuning/compare.py`; `docs/eval_results/finetune_comparison_qwen35_4b_2026-12-06_0729.json`; `docs/SPRINT_3_COMPARISON.md` (Base: 13/16 Pass [81.2%]; Fine-Tuned: 14/16 Pass [87.5%]; `F-01` & `F-02` Pass with 0 Groq calls). |
| **PBI-22 (Carry-over)** | Decide E-03 (mention second allergen `soy`) and E-05 (suggest nearest dish `Berry Sorbet`) answer criteria; update prompt or check accordingly | J (Product Owner decision), Z | 1 SP | 2026-12-06 | **Done** | Decision: the safety verdict is critical; naming every allergen and the closest dish are non-critical but asked for in the prompt. New rule 6 in `src/agent.py` + 1 unit test. Live re-run E-01–E-13 (`docs/eval_results/groq_2026-12-06_1616.json`): 12 Pass, 1 Partial (E-12), 0 Fail; E-05 Partial → Pass, no regression. |
| **Sprint 3 Unit Tests** | Extend unit tests for RAG, Multi-Agent, and Fine-Tuning helpers; save full test output in `docs/test_results/sprint3_unit_tests.txt` and document in `docs/SPRINT_3_UNIT_TESTS.md` | Z, R, J | 3 SP | End of sprint | **Done** | All Sprint 3 unit tests done: **299 tests ran, 299 passed, 0 failed** (`docs/SPRINT_3_UNIT_TESTS.md`, `docs/test_results/sprint3_unit_tests.txt`). |
| **Sprint 3 Evaluation** | Run full end-to-end assistant evaluation (Sprint 1–2 regression E-01–E-11 + RAG E-12–E-13 + Multi-Agent + Fine-Tuned + Streamlit manual check G-02) and document in `docs/SPRINT_3_EVALUATION.md` | J (with Z, R) | 3 SP | End of sprint | **Done** | Live RAG (R-01–R-06), multi-agent (M-01–M-06) and fine-tuned (F-01, F-02) results recorded. Final live regression sweep E-01–E-13 done on 2026-12-06 (`groq_2026-12-06_1205.json`; E-13 automated Fail is a keyword-check false negative, manual Pass). Manual Streamlit browser check G-02 passed on 2026-12-06 (5/5 steps; screenshots in `docs/screenshots/`). |
| **Scrum & Submission Docs** | Update `PRODUCT_VISION.md`, `PRODUCT_BACKLOG.md`, `README.md`, `docs/CONTRACT.md` (approve draft status); write `SPRINT_3_REVIEW.md` (with Retrospective) and Sprint 3 Jigsaw presentation slides | Z, R, J | 2 SP | End of sprint | **In progress** | `README.md`, `docs/CONTRACT.md`, `docs/RAG_NOTES.md`, `docs/SPRINT_3_COMPARISON.md`, `docs/SPRINT_3_BACKLOG.md`, `docs/SPRINT_3_EVALUATION.md`, and `docs/SPRINT_3_UNIT_TESTS.md` updated for RAG. Vision, Product Backlog, Review/Retrospective, and Jigsaw slides pending completion of PBI-16 and PBI-17. |

## Definition of Done

An item is Done when:

1. It runs reproducibly from the `README.md` instructions.
2. It meets its acceptance criteria in `PRODUCT_BACKLOG.md` and Sprint 3 course requirements.
3. It is integrated into the same Restaurant Order Agent product (not a disconnected standalone demo).
4. It has recorded evidence named in this file: unit tests, evaluation traces, and (for RAG, Multi-Agent, Fine-Tuning) a paired comparison with pre-defined criteria.
5. Sprint 1–2 scenarios still work, or any regression is explicitly recorded and explained.
6. No credentials, API keys, or personal/restricted data are committed to the repository.

## Risks and blockers

| Risk or blocker | Status | Mitigation / plan |
|---|---|---|
| **Groq free-tier rate limit tightened (10 RPM, 100 RPD per model) + 1000-token output cap** | Active | Keep `GROQ_MAX_TOKENS=800`, pace live evaluation/comparison scripts (`--min-interval 7.0` in `src/rag_comparison.py`), and batch final E-01–E-13 regression runs once Multi-Agent is complete so daily quota (100 RPD) is not exhausted prematurely. |
| **TF-IDF retrieval misses on 1-word queries** | Observed in R-05 (`"celiac"`) | Documented honestly in `SPRINT_3_COMPARISON.md` and `RAG_NOTES.md`. Assistant failed safely (did not invent celiac safety). Consider encouraging descriptive queries in prompt or testing hybrid retrieval if needed. |
| **Multi-agent token/request multiplication on Groq** | Planned risk | Each extra agent turn costs additional Groq API calls under the 10 RPM / 100 RPD cap. Keep the multi-agent topology lean (e.g., 2–3 focused steps, compact structured handoffs) and share the rate limiter from `src/rag_comparison.py`. |
| **Colab GPU availability for Qwen LoRA fine-tuning** | Planned risk | Use a small Qwen base model (e.g., `Qwen2.5-1.5B-Instruct` or `Qwen3.5-4B` with 4-bit QLoRA) on a free Colab T4 GPU, save the adapter cleanly (Hugging Face Hub or repo/release link), and record exact notebook/script steps early. |
| **PBI-21 corrective retry still unobserved in real Groq runs** | Open from Sprint 2 | Continue logging `model_retries` in all Sprint 3 evaluation JSON files; keep PBI-21 marked Partial until observed live. |
| **`docs/CONTRACT.md` review sign-off** | Handled | Agreed by the whole team, step by step during the sprints; the status in `docs/CONTRACT.md` is updated. |
