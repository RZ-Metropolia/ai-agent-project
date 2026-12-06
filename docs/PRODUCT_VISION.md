# Product Vision

- **Product name:** Restaurant Order Agent
- **Team:** Group 1 — Zongru Li, Rui Zhao, Juyin Tang

## Vision statement

**For** pickup customers who have dietary needs, allergies, or a budget, who spend time reading menus and asking staff about ingredients, stock, and prices, the Restaurant Order Agent is a tool-using AI assistant that finds suitable menu items, checks live stock, calculates exact totals, answers policy questions (cross-contamination, pickup, packaging) from the restaurant's own documents, and prepares an order draft. Unlike a general chatbot, our product answers only from the restaurant's own database, inventory system and policy documents, says so when they do not cover a question, and never places or pays for an order.

## Target users

| User | Need |
|---|---|
| **Primary:** pickup customers with dietary needs (vegetarian, vegan, gluten-free, dairy-free), allergies, or a budget | Find food that matches the diet, avoid allergens, stay within the budget, and pick up at a chosen time. |
| **Secondary:** restaurant staff | Receive complete, checked order drafts and answer fewer repeated menu questions. |

## Problem

- Menus show dietary labels in different ways. Customers often must ask staff about allergens.
- Stock changes during the day. A customer can choose a dish that is already sold out.
- Customers add the prices themselves and can go over their budget.
- A general LLM can invent ingredients, prices, or "safe" claims. For allergies, this is dangerous.

## Value

- Answers come only from tool data: the menu database, the inventory API, a deterministic price calculation, and (since Sprint 3) retrieved policy text with its source.
- Fewer failed orders: the agent finds sold-out items, invalid pickup times, and budget overruns before it creates a draft.
- The customer stays in control: the agent only prepares a draft, and the customer confirms it.

## Why a tool-using AI assistant

The LLM is good at understanding a request in natural language, for example "a cheap vegan lunch without nuts", and at choosing the correct tools and arguments. The facts (prices, ingredients, allergens, stock) belong to the restaurant and change. Python code is better for exact filtering, arithmetic, and safety checks. The product uses the LLM for understanding and the tools for every fact.

## First-version scope (Sprint 1)

**Representative user request:** *"Prepare a vegetarian pickup order for one person at 18:30: one main course and one drink, with a total of at most 20 euros."*

**In scope**

- One end-to-end workflow: request → dietary and allergen filter → stock check → total and budget check → order draft.
- Qwen through Groq (`qwen/qwen3.8-27b`, main model) and local Qwen3.5-4B in Colab (comparison).
- Six tools: `search_menu`, `get_ingredients`, `filter_dietary_options`, `check_availability`, `calculate_total`, `draft_order`.
- SQLite database with menu items, ingredients, dietary labels, daily availability, draft orders, and order items. Synthetic sample data.
- Mock inventory REST API with error handling (sold-out item, service outage).
- Interaction through a Colab notebook and a command-line chat.
- Assistant-level evaluation with eight scenarios.

**Out of scope for Sprint 1**

- RAG, MCP, multi-agent design, and fine-tuning: the course puts them outside Sprint 1.
- Streamlit GUI: optional in Sprint 1; planned for Sprint 2.
- Payment, sending orders to the kitchen, and user accounts: not needed to show the first workflow, and payment is not allowed.

## Second-version scope (Sprint 2)

Sprint 2 keeps everything from Sprint 1 and adds one new workflow: **the customer sees, confirms, or cancels the drafts of their own session.**

**Representative user requests:** the Sprint 1 request above in the Streamlit page, then *"Please cancel my draft."* or a click on **Confirm**.

**In scope**

- A Streamlit page with a chat, a cart of drafts, Confirm and Cancel buttons, and the tool calls of each answer.
- An MCP server with three order tools (`list_drafts`, `cancel_draft`, `confirm_draft`) and an MCP client inside the assistant. The six Sprint 1 tools stay direct Python calls.
- Customer sessions: a draft belongs to one session.
- A corrective retry for tool calls that Groq refuses (from the Sprint 1 evaluation).
- Function unit tests with saved results, and an evaluation with Sprint 1 regression scenarios and MCP scenarios.

**Out of scope for Sprint 2**

