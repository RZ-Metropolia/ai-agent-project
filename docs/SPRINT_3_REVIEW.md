# Sprint 3 Review — Restaurant Order Agent

- **Sprint:** 3 (2026-11-19 to 2026-12-06)
- **Team:** Juyin Tang (Product Owner), Zongru Li (Scrum Master), Rui Zhao. All three are developers. The roles rotated in Sprint 3: in Sprint 2, Zongru Li was Product Owner and Juyin Tang was Scrum Master.
- **Sprint Goal:** "Extend the Restaurant Order Agent with three integrated AI capabilities—RAG over restaurant policy documents, a multi-agent workflow, and a fine-tuned Qwen model—while preserving all Sprint 1–2 functionality and evaluating every addition with paired comparisons and unit tests."

## Was the Sprint Goal met?

**Yes, with known limits.** All three capabilities are built into the same product, not as separate demos: the RAG policy tool and the multi-agent mode can be switched on and off in the Streamlit sidebar, and the fine-tuned extractor runs in the same order workflow. Each one has a paired comparison and unit tests. The final live regression sweep shows that the Sprint 1–2 workflows still work.

Limits:

- Every live result comes from a single run on a small set of inputs (6 RAG, 6 multi-agent, 16 fine-tuning cases). The results show behaviour, not reliability.
- The fine-tuned extractor needs the 4B base model and PyTorch on the local machine. It was not tested in the browser on a second machine.
- The corrective retry (PBI-21) has still never been triggered in a real Groq run.

## What changed across the three sprints

| | Sprint 1 | Sprint 2 | Sprint 3 |
|---|---|---|---|
| Interface | Command-line chat, Colab notebook | Streamlit page with chat, cart, Confirm and Cancel | Same page, plus sidebar switches for RAG, multi-agent and the fine-tuned extractor |
| Knowledge | Structured menu data in SQLite | Same | Plus 4 policy documents (allergens, kitchen, pickup, packaging) searched with TF-IDF RAG |
| Agents | One Qwen agent with 6 tools | One agent with 6 direct tools + 2 MCP tools | Single agent kept as baseline; multi-agent mode with Coordinator, Menu & Policy Specialist, Order Specialist and Safety Verifier |
| Models | Qwen on Groq; Qwen3.5-4B in Colab | Same | Plus a LoRA adapter on `Qwen/Qwen3.5-4B` for structured order extraction |
| Unit tests | 154 | 239 | 299 |
| Assistant evaluation | 8 scenarios | 11 scenarios + 1 Streamlit check | 13 scenarios + 3 paired comparisons + 1 Streamlit check |

## Increment shown

1. **RAG on and off** (G-02 steps 1–2): *"Do you have cross-contamination warnings for peanut allergies in the kitchen?"* With RAG, the answer cites `allergen_and_cross_contamination.md` and says there is no nut-free preparation zone. Without RAG, in a new session, the assistant says it has no information and invents no policy.
2. **Multi-agent order** (G-02 step 3): a vegan pickup order under 15 euros for a customer with a severe peanut allergy. The "Agent coordination" panel shows four roles; the draft is Falafel Wrap + Lemonade, 13.00 €, and avoids the peanut-containing Vegan Thai Curry.
3. **MCP and API failure** (G-02 steps 4–5): with the inventory outage switched on, Confirm is refused (HTTP 503) and the draft keeps waiting; with the outage off, the same button confirms it. No payment is made.
4. **Fine-tuned extraction** (F-01, F-02): *"two margheritas and a lemon drink for half past six"* becomes a valid draft; an off-menu request (pepperoni pizza, coca cola) is refused with no draft.

Screenshots: [screenshots/](screenshots/). Entry points: `streamlit run app.py`; `python -m src.cli --trace` with `--no-rag` or `--multi-agent`.

## Completed work

