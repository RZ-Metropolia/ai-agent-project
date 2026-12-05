# Multi-Agent Architecture Notes — Restaurant Order Agent (Sprint 3, PBI-16)

## Why Multi-Agent?

In Sprint 1–2 (and the RAG baseline), one single agent carries all 9 tool schemas and 12 behavioral rules in a single system prompt. On hybrid requests that combine dietary/allergen discovery, kitchen policy lookup, live stock validation, and order drafting (for example: *"I have a severe peanut allergy and want a vegan pickup order for 18:30 under 15 euros... also tell me about peanut cross-contamination risk"*), a single loop can mix discovery and transactional steps or drop safety/confirmation warnings in its final reply.

The Sprint 3 multi-agent architecture separates **read-only discovery/policy lookup**, **transactional stock/order execution**, and **deterministic safety verification** into distinct cooperating roles while keeping the single-agent baseline (`src/agent.py`) completely intact for paired comparison.

---

## Architecture & Roles (`src/multi_agent/`)

```text
Customer Request
       │
       ▼
┌────────────────────────────────────────────────────────────────┐
│  1. Coordinator (src/multi_agent/coordinator.py)               │
│     Classifies request into 1 of 3 routes (0 LLM calls):       │
│     • draft_management    -> Order Specialist -> Safety Verifier│
│     • discovery_only      -> Menu & Policy    -> Safety Verifier│
│     • collaborative_order -> Menu & Policy -> Order -> Verifier│
└────────────────────────────────────────────────────────────────┘
       │
       ├──► 2. Menu & Policy Specialist (`menu_policy_agent`)
       │       Tools (read-only, max 4):
       │       - search_menu
       │       - filter_dietary_options
       │       - get_ingredients
       │       - search_restaurant_policies (RAG, when enabled)
       │       Output: verified dishes, allergens, policy notes + handoff payload
       │
       ├──► 3. Order Specialist (`order_agent`)
       │       Tools (transactional + MCP, 5):
       │       - check_availability
       │       - calculate_total
       │       - draft_order
       │       - list_drafts (MCP)
       │       - cancel_draft (MCP)
       │       Output: stock check, draft save/refusal/cancel, final reply
       │
       └──► 4. Safety & Grounding Verifier (`safety_verifier`)
               Deterministic audit (0 LLM calls):
               - Verifies draft-confirmation reminder when `draft_order` succeeds
               - Restores allergen cross-contamination warning if dropped in handoff
               - Checks RAG citations via `check_grounding`
               - Flags `inventory_unavailable` / `mcp_unavailable` outages
```

### Strict Tool Isolation (Least Privilege)

- `MENU_POLICY_TOOLS` and `ORDER_TOOLS` in [src/multi_agent/roles.py](../src/multi_agent/roles.py) are **disjoint** (`MENU_POLICY_TOOLS & ORDER_TOOLS == set()`) and together cover all 9 tools.
- Enforcement happens at **two layers**:
  1. **Model schema binding:** `build_multi_agent_models()` binds only each specialist's tool schemas (and for `LocalQwen`, `with_tools()` shares the single loaded 4-bit model in GPU memory so weights are never loaded twice).
  2. **Runtime executor:** `run_tool_loop()` passes only the specialist's `tool_map`, so any out-of-role tool call is refused with `unknown_tool`.

---

## Communication, Handoffs, and Failure Handling

- **Handoff state (`build_handoff_message`):** On `collaborative_order` routes, the Coordinator extracts verified dish facts (`name`, `price_eur`, `served_today`, `allergens`) and retrieved RAG policy chunks from `menu_policy_agent`'s tool trace and passes them alongside `menu_policy_agent`'s summary to `order_agent`.
- **Visible coordination trace (`AgentResult.agent_steps`):** Every turn records an ordered list of steps (`agent`, `role`, `action`, `status`, `summary`, `tools_used`, `handoff_to`, `handoff_payload`, `notes`).
  - In **CLI** (`python -m src.cli --multi-agent --trace`), each agent step and `[agent]` tool tag is printed.
  - In **Streamlit** (`app.py`), toggling **Use multi-agent mode** in the sidebar displays a dedicated **Agent coordination** expander above **Tool calls**.
- **Failure & escalation paths:**
  - If `menu_policy_agent` stops with `model_error`, `tool_limit`, or `round_limit`, the Coordinator stops immediately without calling `order_agent`.
  - If `order_agent` hits `inventory_unavailable` or a budget/stock refusal, no draft is saved and `safety_verifier` records the outage code in the trace.
  - If `order_agent` forgets the draft-confirmation reminder or drops an allergen cross-contamination warning retrieved by `menu_policy_agent`, `safety_verifier` logs `status: "corrected"` and appends the verified safety/confirmation note.

---

## How to Run & Compare

```bash
# Interactive CLI (single-agent baseline vs. multi-agent)
python -m src.cli --trace
python -m src.cli --multi-agent --trace

# Streamlit UI (use "Use multi-agent mode" toggle in the sidebar)
streamlit run app.py

# Paired Comparison 2: Single Agent vs. Multi-Agent (paced for Groq 10 RPM / 100 RPD)
python -m src.multi_agent_comparison --mode groq --min-interval 7.0

# Offline multi-agent unit tests (no API key or GPU needed)
python -m unittest tests/test_multi_agent.py -v
```

---

## Known Trade-Offs and Limitations

- **Extra LLM calls on collaborative orders:** Splitting discovery and order assembly adds at least one LLM round-trip on `collaborative_order` requests compared to a single agent, which matters under Groq's 10 RPM / 100 RPD free-tier quota. The Coordinator's fast paths (`discovery_only` and `draft_management`) mitigate this on simpler questions by invoking only one LLM specialist.
- **Rule-based routing edge cases:** The Coordinator uses transparent regex heuristics (`route_request`) instead of an extra LLM router call to save latency and API quota. Unusual phrasings can occasionally fall into `collaborative_order` when `discovery_only` would suffice (safe, since both agents still answer accurately, at the cost of one extra call).
- **Single-pass handoff:** Currently `order_agent` receives candidate dishes from `menu_policy_agent` in one forward handoff rather than looping back to `menu_policy_agent` if all handoff candidates are sold out.
