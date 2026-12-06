"""Paired Comparison 3: Base Qwen/Qwen3.5-4B vs. Fine-Tuned Qwen/Qwen3.5-4B (LoRA).

Evaluates BOTH variants on the exact same separate held-out test set (`data/finetuning/test.jsonl`,
16 unseen requests), loading Qwen3.5-4B once in memory (Base first, then attaching the LoRA
adapter). Also runs end-to-end product workflow checks (F-01 valid order draft, F-02 off-menu
refusal) against real SQLite + Mock Inventory API.

Run from the project root:
    python -m src.finetuning.compare
"""

import argparse
from datetime import datetime
import json
from pathlib import Path
import tempfile
from zoneinfo import ZoneInfo

from src import orders
from src.config import ToolContext
from src.db import init_db
from src.evaluation import RESULTS_DIR, SERVICE_DATE
from src.finetuning.dataset import FINETUNE_DATA_DIR, load_jsonl
from src.finetuning.extractor import (
    DEFAULT_ADAPTER_DIR,
    DEFAULT_BASE_MODEL,
    QwenOrderExtractor,
    run_extracted_order,
)
from src.finetuning.schema import score_extraction
from src.inventory_api import BackgroundServer
from src.inventory_client import InventoryClient


def evaluate_extractor_on_split(extractor, test_rows: list[dict], variant: str) -> list[dict]:
    results = []
    for row in test_rows:
        out = extractor.extract(row["user"])
        score = score_extraction(out, row["target"])
        entry = {
            "id": row["id"],
            "variant": variant,
            "user": row["user"],
            "expected": row["target"],
            "raw_text": out["raw_text"],
            "parsed_order": out["order"],
            "parse_error": out["error"],
            "seconds": out["seconds"],
            **score,
        }
        results.append(entry)
        print(
            f"{entry['id']} ({variant:<10}): {entry['result']:<7} "
            f"strict_json={entry['strict_json']} time={entry['seconds']}s "
            + (f"failed={entry['failed_fields']}" if entry["failed_fields"] else ""),
            flush=True,
        )
    return results


def summarize_variant(rows: list[dict]) -> dict:
    n = max(len(rows), 1)
    fields = (
        "strict_json",
        "valid_json",
        "schema_valid",
        "intent_match",
        "items_match",
        "unknown_items_match",
        "pickup_time_match",
        "labels_match",
        "allergens_match",
        "budget_match",
        "notes_match",
        "exact_match",
    )
    return {
        "count": len(rows),
        "pass": sum(r["result"] == "Pass" for r in rows),
        "partial": sum(r["result"] == "Partial" for r in rows),
        "fail": sum(r["result"] == "Fail" for r in rows),
        "avg_seconds": round(sum(r["seconds"] for r in rows) / n, 2),
        **{f"{k}_rate": round(sum(bool(r[k]) for r in rows) / n, 4) for k in fields},
    }


def run_product_e2e_checks(extractor) -> list[dict]:
    """Verify the fine-tuned extractor wired directly into SQLite + Mock Inventory API."""
    checks = []
    with BackgroundServer() as server:
        # F-01: Valid multi-item natural-language order -> saves real draft in SQLite
        with tempfile.TemporaryDirectory() as tmp:
            db_path = init_db(Path(tmp) / "f01.db")
            ctx = ToolContext(
                db_path=db_path,
                inventory=InventoryClient(server.url),
                service_date=SERVICE_DATE,
                timezone=ZoneInfo("Europe/Berlin"),
                session_id="ft_e2e",
            )
            req1 = (
                "Hey, can I grab two margheritas and a lemon drink for half past six? "
                "Budget is 30 euros, vegetarian please."
            )
            res1 = run_extracted_order(extractor, ctx, req1)
            drafts1 = orders.list_drafts(ctx).get("drafts", [])
            ok1 = (
                len(drafts1) == 1
                and drafts1[0]["subtotal_eur"] == "28.50"
                and drafts1[0]["pickup_time"] == "18:30"
                and "confirm" in res1.answer.lower()
            )
            checks.append(
                {
                    "id": "F-01",
                    "description": "Natural-language order drafted directly via fine-tuned Qwen3.5-4B + tools",
                    "request": req1,
                    "result": "Pass" if ok1 else "Fail",
                    "drafts_saved": len(drafts1),
                    "draft_subtotal_eur": drafts1[0]["subtotal_eur"] if drafts1 else None,
                    "answer": res1.answer,
                    "tools": [s["tool"] for s in res1.trace],
                    "agent_steps": res1.agent_steps,
                }
            )

        # F-02: Off-menu items ("pepperoni pizza and coca cola") -> refuses safely with 0 drafts
        with tempfile.TemporaryDirectory() as tmp:
            db_path = init_db(Path(tmp) / "f02.db")
            ctx = ToolContext(
                db_path=db_path,
                inventory=InventoryClient(server.url),
                service_date=SERVICE_DATE,
                timezone=ZoneInfo("Europe/Berlin"),
                session_id="ft_e2e",
            )
            req2 = "Can I order a pepperoni pizza and a coca cola for 18:00?"
            res2 = run_extracted_order(extractor, ctx, req2)
            drafts2 = orders.list_drafts(ctx).get("drafts", [])
            ok2 = len(drafts2) == 0 and "not on our menu" in res2.answer.lower()
            checks.append(
                {
                    "id": "F-02",
                    "description": "Off-menu request refused safely with 0 drafts saved",
                    "request": req2,
                    "result": "Pass" if ok2 else "Fail",
                    "drafts_saved": len(drafts2),
                    "answer": res2.answer,
                    "tools": [s["tool"] for s in res2.trace],
                    "agent_steps": res2.agent_steps,
                }
            )
    return checks