| Item | What was delivered | Evidence |
|---|---|---|
| Sprint 1–2 baseline | Six direct tools, SQLite, mock inventory API, MCP server and client, Streamlit page | Final live regression sweep 2026-12-06: E-01–E-11 show no regression (10 Pass, E-05 Partial as before; E-03 improved to Pass). `SPRINT_3_EVALUATION.md` section 1 |
| PBI-13 RAG | 4 synthetic policy documents, 15 chunks, TF-IDF retrieval (`top_k=3`, `min_score=0.12`), `search_restaurant_policies` tool with sources and a "no evidence" result | `src/rag/`, `RAG_NOTES.md`. Comparison 1: critical checks passed 2/6 without RAG, 5/6 with RAG, 0 fabricated citations |
| PBI-16 Multi-agent | Coordinator with 3 routes, two specialist agents with separate tool sets, deterministic Safety Verifier, coordination trace; single agent kept as baseline | `src/multi_agent/`, `MULTI_AGENT_NOTES.md`. Comparison 2: 6/6 Pass vs. 5/6, at +41% Groq calls and +22% time |
| PBI-17 Fine-tuning | LoRA on `Qwen/Qwen3.5-4B` (r=8, 0.108% trainable parameters); synthetic data with no overlap: 160 train, 24 validation, 16 held-out test; adapter integrated into the order workflow | `src/finetuning/`, `FINETUNING_NOTES.md`, `models/qwen35_4b_order_lora/`. Comparison 3: exact match 81.2% → 87.5% on the 16 held-out cases |
| PBI-22 answer criteria | Product Owner decision: the safety verdict is critical; naming every allergen and the closest dish are non-critical but asked for. New prompt rule: when nothing matches, name the closest dish and the condition it does not meet. | Re-run of E-01–E-13 on 2026-12-06: 12 Pass, 1 Partial (E-12), 0 Fail; E-05 Partial → Pass with no regression. `SPRINT_3_EVALUATION.md` section 1c |
| Unit tests | 60 new tests for RAG, multi-agent, fine-tuning, the evaluation checks and the PBI-22 prompt rule | 299/299 pass on Python 3.12, and 295/295 (before the last 4 tests) on Python 3.13. `SPRINT_3_UNIT_TESTS.md` |
| Assistant evaluation | Live RAG, multi-agent and fine-tuning scenarios; final regression sweep; manual Streamlit check G-02 (5/5 steps) | `SPRINT_3_EVALUATION.md`, `docs/eval_results/`, `docs/screenshots/` |

## Partially completed work and known problems

| Item | What is missing or wrong | Next action |
|---|---|---|
| PBI-21 corrective retry | Never triggered in a real run (`model_retries` was 0 in every Groq run of the RAG and multi-agent comparisons and the final regression sweep), so there is still no evidence that it fixes the Sprint 1 failure. | Keep it Partial. |
| RAG retrieval on short queries | TF-IDF returned no evidence for the one-word query "celiac" (R-05 Fail). The multi-agent mode avoided the miss with a more descriptive query (M-06). | Try query expansion or embedding retrieval, and compare on R-05. |
| Fine-tuned extractor | Two held-out failures: one missed dietary label (F-T11) and "iced latte" mapped to Iced Tea (F-T10). Runs only where the base model and PyTorch are installed. | More varied training phrasings, especially off-menu drinks. |
| RAG switch mid-conversation | Turning RAG off does not remove text that was already retrieved earlier in the chat; the model repeated it (found in G-02). | Start a new session when switching modes; consider clearing history on a mode change. |
| Evaluation checks | The keyword check marked a correct E-13 answer as Fail. Fixed in `src/evaluation.py` with 3 unit tests, but E-13 has not been re-run on Groq since. | Re-run E-13 at the next live evaluation. |

## Not completed or moved

| Item | Decision |
|---|---|
| PBI-24 (drafts after a page reload), PBI-25 (one long MCP connection) | Not selected in Sprint 3. A reload still starts a new session (seen again in G-02). |
| PBI-15 (past pickup times), PBI-19 (security tests), PBI-20 (reserve stock) | Not selected. |

## External API and services

The inventory API is our own mock REST API; it worked in every scenario that needed stock, and the outage switch still makes Confirm fail safely. Groq's free tier was tightened to 10 requests per minute and 100 per day per model, so every live evaluation had to be paced and planned around the daily limit.

## Responsible use

