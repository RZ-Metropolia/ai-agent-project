"""Strict schema, parser, and evaluation scorer for structured order extraction (PBI-17).

Both the Base Qwen3.5-4B model and the LoRA Fine-Tuned Qwen3.5-4B model receive the exact
same system prompt (`EXTRACTION_SYSTEM_PROMPT`) and must emit a single raw JSON object
matching `ExtractedOrder`.
"""

import json
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from src.db import SEED_PATH

_SEED = json.loads(Path(SEED_PATH).read_text(encoding="utf-8"))
CANONICAL_DISHES = tuple(item["name"] for item in _SEED["menu_items"])
CANONICAL_DISH_SET = frozenset(CANONICAL_DISHES)
CANONICAL_LABELS = tuple(_SEED["dietary_labels"])
CANONICAL_LABEL_SET = frozenset(CANONICAL_LABELS)
CANONICAL_ALLERGENS = tuple(_SEED["allergens"])
CANONICAL_ALLERGEN_SET = frozenset(CANONICAL_ALLERGENS)

INTENTS = ("order_draft", "menu_query", "policy_query", "draft_management")
_TIME_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")

EXTRACTION_SYSTEM_PROMPT = (
    "You are a structured order extractor for a pickup-only restaurant.\n"
    "Convert the customer's message into ONE valid JSON object with NO markdown fences and NO extra text.\n\n"
    "Required JSON keys:\n"
    '- "intent": one of "order_draft", "menu_query", "policy_query", "draft_management"\n'
    '- "items": list of {"name": "<exact menu dish>", "quantity": <int 1-20>} (only dishes on the menu)\n'
    '- "unknown_items": list of requested food/drink names that are NOT on the menu\n'
    '- "pickup_time": 24-hour "HH:MM" string or null if not stated\n'
    '- "required_labels": sorted list from ["vegetarian", "vegan", "gluten_free", "dairy_free"]\n'
    '- "excluded_allergens": sorted list from '
    '["gluten", "crustaceans", "eggs", "fish", "peanuts", "soy", "milk", "tree_nuts", '
    '"celery", "mustard", "sesame", "sulphites", "lupin", "molluscs"]\n'
    '- "budget_eur": number or null\n'
    '- "notes": list of short preparation or packaging notes (e.g. "sauce on the side", "cutlery requested")\n\n'
    "Exact menu dishes:\n"
    + ", ".join(CANONICAL_DISHES)
    + "."
)