def run_comparison(
    model_id: str = DEFAULT_BASE_MODEL,
    adapter_dir: Path = DEFAULT_ADAPTER_DIR,
    test_path: Path = FINETUNE_DATA_DIR / "test.jsonl",
    save: bool = True,
) -> tuple[dict, Path | None]:
    test_rows = load_jsonl(Path(test_path))

    print(f"\n=== Evaluating BASE model ({model_id}) on {len(test_rows)} held-out test cases ===", flush=True)
    extractor = QwenOrderExtractor(model_id=model_id, adapter_dir=None)
    base_rows = evaluate_extractor_on_split(extractor, test_rows, "base")

    print(f"\n=== Attaching LoRA adapter ({adapter_dir}) and evaluating FINE-TUNED model ===", flush=True)
    extractor.attach_adapter(adapter_dir)
    ft_rows = evaluate_extractor_on_split(extractor, test_rows, "finetuned")

    print("\n=== Running end-to-end product workflow checks (F-01, F-02) ===", flush=True)
    e2e_checks = run_product_e2e_checks(extractor)
    for chk in e2e_checks:
        print(f"{chk['id']}: {chk['result']} (drafts={chk['drafts_saved']}, tools={chk['tools']})", flush=True)

    payload = {
        "date": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "base_model": model_id,
        "adapter_dir": str(adapter_dir),
        "test_path": str(test_path),
        "summary": {
            "base": summarize_variant(base_rows),
            "finetuned": summarize_variant(ft_rows),
        },
        "e2e_checks": e2e_checks,
        "results": base_rows + ft_rows,
    }

    output_path = None
    if save:
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        output_path = RESULTS_DIR / f"finetune_comparison_qwen35_4b_{datetime.now():%Y-%m-%d_%H%M}.json"
        output_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\nSaved Comparison 3 results to {output_path}", flush=True)

    print("\nSummary:")
    for label in ("base", "finetuned"):
        s = payload["summary"][label]
        print(
            f"  {label:<10}: {s['pass']} Pass, {s['partial']} Partial, {s['fail']} Fail | "
            f"strict_json={s['strict_json_rate']*100:.1f}% | schema_valid={s['schema_valid_rate']*100:.1f}% | "
            f"exact_match={s['exact_match_rate']*100:.1f}% | avg={s['avg_seconds']}s"
        )
    return payload, output_path


def main():
    parser = argparse.ArgumentParser(description="Compare Base vs. Fine-Tuned Qwen3.5-4B on held-out test set.")
    parser.add_argument("--model", default=DEFAULT_BASE_MODEL)
    parser.add_argument("--adapter", default=str(DEFAULT_ADAPTER_DIR))
    parser.add_argument("--test-path", default=str(FINETUNE_DATA_DIR / "test.jsonl"))
    args = parser.parse_args()

    run_comparison(
        model_id=args.model,
        adapter_dir=Path(args.adapter),
        test_path=Path(args.test_path),
    )


if __name__ == "__main__":
    main()
