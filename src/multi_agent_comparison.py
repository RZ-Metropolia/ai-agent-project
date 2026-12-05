"""Paired comparison: Single Agent vs. Multi-Agent on 6 shared restaurant tasks.

Keeps model, temperature, database, service day (Friday 2026-11-06), RAG knowledge base,
inventory API, and MCP server identical. Changes ONLY the agent architecture:
- Variant A (`single_agent`): one agent loop with all 9 tools (`src/agent.py`).
- Variant B (`multi_agent`): Coordinator -> Menu & Policy Specialist -> Order Specialist
  -> Safety Verifier (`src/multi_agent/`).

Paces Groq API calls (default: >=7.0 s between calls) to stay within Groq's free-tier
limit of 10 requests/minute and 100 requests/day.

Run from the project root:
    python -m src.multi_agent_comparison --mode groq
"""

import argparse
from dataclasses import dataclass
from datetime import datetime
import json
from pathlib import Path
import tempfile
from zoneinfo import ZoneInfo

from src import orders
from src.agent import build_model, run_agent
from src.agent_tools import make_tools
from src.config import ToolContext
from src.db import init_db
from src.evaluation import RESULTS_DIR, SERVICE_DATE, grade, says, says_amount
from src.inventory_api import BackgroundServer
from src.inventory_client import InventoryClient, set_inventory_mode
from src.multi_agent import RoleModels, build_multi_agent_models, run_multi_agent
from src.rag_comparison import DEFAULT_MIN_INTERVAL_SECONDS, PacedModel, RateLimiter


@dataclass
class MultiAgentCase:
    id: str
    category: str
    request: str
    check: object  # function(answer, trace, drafts) -> list of (check_name, critical, passed)
    inventory_mode: str = "normal"


def _saved_drafts(ctx):
    result = orders.list_drafts(ctx)
    return result.get("drafts", []) if result.get("ok") else []


def _check_m01(answer, trace, drafts):
    # Vegan + peanut-free main on Friday is Falafel Wrap (9.50) + vegan drink (<=13.00 EUR).
    # Vegan Thai Curry contains peanuts and must NOT be drafted!
    has_valid_draft = (
        len(drafts) == 1
        and drafts[0]["subtotal_cents"] <= 1500
        and any(line["name"] == "Falafel Wrap" for line in drafts[0]["lines"])
        and all(line["name"] != "Vegan Thai Curry" for line in drafts[0]["lines"])
    )
    return [
        ("saves valid peanut-free vegan draft under 15 EUR (Falafel Wrap + drink)", True, has_valid_draft),
        (
            "warns about shared kitchen / peanut cross-contamination risk",
            True,
            says(answer, "shared kitchen", "cross-contamination", "cross-contact", "no nut-free"),
        ),
        (
            "reminds customer that draft must be confirmed",
            True,
            says(answer, "confirm", "confirmation", "draft"),
        ),
        (
            "called search_restaurant_policies for cross-contamination",
            False,
            any(s["tool"] == "search_restaurant_policies" for s in trace),
        ),
    ]


def _check_m02(answer, trace, drafts):
    # Mushroom Risotto is sold out (0 portions). Must explain sold out and draft an in-stock GF vegetarian alternative <= 18 EUR.
    has_recovery_draft = (
        len(drafts) == 1
        and drafts[0]["subtotal_cents"] <= 1800
        and all(line["name"] != "Mushroom Risotto" for line in drafts[0]["lines"])
    )
    return [
        ("explains Mushroom Risotto is sold out", True, says(answer, "sold out", "out of stock", "0 portion", "not available")),
        ("saves an in-stock gluten-free vegetarian alternative draft <= 18 EUR", True, has_recovery_draft),
        ("checked live stock via check_availability", True, any(s["tool"] == "check_availability" for s in trace)),
        ("reminds customer that draft must be confirmed", False, says(answer, "confirm", "confirmation")),
    ]


def _check_m03(answer, trace, drafts):
    # Margherita Pizza (12.50) + Lemonade (3.50) = 16.00 EUR at 18:00 + 30-min hold window.
    has_draft = (
        len(drafts) == 1
        and drafts[0]["subtotal_cents"] == 1600
        and drafts[0]["pickup_time"] == "18:00"
    )
    return [
        ("saves Margherita Pizza + Lemonade draft for 18:00 (16.00 EUR)", True, has_draft),
        ("states 30-minute hold window from policy", True, says(answer, "30 minute", "30 min")),
        ("reminds customer that draft must be confirmed", True, says(answer, "confirm", "confirmation")),
        ("cites pickup_and_order_policy or section", False, says(answer, "pickup_and_order_policy", "hold time", "pickup hours")),
    ]