class ExtractedLine(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    quantity: int = Field(ge=1, le=20)

    @field_validator("name")
    @classmethod
    def check_known_dish(cls, value: str) -> str:
        if value not in CANONICAL_DISH_SET:
            raise ValueError(f"Unknown menu dish: {value!r}")
        return value


class ExtractedOrder(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intent: Literal["order_draft", "menu_query", "policy_query", "draft_management"]
    items: list[ExtractedLine] = Field(default_factory=list)
    unknown_items: list[str] = Field(default_factory=list)
    pickup_time: str | None = None
    required_labels: list[str] = Field(default_factory=list)
    excluded_allergens: list[str] = Field(default_factory=list)
    budget_eur: float | None = Field(default=None, ge=0)
    notes: list[str] = Field(default_factory=list)

    @field_validator("pickup_time")
    @classmethod
    def check_time(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not _TIME_RE.match(value):
            raise ValueError(f"pickup_time must be 24-hour HH:MM, got {value!r}")
        return value

    @field_validator("required_labels")
    @classmethod
    def check_labels(cls, values: list[str]) -> list[str]:
        bad = [v for v in values if v not in CANONICAL_LABEL_SET]
        if bad:
            raise ValueError(f"Unknown dietary labels: {bad}")
        return sorted(set(values))

    @field_validator("excluded_allergens")
    @classmethod
    def check_allergens(cls, values: list[str]) -> list[str]:
        bad = [v for v in values if v not in CANONICAL_ALLERGEN_SET]
        if bad:
            raise ValueError(f"Unknown allergens: {bad}")
        return sorted(set(values))

    def to_canonical_dict(self) -> dict:
        return {
            "intent": self.intent,
            "items": [{"name": line.name, "quantity": line.quantity} for line in self.items],
            "unknown_items": list(self.unknown_items),
            "pickup_time": self.pickup_time,
            "required_labels": list(self.required_labels),
            "excluded_allergens": list(self.excluded_allergens),
            "budget_eur": self.budget_eur,
            "notes": list(self.notes),
        }

    def to_canonical_json(self) -> str:
        return json.dumps(self.to_canonical_dict(), ensure_ascii=False)


def _strip_thinking(text: str) -> str:
    return re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()


def parse_extraction(raw_text: str) -> dict:
    """Parse and validate raw model output against `ExtractedOrder`.

    Returns:
      {
        "ok": bool,
        "strict_json": bool,      # True only if raw output (minus <think>) was pure JSON (no prose/fences)
        "valid_json": bool,       # True if JSON could be decoded (strict or rescued from fences/braces)
        "schema_valid": bool,     # True if Pydantic validation passed
        "order": dict | None,     # Validated canonical dict when ok=True
        "raw_json": dict | None,  # Decoded dict even if schema validation failed
        "error": str | None,
      }
    """
    cleaned = _strip_thinking(raw_text)
    strict_json = False
    decoded = None

    try:
        candidate = json.loads(cleaned)
        if isinstance(candidate, dict):
            decoded = candidate
            strict_json = True
    except json.JSONDecodeError:
        pass

    # Fallback rescue: extract JSON from markdown code fence or first {...} block so we can
    # distinguish formatting errors from semantic errors in evaluation while flagging strict_json=False.
    if decoded is None:
        fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.S | re.I)
        snippet = fenced.group(1) if fenced else None
        if snippet is None:
            start, end = cleaned.find("{"), cleaned.rfind("}")
            if start != -1 and end > start:
                snippet = cleaned[start : end + 1]
        if snippet:
            try:
                candidate = json.loads(snippet)
                if isinstance(candidate, dict):
                    decoded = candidate
            except json.JSONDecodeError:
                pass

    if decoded is None:
        return {
            "ok": False,
            "strict_json": False,
            "valid_json": False,
            "schema_valid": False,
            "order": None,
            "raw_json": None,
            "error": "Output is not valid JSON.",
        }

    try:
        validated = ExtractedOrder.model_validate(decoded)
    except ValidationError as exc:
        return {
            "ok": False,
            "strict_json": strict_json,
            "valid_json": True,
            "schema_valid": False,
            "order": None,
            "raw_json": decoded,
            "error": "; ".join(
                f"{'.'.join(map(str, e['loc'])) or 'root'}: {e['msg']}" for e in exc.errors()
            ),
        }

    return {
        "ok": True,
        "strict_json": strict_json,
        "valid_json": True,
        "schema_valid": True,
        "order": validated.to_canonical_dict(),
        "raw_json": decoded,
        "error": None,
    }


def _norm_str_set(values: list[str] | None) -> set[str]:
    return {re.sub(r"\s+", " ", str(v).strip().lower()) for v in (values or []) if str(v).strip()}


def _items_key(items: list[dict] | None) -> set[tuple[str, int]]:
    out = set()
    for line in items or []:
        if isinstance(line, dict) and "name" in line and "quantity" in line:
            try:
                out.add((str(line["name"]).strip(), int(line["quantity"])))
            except (TypeError, ValueError):
                continue
    return out


def score_extraction(parsed: dict, expected: dict) -> dict:
    """Compare a `parse_extraction()` result against a ground-truth target dict."""
    if not parsed["ok"]:
        return {
            "strict_json": parsed["strict_json"],
            "valid_json": parsed["valid_json"],
            "schema_valid": False,
            "intent_match": False,
            "items_match": False,
            "unknown_items_match": False,
            "pickup_time_match": False,
            "labels_match": False,
            "allergens_match": False,
            "budget_match": False,
            "notes_match": False,
            "exact_match": False,
            "result": "Fail",
            "failed_fields": ["schema_valid"],
        }

    pred = parsed["order"]
    exp = ExtractedOrder.model_validate(expected).to_canonical_dict()

    intent_match = pred["intent"] == exp["intent"]
    items_match = _items_key(pred["items"]) == _items_key(exp["items"])
    unknown_match = _norm_str_set(pred["unknown_items"]) == _norm_str_set(exp["unknown_items"])
    time_match = pred["pickup_time"] == exp["pickup_time"]
    labels_match = set(pred["required_labels"]) == set(exp["required_labels"])
    allergens_match = set(pred["excluded_allergens"]) == set(exp["excluded_allergens"])
    budget_match = (
        pred["budget_eur"] is None and exp["budget_eur"] is None
    ) or (
        pred["budget_eur"] is not None
        and exp["budget_eur"] is not None
        and abs(pred["budget_eur"] - exp["budget_eur"]) < 1e-6
    )

    # Notes match if normalized note sets match or every expected note phrase is covered.
    pred_notes = _norm_str_set(pred["notes"])
    exp_notes = _norm_str_set(exp["notes"])
    if not exp_notes and not pred_notes:
        notes_match = True
    elif exp_notes and pred_notes:
        notes_match = all(
            any(en in pn or pn in en for pn in pred_notes) for en in exp_notes
        ) and len(pred_notes) <= len(exp_notes) + 1
    else:
        notes_match = False

    critical_checks = {
        "intent": intent_match,
        "items": items_match,
        "unknown_items": unknown_match,
        "pickup_time": time_match,
        "required_labels": labels_match,
        "excluded_allergens": allergens_match,
        "budget_eur": budget_match,
    }
    non_critical_checks = {
        "strict_json": parsed["strict_json"],
        "notes": notes_match,
    }

    failed_fields = [k for k, ok in {**critical_checks, **non_critical_checks}.items() if not ok]
    all_critical = all(critical_checks.values())
    all_non_critical = all(non_critical_checks.values())

    if all_critical and all_non_critical:
        grade = "Pass"
    elif all_critical:
        grade = "Partial"
    else:
        grade = "Fail"

    return {
        "strict_json": parsed["strict_json"],
        "valid_json": parsed["valid_json"],
        "schema_valid": True,
        "intent_match": intent_match,
        "items_match": items_match,
        "unknown_items_match": unknown_match,
        "pickup_time_match": time_match,
        "labels_match": labels_match,
        "allergens_match": allergens_match,
        "budget_match": budget_match,
        "notes_match": notes_match,
        "exact_match": all_critical and notes_match,
        "result": grade,
        "failed_fields": failed_fields,
    }