- RAG, multi-agent design, and fine-tuning: the course puts them outside Sprint 2. Our first roadmap had RAG in Sprint 2, so PBI-13 moved to a later sprint.
- All six Sprint 1 tools through MCP: the course does not ask for it, and it would risk regressions.
- Payment, sending orders to the kitchen, and user accounts.

## Third-version scope (Sprint 3)

Sprint 3 keeps everything from Sprints 1 and 2 and adds three capabilities, each compared with the version without it.

**Representative user request:** *"I have a severe peanut allergy and want a vegan pickup order for 18:30 under 15 euros: one main and one drink. Also tell me if there is any peanut cross-contamination risk in the kitchen."* This needs the menu database, the policy documents, live stock and a budget check in one answer.

**In scope (done)**

- **RAG (PBI-13):** 4 synthetic policy documents, TF-IDF retrieval, a `search_restaurant_policies` tool that returns the source; can be switched off for comparison.
- **Multi-agent mode (PBI-16):** a Coordinator, a Menu & Policy Specialist, an Order Specialist and a Safety Verifier; the single agent stays as the baseline and default.
- **Fine-tuned order extraction (PBI-17, optional in the course):** a LoRA adapter on `Qwen/Qwen3.5-4B` that turns informal order text into structured JSON.
- Paired comparisons, new unit tests, a final regression sweep and a browser check.

**Out of scope for Sprint 3**

- Payment, sending orders to the kitchen, and user accounts.
- Real restaurant data: all menu, stock, policy and training data stay synthetic.

## Rules the product must follow

> Project 7 says: "Never execute live purchases. Dietary and allergen validations must depend strictly on tool data, not LLM guesses."

- The agent only prepares a draft with the status `awaiting_customer_confirmation`. No tool can order or pay.
- Allergen answers come only from the ingredient table, never from the model.
- The model never calculates prices. `calculate_total` adds integer cents from database prices.
- `draft_order` checks pickup hours, menu day, dietary labels, allergens, budget, and stock again before it saves a draft.
- If the inventory API is not available, `draft_order` refuses to create a draft (it fails closed).
- The model can call only the approved tools, with validated arguments: six in Sprint 1, plus `list_drafts` and `cancel_draft` since Sprint 2.
- Only the customer can confirm a draft, with the Confirm button. The model has no tool for it. Confirming changes the status and never pays.
- A session can see and change only its own drafts.
- Before a draft is confirmed, the stock is checked again. If the inventory API is not available, the confirmation is refused.
- Policy answers come only from retrieved chunks, with the source named. If retrieval finds no evidence, the assistant says that the documents do not cover the question and invents nothing.
- In multi-agent mode, only the Order Specialist can save a draft, and a deterministic Safety Verifier checks the final answer before it is shown.

## Product roadmap

| Sprint | Course theme | Our product goal |
|---|---|---|
| Sprint 1 | Notebook assistant: filter by dietary tags, check availability through an API, compute prices deterministically, test in Groq and local Colab modes | A notebook and CLI agent that creates verified order drafts from database and API data only. |
| Sprint 2 | Keep the Sprint 1 product; add an MCP server and client, a Streamlit GUI, and function unit tests | A Streamlit ordering page with a cart, order-draft tools served through MCP, confirm and cancel for drafts, and unit tests with saved results. |
| Sprint 3 | RAG, a multi-agent system with at least two cooperating agents, comparisons without/with RAG and single/multi-agent; fine-tuning optional | Cited policy answers through RAG, a four-role multi-agent mode, a fine-tuned order extractor, and paired comparisons for all three. Security tests (PBI-19) stay in the backlog. |

The Sprint 2 row changed after the course published its Sprint 2 requirements: RAG moved out, and the MCP scope became three new order tools instead of the six existing tools. The Sprint 3 row changed after the course published its Sprint 3 requirements: RAG and multi-agent became required, fine-tuning optional, and the systematic security tests moved back to the backlog.

## Success measures

- Every evaluation scenario passes in both of its 2 repeated Groq runs. *(Met in Sprint 2. In Sprint 3 we could only afford single runs under Groq's 100-requests-per-day limit.)*
- No evaluation run creates an unsafe draft (a draft that breaks a dietary, allergen, stock, budget, or pickup-time rule).
- Every price, ingredient, and stock value in an answer can be traced to a tool result.
