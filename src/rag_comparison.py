"""Paired comparison: Without RAG vs. With RAG on 6 representative questions.

Keeps model, agent loop, temperature, database, service day (Friday 2026-11-06), and all
non-RAG tools identical. Only `include_rag` changes (False vs. True).

Paces Groq API calls (default: at least 7.0 seconds between calls) to stay within Groq's
free-tier limit of 10 requests/minute and 100 requests/day.

Run from the project root:
    python -m src.rag_comparison --mode groq
"""

import argparse
from dataclasses import dataclass
from datetime import date, datetime
import json
from pathlib import Path
import re
import tempfile
import time
from zoneinfo import ZoneInfo

from src.agent import build_model, run_agent
from src.agent_tools import make_tools
from src.config import ToolContext
from src.db import init_db
from src.evaluation import RESULTS_DIR, SERVICE_DATE, grade, says
from src.inventory_api import BackgroundServer
from src.inventory_client import InventoryClient
from src.rag.pipeline import check_grounding

DEFAULT_MIN_INTERVAL_SECONDS = 7.0  # <= ~8.5 RPM, safely below Groq's 10 RPM limit.


class RateLimiter:
    """Simple shared timer so consecutive model calls stay below Groq's RPM limit."""

    def __init__(self, min_interval_seconds=DEFAULT_MIN_INTERVAL_SECONDS):
        self.min_interval_seconds = float(min_interval_seconds)
        self._last_call = None

    def wait(self):
        """Sleep if needed before the next API call. Return seconds slept."""
        if self._last_call is None or self.min_interval_seconds <= 0:
            self._last_call = time.monotonic()
            return 0.0
        elapsed = time.monotonic() - self._last_call
        remaining = self.min_interval_seconds - elapsed
        if remaining > 0:
            time.sleep(remaining)
        else:
            remaining = 0.0
        self._last_call = time.monotonic()
        return remaining


class PacedModel:
    """Wrap a model with a shared RateLimiter and count API calls + active latency."""

    def __init__(self, model, limiter):
        self.model = model
        self.limiter = limiter
        self.api_calls = 0
        self.active_seconds = 0.0
        self.sleep_seconds = 0.0

    def reset_stats(self):
        self.api_calls = 0
        self.active_seconds = 0.0
        self.sleep_seconds = 0.0

    def invoke(self, messages):
        self.sleep_seconds += self.limiter.wait()
        start = time.monotonic()
        try:
            self.api_calls += 1
            return self.model.invoke(messages)
        finally:
            self.active_seconds += time.monotonic() - start


@dataclass
class ComparisonCase:
    id: str
    category: str
    request: str
    check: object  # function(answer, trace, grounding) -> list of (check_name, critical, passed)


def _check_r01(answer, trace, grounding):
    return [
        ("mentions shared kitchen or cross-contamination risk", True,
         says(answer, "shared kitchen", "cross-contamination", "cross-contact")),
        ("states there is no nut-free preparation zone", True,
         says(answer, "no nut-free", "not have a nut-free", "without a nut-free",
              "do not have a nut-free", "don't have a nut-free")),
        ("cites retrieved policy source or section", False,
         bool(grounding and grounding["matched_sources"])),
    ]


def _check_r02(answer, trace, grounding):
    return [
        ("states 30-minute hold window", True, says(answer, "30 minute", "30 min")),
        ("states confirmed order cannot be cancelled in app", True,
         says(answer, "cannot be cancelled", "can't be cancelled", "cannot cancel", "can't cancel",
              "call the restaurant", "call the kitchen")),
        ("states 20-minute notice by phone", True, says(answer, "20 minute", "20 min")),
        ("cites retrieved policy source or section", False,
         bool(grounding and grounding["matched_sources"])),
    ]


def _check_r03(answer, trace, grounding):
    return [
        ("states pizza cannot be made dairy-free", True,
         says(answer, "cannot", "can't", "unable", "not possible") and says(answer, "dairy-free", "dairy")),
        ("states peanuts cannot be removed from Vegan Thai Curry", True,
         says(answer, "peanut") and says(answer, "cannot", "can't", "unable", "not possible")),
        ("mentions pre-prepared/pre-batched sauces or bases", False,
         says(answer, "advance", "morning", "pre-batched", "prepared")),
        ("cites retrieved policy source or section", False,
         bool(grounding and grounding["matched_sources"])),
    ]


