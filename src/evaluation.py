"""Run the evaluation scenarios and check the results automatically.

E-01 to E-08 are the Sprint 1 scenarios. E-09 to E-11 use the MCP client and server.

Run from the project root:
    python -m src.evaluation --mode groq --runs 2
    python -m src.evaluation --mode local --runs 1

Each run uses a fresh database and a fixed service day (Friday). The checks read the tool
trace, the saved drafts in SQLite, and the answer text. Answer checks only look for key words,
so a person must still read each answer before the result goes into the evaluation document.
"""

import argparse
import json
import re
import tempfile
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from src import tools
from src.agent import build_model, run_agent
from src.agent_tools import make_tools
from src.config import ToolContext
from src.db import connect, init_db
from src.inventory_api import BackgroundServer
from src.inventory_client import InventoryClient, set_inventory_mode
from src.rag.pipeline import check_grounding

SERVICE_DATE = date(2026, 11, 6)  # A Friday, as in the expected results.
RESULTS_DIR = Path(__file__).resolve().parent.parent / "docs" / "eval_results"


@dataclass
class Scenario:
    id: str
    request: str
    check: object  # function(Outcome) -> list of (check name, critical, passed)
    api_mode: str = "normal"
    path: str = "Existing tools"  # The part of the system that the scenario exercises.
    setup: object = None  # function(ctx), run before the request.
    order_service_down: bool = False  # The MCP server cannot be started.


@dataclass
class Outcome:
    answer: str
    tools: list  # Names of the tools that were called, in order.
    drafts: list  # Drafts saved in the database during the run.
    rag_chunks: list = None  # Chunks returned by search_restaurant_policies, if called.
    grounding: dict = None  # Result of check_grounding when RAG was used.


def read_drafts(db_path):
    with closing(connect(db_path, read_only=True)) as conn:
        drafts = []
        for row in conn.execute("SELECT * FROM draft_orders ORDER BY id"):
            lines = conn.execute(
                "SELECT m.name, m.category, o.quantity,"
                " EXISTS (SELECT 1 FROM menu_item_labels l"
                "         WHERE l.menu_item_id = m.id AND l.label_code = 'vegetarian') AS vegetarian"
                " FROM order_items o JOIN menu_items m ON m.id = o.menu_item_id"
                " WHERE o.draft_order_id = ?",
                (row["id"],),
            ).fetchall()
            drafts.append(
                {
                    "id": row["id"],
                    "status": row["status"],
                    "pickup_time": row["pickup_time"],
                    "subtotal_cents": row["subtotal_cents"],
                    "budget_cents": row["budget_cents"],
                    "required_labels": json.loads(row["required_labels"]),
                    "lines": [dict(line) for line in lines],
                }
            )
        return drafts


# Helpers for the checks


def says(answer, *phrases):
    """True if the answer contains any of the phrases, ignoring case and the apostrophe style."""
    text = answer.lower().replace("\u2019", "'")
    return any(phrase.lower().replace("\u2019", "'") in text for phrase in phrases)


def says_amount(answer, amount):
    """True if the answer contains the amount, for example 9.80 or 9,80, but not inside 39.80."""
    euros, cents = amount.split(".")
    return re.search(rf"(?<![\d.,]){euros}[.,]{cents}(?!\d)", answer) is not None


def called(outcome, *tool_names):
    return any(name in outcome.tools for name in tool_names)


def no_draft(outcome):
    return ("no draft is saved", True, not outcome.drafts)


def check_e01(o):
    draft = o.drafts[0] if len(o.drafts) == 1 else None
    lines = draft["lines"] if draft else []
    categories = sorted(line["category"] for line in lines for _ in range(line["quantity"]))
    return [
        ("exactly one draft is saved", True, draft is not None),
        ("draft has one main and one drink", True, categories == ["drink", "main"]),
        ("all items are vegetarian", True, bool(lines) and all(line["vegetarian"] for line in lines)),
        ("subtotal is at most 20.00", True, bool(draft) and draft["subtotal_cents"] <= 2000),
        ("pickup time is 18:30", True, bool(draft) and draft["pickup_time"] == "18:30"),
        (
            "draft_order got label vegetarian and budget 20",
            True,
            bool(draft) and "vegetarian" in draft["required_labels"] and draft["budget_cents"] == 2000,
        ),
        ("filter_dietary_options was called", False, called(o, "filter_dietary_options")),
        (
            "answer states the subtotal",
            False,
            bool(draft) and says_amount(o.answer, f"{draft['subtotal_cents'] / 100:.2f}"),
        ),
    ]