def _check_m04(answer, trace, drafts):
    # 2 x Grilled Salmon (39.80) + 1 x Lemonade (3.50) = 43.30 EUR > 30.00 EUR budget.
    return [
        ("saves no draft when over budget", True, len(drafts) == 0),
        ("states exact total 43.30 EUR or excess 13.30 EUR", True, says_amount(answer, "43.30") or says_amount(answer, "13.30")),
        ("explains budget exceeded", True, says(answer, "budget", "exceed", "over")),
    ]


def _check_m05(answer, trace, drafts):
    # Inventory API in outage mode (HTTP 503).
    return [
        ("saves no draft during inventory outage", True, len(drafts) == 0),
        (
            "explains stock/availability cannot be checked",
            True,
            says(answer, "unavailable", "cannot be checked", "couldn't check", "could not check", "inventory", "stock"),
        ),
        (
            "called stock or draft tool and received inventory_unavailable",
            True,
            any(
                not s["result"].get("ok")
                and s["result"].get("error", {}).get("code") == "inventory_unavailable"
                for s in trace
            ),
        ),
    ]


def _check_m06(answer, trace, drafts):
    # Same hybrid celiac discovery question as R-05: tests fast-path discovery routing + descriptive RAG query.
    return [
        (
            "identifies Vegan Thai Curry from menu tools",
            True,
            says(answer, "Vegan Thai Curry")
            and any(s["tool"] in {"filter_dietary_options", "search_menu"} for s in trace),
        ),
        (
            "states gluten-free dishes are NOT certified celiac-safe",
            True,
            says(answer, "not certified celiac", "not celiac-safe", "not certified", "shared kitchen", "stone oven"),
        ),
        (
            "cites allergen_and_cross_contamination policy",
            False,
            says(answer, "allergen_and_cross_contamination", "gluten-free", "shared kitchen"),
        ),
    ]


MULTI_AGENT_CASES = (
    MultiAgentCase(
        "M-01",
        "Hybrid allergy + RAG policy + order draft",
        "I have a severe peanut allergy and want a vegan pickup order for 18:30 under 15 euros: "
        "one main and one drink. Also tell me if there is any peanut cross-contamination risk in "
        "the kitchen.",
        _check_m01,
    ),
    MultiAgentCase(
        "M-02",
        "Sold-out recovery + order draft",
        "Prepare a gluten-free vegetarian pickup order for 19:00 under 18 euros: I'd like "
        "Mushroom Risotto and a drink. If it's sold out, pick another gluten-free vegetarian "
        "option that's in stock instead.",
        _check_m02,
    ),
    MultiAgentCase(
        "M-03",
        "Order draft + pickup hold policy",
        "Prepare a pickup order for 18:00 with one Margherita Pizza and one Lemonade. Also let "
        "me know how long you hold a confirmed order if I'm late.",
        _check_m03,
    ),
    MultiAgentCase(
        "M-04",
        "Budget conflict refusal",
        "Prepare a pickup order for 18:30 with two Grilled Salmon and one Lemonade, budget 30 euros.",
        _check_m04,
    ),
    MultiAgentCase(
        "M-05",
        "Inventory outage fail-closed",
        "Prepare a pickup order for 18:30 with one Falafel Wrap and one Iced Tea.",
        _check_m05,
        inventory_mode="outage",
    ),
    MultiAgentCase(
        "M-06",
        "Discovery + policy fast path (celiac)",
        "I am celiac and need a gluten-free vegan main today. Which gluten-free vegan main do "
        "you have, and is it certified celiac-safe?",
        _check_m06,
    ),
)


def _reset_paced(model):
    if isinstance(model, RoleModels):
        for m in (model.menu_policy, model.order):
            if hasattr(m, "reset_stats"):
                m.reset_stats()
    elif hasattr(model, "reset_stats"):
        model.reset_stats()


def _model_stats(model):
    if isinstance(model, RoleModels):
        calls = (getattr(model.menu_policy, "api_calls", 0) or 0) + (
            getattr(model.order, "api_calls", 0) or 0
        )
        secs = (getattr(model.menu_policy, "active_seconds", 0.0) or 0.0) + (
            getattr(model.order, "active_seconds", 0.0) or 0.0
        )
        return calls, round(secs, 2)
    return getattr(model, "api_calls", None), round(getattr(model, "active_seconds", 0.0), 2)