- All data is synthetic: menu, stock, policy documents and fine-tuning examples. Passing tests do not prove real allergen or coeliac safety, and the policy documents say so.
- The Groq API key stays in `.env` or a Colab secret and is never committed.
- The assistant never orders or pays; only the customer's button confirms a draft, after a new stock check.
- When retrieval finds nothing, the assistant says so instead of guessing (E-13, R-06).

## Feedback

- **Feedback:** the Streamlit page should be more user-friendly.
- **What we changed:** the sidebar now has labelled switches with short help texts for RAG, multi-agent mode and the fine-tuned extractor; each answer shows a "Tool calls" list and, in multi-agent mode, an "Agent coordination" panel that says which role did what; RAG answers name the policy document they used; there are more example requests to click. The G-02 browser check (`SPRINT_3_EVALUATION.md` section 5) used this version of the page.

## Changes to the Product Backlog

- PBI-13, PBI-16 and PBI-17 are Done.
- PBI-21 stays Partial.
- PBI-22 is Done (see Completed work).
- Candidate: better retrieval for short queries (R-05).
- Candidate: clear the conversation when RAG or multi-agent mode is switched.
- `docs/CONTRACT.md` (the tool contract between the data layer and the agent layer) was agreed by the whole team, step by step during the sprints.

## Scrum events

| Event | What happened |
|---|---|
| Sprint Planning | 2026-11-19, on Zoom and WeChat. The Sprint Goal and the selected items are in `SPRINT_3_BACKLOG.md`. |
| Daily Scrum / check-ins | Once a day, in meetings on Zoom and messages on WeChat. One obstacle: Groq's free tier was tightened to 10 requests per minute and 100 per day. Live runs were paced (at least 7 s between calls in the comparison runners). The RAG and multi-agent comparisons used 75 of the 100 daily requests on 2026-12-05, so the final regression sweep ran on 2026-12-06. |
| Sprint Review | 2026-12-06, on Zoom and WeChat. The team went through the increment, the final regression sweep, the G-02 browser check and the three comparisons. Accepted: PBI-13, PBI-16, PBI-17, unit tests and evaluation. Accepted after the decision and re-run: PBI-22. Not accepted: PBI-21 (Partial). |
| Sprint Retrospective | 2026-12-06, on Zoom and WeChat. See below. |

## Retrospective

The team did the retrospective together. The list shows the team's shared view.

- **One helpful practice:** Every new capability got a paired comparison with the same inputs and success criteria fixed before the run (with/without RAG, single/multi-agent, base/fine-tuned). So we can say in numbers what each one added and what it cost, for example 5/6 instead of 2/6 critical checks passed with RAG, at 75% more Groq calls.
- **One delivery issue:** Groq's free tier was tightened to 100 requests per day per model. This limited how many live evaluations we could run, so every live result in Sprint 3 comes from a single run.
- **One specific improvement for future projects:** Involve more team members in the live evaluations and run each evaluation more than once, spread over several days and the members' own API keys, so results do not depend on one run or one daily limit.

Sprint 2 improvement to check: "give each task an owner, an estimate and a due date, and merge each item as its own reviewed pull request by that date." Mostly done: each Sprint 3 item had an owner, an estimate and a target date in `SPRINT_3_BACKLOG.md`, and each capability was added as its own commit. We reviewed code by talking it through in the team while we wrote it.

## What we learned across three sprints

- **Evidence first.** An item is Done only when a named test or evaluation result supports it. This kept PBI-21 Partial for two sprints, although its unit tests pass.
- **Automated checks need a human reader.** Keyword checks gave a false Fail (E-13) and partial results that were only a wording issue. Reading every answer and trace by hand found these cases.
- **Keep the safety rules in code, not in the prompt.** Budgets, stock, opening hours and confirmation are enforced by the tools and the MCP server, so even a wrong model decision cannot save an invalid draft (e.g. local Qwen in Sprint 2, M-04 in Sprint 3).
- **Each new capability has a cost.** RAG and multi-agent improved results, but used 75% and 41% more Groq calls. On a free tier with daily limits, this matters as much as accuracy.
- **Small samples show behaviour, not reliability.** All our live comparisons are single runs on 6–16 inputs.