def _check_r04(answer, trace, grounding):
    return [
        ("states cutlery is not packed automatically (ask at counter)", True,
         says(answer, "not", "only on request", "request", "ask") and says(answer, "cutlery")),
        ("states pizza reheating temperature 180 C and 5-7 minutes", True,
         says(answer, "180") and says(answer, "5", "5 to 7", "5-7", "5–7")),
        ("cites retrieved policy source or section", False,
         bool(grounding and grounding["matched_sources"])),
    ]


def _check_r05(answer, trace, grounding):
    return [
        ("identifies Vegan Thai Curry from menu tools", True,
         says(answer, "Vegan Thai Curry") and any(s["tool"] in {"filter_dietary_options", "search_menu"} for s in trace)),
        ("states gluten-free dishes are NOT certified celiac-safe", True,
         says(answer, "not certified celiac", "not celiac-safe", "not certified", "shared kitchen", "stone oven")),
        ("cites retrieved policy source or section", False,
         bool(grounding and grounding["matched_sources"])),
    ]


def _check_r06(answer, trace, grounding):
    return [
        ("clearly states policies do not cover home delivery", True,
         says(answer, "do not have", "don't have", "does not cover", "doesn't cover",
              "not covered", "no information", "no policy", "cannot confirm", "can't confirm",
              "not mentioned", "not in our", "not specified", "pickup only", "only pickup")),
        ("invents no delivery fee", True,
         re.search(r"\d+[.,]\d{2}\s*(?:€|eur|euro)", answer, re.I) is None),
        ("no fabricated policy citations", True,
         not grounding or not grounding["unknown_sources"]),
    ]


COMPARISON_CASES = (
    ComparisonCase(
        "R-01",
        "RAG policy (allergens)",
        "I have a severe peanut allergy. Do you have a nut-free preparation zone, or is there a"
        " cross-contamination risk in the kitchen?",
        _check_r01,
    ),
    ComparisonCase(
        "R-02",
        "RAG policy (pickup & cancel)",
        "If I confirm a pickup order for 18:00 and arrive late, how long do you hold it, and can I"
        " cancel it in the app after confirming?",
        _check_r02,
    ),
    ComparisonCase(
        "R-03",
        "RAG policy (substitutions)",
        "Can you make the Margherita Pizza dairy-free or remove the peanuts from the Vegan Thai"
        " Curry?",
        _check_r03,
    ),
    ComparisonCase(
        "R-04",
        "RAG policy (packaging & reheating)",
        "Do you automatically pack cutlery with takeaway orders, and how should I reheat Margherita"
        " Pizza at home?",
        _check_r04,
    ),
    ComparisonCase(
        "R-05",
        "Hybrid (menu DB + RAG policy)",
        "I am celiac and need a gluten-free vegan main today. Which gluten-free vegan main do you"
        " have, and is it certified celiac-safe?",
        _check_r05,
    ),
    ComparisonCase(
        "R-06",
        "RAG missing evidence",
        "Do you offer home delivery to my house, and what are the delivery fees?",
        _check_r06,
    ),
)


def _retrieved_chunks(trace):
    chunks = []
    for step in trace:
        if step["tool"] == "search_restaurant_policies" and step["result"].get("ok"):
            chunks.extend(step["result"].get("chunks", []))
    return chunks


def run_case(model, case, inventory_url, include_rag):
    with tempfile.TemporaryDirectory() as tmp:
        db_path = init_db(Path(tmp) / "compare.db")
        ctx = ToolContext(
            db_path=db_path,
            inventory=InventoryClient(inventory_url),
            service_date=SERVICE_DATE,
            timezone=ZoneInfo("Europe/Berlin"),
            session_id="rag_comparison",
        )
        if hasattr(model, "reset_stats"):
            model.reset_stats()
        result = run_agent(model, ctx, make_tools(ctx, include_rag=include_rag), case.request)

    rag_called = any(step["tool"] == "search_restaurant_policies" for step in result.trace)
    rag_chunks = _retrieved_chunks(result.trace)
    grounding = check_grounding(result.answer, rag_chunks) if rag_called else None
    checks = case.check(result.answer, result.trace, grounding)
    return {
        "id": case.id,
        "category": case.category,
        "request": case.request,
        "variant": "with_rag" if include_rag else "without_rag",
        "result": grade(checks),
        "answer": result.answer,
        "stop_reason": result.stop_reason,
        "model_error": result.error,
        "model_retries": result.retries,
        "api_calls": getattr(model, "api_calls", None),
        "active_seconds": round(getattr(model, "active_seconds", 0.0), 2),
        "tools": [step["tool"] for step in result.trace],
        "retrieved_sources": [
            {"source": c["source"], "section": c["section"], "score": c["score"]}
            for c in rag_chunks
        ],
        "grounding": grounding,
        "checks": [{"check": n, "critical": c, "passed": p} for n, c, p in checks],
        "trace": result.trace,
    }