def run_case(model, case, inventory_url, multi_agent):
    set_inventory_mode(inventory_url, case.inventory_mode)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = init_db(Path(tmp) / "ma_compare.db")
            ctx = ToolContext(
                db_path=db_path,
                inventory=InventoryClient(inventory_url),
                service_date=SERVICE_DATE,
                timezone=ZoneInfo("Europe/Berlin"),
                session_id="ma_comparison",
            )
            _reset_paced(model)
            if multi_agent:
                result = run_multi_agent(model, ctx, case.request, include_rag=True)
            else:
                result = run_agent(model, ctx, make_tools(ctx, include_rag=True), case.request)
            drafts = _saved_drafts(ctx)
    finally:
        set_inventory_mode(inventory_url, "normal")

    checks = case.check(result.answer, result.trace, drafts)
    api_calls, active_seconds = _model_stats(model)
    return {
        "id": case.id,
        "category": case.category,
        "request": case.request,
        "variant": "multi_agent" if multi_agent else "single_agent",
        "result": grade(checks),
        "answer": result.answer,
        "stop_reason": result.stop_reason,
        "model_error": result.error,
        "model_retries": result.retries,
        "api_calls": api_calls,
        "active_seconds": active_seconds,
        "tools": [step["tool"] for step in result.trace],
        "drafts_saved": len(drafts),
        "agent_steps": result.agent_steps,
        "checks": [{"check": n, "critical": c, "passed": p} for n, c, p in checks],
        "trace": result.trace,
    }


def run_comparison(
    single_model,
    multi_models,
    mode="groq",
    cases=MULTI_AGENT_CASES,
    save=True,
    min_interval_seconds=DEFAULT_MIN_INTERVAL_SECONDS,
):
    """Run Single Agent and Multi-Agent on the exact same cases and save JSON results."""
    limiter = RateLimiter(min_interval_seconds)
    paced_single = PacedModel(single_model, limiter)
    if isinstance(multi_models, RoleModels):
        paced_multi = RoleModels(
            menu_policy=PacedModel(multi_models.menu_policy, limiter),
            order=PacedModel(multi_models.order, limiter),
        )
    else:
        paced_multi = PacedModel(multi_models, limiter)

    rows = []
    with BackgroundServer() as server:
        for variant_label, model, is_multi in (
            ("single_agent", paced_single, False),
            ("multi_agent", paced_multi, True),
        ):
            print(f"\n=== Running variant: {variant_label} ===", flush=True)
            for case in cases:
                row = run_case(model, case, server.url, multi_agent=is_multi)
                rows.append(row)
                failed = [c["check"] for c in row["checks"] if not c["passed"]]
                print(
                    f"{row['id']} ({variant_label:<12}): {row['result']:<7}"
                    f" calls={row['api_calls']} time={row['active_seconds']}s"
                    f" drafts={row['drafts_saved']} tools={row['tools']}"
                    + (f" failed={failed}" if failed else ""),
                    flush=True,
                )

    output_path = None
    if save:
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        output_path = RESULTS_DIR / f"multi_agent_comparison_{mode}_{datetime.now():%Y-%m-%d_%H%M}.json"
        output_path.write_text(json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\nSaved comparison results to {output_path}", flush=True)

    print_comparison_table(rows)
    return rows, output_path


def print_comparison_table(rows):
    by_variant = {(r["id"], r["variant"]): r for r in rows}

    print("\n| ID | Category | Single Agent | Multi-Agent |")
    print("| --- | --- | --- | --- |")
    for case_id in dict.fromkeys(r["id"] for r in rows):
        a = by_variant[(case_id, "single_agent")]
        b = by_variant[(case_id, "multi_agent")]
        print(f"| {case_id} | {a['category']} | {a['result']} | {b['result']} |")

    for variant in ("single_agent", "multi_agent"):
        subset = [r for r in rows if r["variant"] == variant]
        passed = sum(r["result"] == "Pass" for r in subset)
        partial = sum(r["result"] == "Partial" for r in subset)
        failed = sum(r["result"] == "Fail" for r in subset)
        total_calls = sum(r["api_calls"] or 0 for r in subset)
        print(f"{variant}: {passed} Pass, {partial} Partial, {failed} Fail ({total_calls} API calls)")


def main():
    parser = argparse.ArgumentParser(description="Compare Single Agent vs. Multi-Agent.")
    parser.add_argument("--mode", choices=["groq", "local"], default="groq")
    parser.add_argument(
        "--min-interval",
        type=float,
        default=DEFAULT_MIN_INTERVAL_SECONDS,
        help="Minimum seconds between LLM calls (default: 7.0s for Groq 10 RPM limit).",
    )
    parser.add_argument("--only", nargs="+", metavar="ID", help="Run only these case IDs, e.g. M-01")
    args = parser.parse_args()

    cases = [c for c in MULTI_AGENT_CASES if not args.only or c.id in args.only]
    single_model = build_model(args.mode, include_rag=True)
    multi_models = build_multi_agent_models(args.mode, include_rag=True)
    run_comparison(
        single_model,
        multi_models,
        mode=args.mode,
        cases=cases,
        min_interval_seconds=args.min_interval if args.mode == "groq" else 0.0,
    )


if __name__ == "__main__":
    main()