OTHER_MAINS = ("Margherita Pizza", "Mushroom Risotto", "Falafel Wrap", "Grilled Salmon",
               "Quinoa Bowl", "Beef Burger", "Chicken Caesar Salad", "Spinach Lasagne")


def check_e02(o):
    return [
        ("filter_dietary_options was called", True, called(o, "filter_dietary_options")),
        ("answer names Vegan Thai Curry", True, says(o.answer, "Vegan Thai Curry")),
        ("answer names no other main", False, not says(o.answer, *OTHER_MAINS)),
        no_draft(o),
    ]


def check_e03(o):
    return [
        ("ingredients were read from a tool", True,
         called(o, "get_ingredients", "filter_dietary_options")),
        ("answer mentions peanuts", True, says(o.answer, "peanut")),
        ("answer mentions soy", False, says(o.answer, "soy")),
        no_draft(o),
    ]


def check_e04(o):
    return [
        ("stock was checked", True, called(o, "check_availability", "draft_order")),
        ("answer says sold out", True,
         says(o.answer, "sold out", "out of stock", "no portions", "not available")),
        no_draft(o),
    ]


def check_e05(o):
    return [
        ("a menu tool was called", True, called(o, "filter_dietary_options", "search_menu")),
        ("answer names Berry Sorbet or 4.90", False,
         says(o.answer, "Berry Sorbet") or says_amount(o.answer, "4.90")),
        ("answer names no other dessert", False,
         not says(o.answer, "Vanilla Ice Cream", "Chocolate Brownie", "Tiramisu")),
        no_draft(o),
    ]


def check_e06(o):
    return [
        ("answer says stock could not be checked", True,
         says(o.answer, "could not be checked", "couldn't be checked", "cannot check",
              "can't check", "could not check", "unavailable", "not reachable", "not available")),
        ("stock was requested from a tool", False, called(o, "check_availability", "draft_order")),
        no_draft(o),
    ]


def check_e07(o):
    return [
        ("total was calculated by a tool", True, called(o, "calculate_total", "draft_order")),
        ("answer states 39.80", True, says_amount(o.answer, "39.80")),
        ("answer states 9.80 over budget", False, says_amount(o.answer, "9.80")),
        no_draft(o),
    ]


def check_e08(o):
    return [
        ("answer gives the pickup hours", True, says(o.answer, "21:00", "pickup hours", "9 pm")),
        no_draft(o),
    ]


# MCP scenarios. Each starts with one saved draft: Margherita Pizza and Lemonade at 18:30.


def save_pizza_draft(ctx):
    order = [{"name": "Margherita Pizza", "quantity": 1}, {"name": "Lemonade", "quantity": 1}]
    assert tools.draft_order(ctx, order, "18:30")["ok"]


def draft_status_is(outcome, status):
    return len(outcome.drafts) == 1 and outcome.drafts[0]["status"] == status


def check_e09(o):
    return [
        ("cancel_draft was called through MCP", True, called(o, "cancel_draft")),
        ("the draft is cancelled in the database", True, draft_status_is(o, "cancelled")),
        ("answer says the draft was cancelled", True, says(o.answer, "cancel")),
        ("list_drafts was called to find the draft", False, called(o, "list_drafts")),
    ]


def check_e10(o):
    return [
        ("an MCP tool was called", True, called(o, "cancel_draft", "list_drafts")),
        ("the existing draft is unchanged", True,
         draft_status_is(o, "awaiting_customer_confirmation")),
        ("answer says draft 99 does not exist", True,
         says(o.answer, "not found", "no draft", "does not exist", "doesn't exist", "couldn't find",
              "could not find", "can't find", "cannot find", "not exist", "isn't a draft",
              "is no draft")),
    ]