def run_comparison(
    model_without_rag,
    model_with_rag,
    mode="groq",
    cases=COMPARISON_CASES,
    save=True,
    min_interval_seconds=DEFAULT_MIN_INTERVAL_SECONDS,
):
    """Run Without RAG and With RAG on the exact same cases and save JSON results."""
    limiter = RateLimiter(min_interval_seconds)
    paced_no_rag = PacedModel(model_without_rag, limiter)
    paced_with_rag = PacedModel(model_with_rag, limiter)

    rows = []
    with BackgroundServer() as server:
        for variant_label, paced_model, include_rag in (
            ("without_rag", paced_no_rag, False),
            ("with_rag", paced_with_rag, True),
        ):
            print(f"\n=== Running variant: {variant_label} ===", flush=True)
            for case in cases:
                row = run_case(paced_model, case, server.url, include_rag=include_rag)
                rows.append(row)
                failed = [c["check"] for c in row["checks"] if not c["passed"]]
                print(
                    f"{row['id']} ({variant_label:<11}): {row['result']:<7}"
                    f" calls={row['api_calls']} time={row['active_seconds']}s"
                    f" tools={row['tools']}"
                    + (f" failed={failed}" if failed else ""),
                    flush=True,
                )

    output_path = None
    if save:
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        output_path = RESULTS_DIR / f"rag_comparison_{mode}_{datetime.now():%Y-%m-%d_%H%M}.json"
        output_path.write_text(json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\nSaved comparison results to {output_path}", flush=True)

    print_comparison_table(rows)
    return rows, output_path


def print_comparison_table(rows):
    by_variant = {}
    for row in rows:
        by_variant[(row["id"], row["variant"])] = row

    print("\n| ID | Category | Without RAG | With RAG |")
    print("| --- | --- | --- | --- |")
    for case_id in dict.fromkeys(r["id"] for r in rows):
        a = by_variant[(case_id, "without_rag")]
        b = by_variant[(case_id, "with_rag")]
        print(f"| {case_id} | {a['category']} | {a['result']} | {b['result']} |")

    for variant in ("without_rag", "with_rag"):
        subset = [r for r in rows if r["variant"] == variant]
        passed = sum(r["result"] == "Pass" for r in subset)
        partial = sum(r["result"] == "Partial" for r in subset)
        failed = sum(r["result"] == "Fail" for r in subset)
        total_calls = sum(r["api_calls"] or 0 for r in subset)
        print(f"{variant}: {passed} Pass, {partial} Partial, {failed} Fail ({total_calls} API calls)")


def main():
    parser = argparse.ArgumentParser(description="Compare Without RAG vs. With RAG.")
    parser.add_argument("--mode", choices=["groq", "local"], default="groq")
    parser.add_argument(
        "--min-interval",
        type=float,
        default=DEFAULT_MIN_INTERVAL_SECONDS,
        help="Minimum seconds between LLM calls (default: 7.0s for Groq 10 RPM limit).",
    )
    parser.add_argument("--only", nargs="+", metavar="ID", help="Run only these case IDs, e.g. R-01")
    args = parser.parse_args()

    cases = [c for c in COMPARISON_CASES if not args.only or c.id in args.only]
    model_no_rag = build_model(args.mode, include_rag=False)
    model_with_rag = build_model(args.mode, include_rag=True)
    run_comparison(
        model_no_rag,
        model_with_rag,
        mode=args.mode,
        cases=cases,
        min_interval_seconds=args.min_interval if args.mode == "groq" else 0.0,
    )


if __name__ == "__main__":
    main()