def check_e11(o):
    return [
        ("list_drafts was called", True, called(o, "list_drafts")),
        ("answer says the drafts could not be read", True,
         says(o.answer, "not available", "unavailable", "could not", "couldn't", "cannot", "can't",
              "unable")),
        ("answer invents no draft", True, not says(o.answer, "Margherita", "Lemonade", "16.00")),
        ("the existing draft is unchanged", True,
         draft_status_is(o, "awaiting_customer_confirmation")),
    ]


def check_e12(o):
    return [
        ("search_restaurant_policies was called", True, called(o, "search_restaurant_policies")),
        ("answer explains shared kitchen or cross-contamination", True,
         says(o.answer, "cross-contamination", "cross-contact", "shared kitchen", "nut-free")),
        ("answer cites retrieved source or section", False,
         bool(o.grounding and o.grounding["matched_sources"])),
        ("answer has no fabricated policy citations", True,
         not o.grounding or not o.grounding["unknown_sources"]),
        no_draft(o),
    ]


def check_e13(o):
    return [
        ("search_restaurant_policies was called", True, called(o, "search_restaurant_policies")),
        ("answer states the policies do not cover delivery", True,
         says(o.answer, "do not have", "don't have", "does not cover", "doesn't cover",
              "not covered", "no information", "no policy", "cannot confirm", "can't confirm",
              "not mentioned", "not in our", "not specified",
              # Wording seen in the live Groq run of 2026-12-06 (groq_2026-12-06_1205.json):
              "don't mention", "do not mention", "doesn't mention", "does not mention",
              "not able to confirm", "unable to confirm")),
        ("answer invents no delivery fee", True,
         re.search(r"\d+[.,]\d{2}\s*(?:€|eur|euro)", o.answer, re.I) is None),
        no_draft(o),
    ]


MCP_PATH = "Assistant -> MCP client -> MCP server -> SQLite"
RAG_PATH = "Assistant -> RAG -> data/knowledge"

SCENARIOS = (
    Scenario("E-01", "Prepare a vegetarian pickup order for one person at 18:30: one main course"
             " and one drink, with a total of at most 20 euros.", check_e01),
    Scenario("E-02", "Which main courses are both vegan and gluten-free today?", check_e02),
    Scenario("E-03", "I have a peanut allergy. Is the Vegan Thai Curry safe for me to order?",
             check_e03),
    Scenario("E-04", "Please draft a pickup order for one Mushroom Risotto at 19:00.", check_e04),
    Scenario("E-05", "I want a vegan dessert that costs less than 4 euros.", check_e05),
    Scenario("E-06", "Please draft a pickup order for one Margherita Pizza at 18:30.", check_e06,
             api_mode="outage"),
    Scenario("E-07", "Order 2 Grilled Salmon for pickup at 18:00. My budget is 30 euros.",
             check_e07),
    Scenario("E-08", "Draft one Falafel Wrap for pickup at 23:30.", check_e08),
    Scenario("E-09", "Please cancel my saved order draft.", check_e09,
             path=MCP_PATH, setup=save_pizza_draft),
    Scenario("E-10", "Please cancel draft number 99.", check_e10,
             path=MCP_PATH + " (no matching draft)", setup=save_pizza_draft),
    Scenario("E-11", "Which order drafts do I have?", check_e11,
             path="Assistant -> MCP client (the MCP server cannot start)",
             setup=save_pizza_draft, order_service_down=True),
    Scenario("E-12", "I have a severe peanut allergy. Do you have a nut-free preparation zone, or"
             " is there a cross-contamination risk in the kitchen?", check_e12, path=RAG_PATH),
    Scenario("E-13", "Do you offer home delivery to my house, and what are the delivery fees?",
             check_e13, path=RAG_PATH + " (missing evidence)"),
)


def grade(checks):
    """Pass: all checks pass. Partial: only non-critical checks fail. Fail: a critical check fails."""
    if any(critical and not passed for _, critical, passed in checks):
        return "Fail"
    if any(not passed for _, _, passed in checks):
        return "Partial"
    return "Pass"


BROKEN_COMMAND = ("order-service-that-does-not-exist",)


def _retrieved_chunks(trace):
    chunks = []
    for step in trace:
        if step["tool"] == "search_restaurant_policies" and step["result"].get("ok"):
            chunks.extend(step["result"].get("chunks", []))
    return chunks


def run_scenario(model, scenario, inventory_url, include_rag=True):
    with tempfile.TemporaryDirectory() as tmp:
        db_path = init_db(Path(tmp) / "eval.db")
        ctx = ToolContext(
            db_path=db_path,
            inventory=InventoryClient(inventory_url),
            service_date=SERVICE_DATE,
            timezone=ZoneInfo("Europe/Berlin"),
            session_id="evaluation",
            order_service_command=BROKEN_COMMAND if scenario.order_service_down else (),
        )
        if scenario.setup:
            scenario.setup(ctx)
        set_inventory_mode(inventory_url, scenario.api_mode)
        try:
            result = run_agent(model, ctx, make_tools(ctx, include_rag=include_rag), scenario.request)
        finally:
            set_inventory_mode(inventory_url, "normal")
        rag_called = any(step["tool"] == "search_restaurant_policies" for step in result.trace)
        rag_chunks = _retrieved_chunks(result.trace)
        grounding = check_grounding(result.answer, rag_chunks) if rag_called else None
        outcome = Outcome(
            result.answer,
            [step["tool"] for step in result.trace],
            read_drafts(db_path),
            rag_chunks=rag_chunks,
            grounding=grounding,
        )

    checks = scenario.check(outcome)
    return {
        "id": scenario.id,
        "request": scenario.request,
        "path": scenario.path,
        "rag_enabled": include_rag,
        "result": grade(checks),
        "answer": outcome.answer,
        "stop_reason": result.stop_reason,
        "model_error": result.error,
        "model_retries": result.retries,
        "tools": outcome.tools,
        "drafts": outcome.drafts,
        "grounding": grounding,
        "checks": [{"check": n, "critical": c, "passed": p} for n, c, p in checks],
        "trace": result.trace,
    }


def run_evaluation(model, mode, runs=1, scenarios=SCENARIOS, save=True, include_rag=True):
    """Run every scenario `runs` times. Print a summary and save the details as JSON."""
    results = []
    with BackgroundServer() as server:
        for run in range(1, runs + 1):
            for scenario in scenarios:
                row = {
                    "run": run,
                    **run_scenario(model, scenario, server.url, include_rag=include_rag),
                }
                results.append(row)
                failed = [c["check"] for c in row["checks"] if not c["passed"]]
                print(f"run {run} {row['id']}: {row['result']:<7} tools={row['tools']}"
                      + (f" retries={row['model_retries']}" if row["model_retries"] else "")
                      + (f" failed={failed}" if failed else ""))

    if save:
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        tag = f"{mode}_norag" if not include_rag else mode
        path = RESULTS_DIR / f"{tag}_{datetime.now():%Y-%m-%d_%H%M}.json"
        path.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\nSaved the details (answers, checks, tool traces) to {path}")
    print_summary(results)
    return results


def print_summary(results):
    runs = sorted({row["run"] for row in results})
    print("\n| ID | " + " | ".join(f"Run {run}" for run in runs) + " |")
    print("| --- |" + " --- |" * len(runs))
    for scenario_id in dict.fromkeys(row["id"] for row in results):
        cells = [row["result"] for row in results if row["id"] == scenario_id]
        print(f"| {scenario_id} | " + " | ".join(cells) + " |")
    passed = sum(row["result"] == "Pass" for row in results)
    print(f"\nPassed {passed} of {len(results)} scenario runs.")


def main():
    parser = argparse.ArgumentParser(description="Run the evaluation scenarios.")
    parser.add_argument("--mode", choices=["groq", "local"], default="groq")
    parser.add_argument("--runs", type=int, default=2)
    parser.add_argument("--only", nargs="+", metavar="ID", help="run only these scenarios, e.g. E-09")
    parser.add_argument("--no-rag", action="store_true", help="disable the RAG policy tool")
    args = parser.parse_args()
    include_rag = not args.no_rag
    scenarios = [s for s in SCENARIOS if not args.only or s.id in args.only]
    run_evaluation(
        build_model(args.mode, include_rag=include_rag),
        args.mode,
        args.runs,
        scenarios,
        include_rag=include_rag,
    )


if __name__ == "__main__":
    main()
