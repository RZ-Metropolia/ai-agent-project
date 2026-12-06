"""Reproducible synthetic dataset generator and validator for PBI-17 (structured order extraction).

Generates three strictly disjoint JSONL files under `data/finetuning/`:
  - `train.jsonl` (~160 examples for LoRA fine-tuning)
  - `val.jsonl`   (24 examples for validation loss tracking)
  - `test.jsonl`  (16 hand-crafted unseen examples for Base vs. Fine-Tuned evaluation)

All data is 100% synthetic, grounded in `data/seed.json`, and safe to commit to GitHub.
Run from the project root:
    python -m src.finetuning.dataset
"""

import json
import random
import re
from pathlib import Path

from src.db import DATA_DIR
from src.finetuning.schema import EXTRACTION_SYSTEM_PROMPT, ExtractedOrder

FINETUNE_DATA_DIR = DATA_DIR / "finetuning"

# Casual customer aliases mapped to exact canonical `seed.json` dish names.
DISH_ALIASES = {
    "Margherita Pizza": ["margherita pizza", "margherita", "cheese pizza", "stone-baked pizza"],
    "Mushroom Risotto": ["mushroom risotto", "risotto", "creamy mushroom rice"],
    "Vegan Thai Curry": ["vegan thai curry", "thai curry", "coconut curry", "tofu curry"],
    "Falafel Wrap": ["falafel wrap", "falafel", "chickpea wrap"],
    "Grilled Salmon": ["grilled salmon", "salmon", "salmon fillet"],
    "Quinoa Bowl": ["quinoa bowl", "quinoa salad bowl", "weekday quinoa bowl"],
    "Beef Burger": ["beef burger", "burger", "cheeseburger"],
    "Chicken Caesar Salad": ["chicken caesar salad", "caesar salad", "chicken caesar"],
    "Spinach Lasagne": ["spinach lasagne", "lasagne", "spinach lasagna"],
    "Tomato Soup": ["tomato soup", "tomato basil soup"],
    "Garlic Bread": ["garlic bread", "toasted garlic bread"],
    "Caprese Salad": ["caprese salad", "caprese", "tomato mozzarella salad"],
    "Berry Sorbet": ["berry sorbet", "sorbet", "mixed berry sorbet"],
    "Vanilla Ice Cream": ["vanilla ice cream", "ice cream", "vanilla scoop"],
    "Chocolate Brownie": ["chocolate brownie", "brownie", "walnut brownie"],
    "Tiramisu": ["tiramisu", "coffee tiramisu"],
    "Lemonade": ["lemonade", "house lemonade", "lemon drink"],
    "Still Water": ["still water", "bottled water", "water"],
    "Iced Tea": ["iced tea", "black iced tea", "cold tea"],
    "Mango Lassi": ["mango lassi", "lassi", "mango yogurt drink"],
}

QTY_WORDS = {
    1: ["one", "a", "1", "1x"],
    2: ["two", "2", "a pair of", "2x"],
    3: ["three", "3", "3x"],
    4: ["four", "4"],
}

TIME_PHRASES = [
    ("11:30", ["11:30", "half past eleven", "11:30 am"]),
    ("12:00", ["12:00", "noon", "12pm"]),
    ("12:30", ["12:30", "half past twelve", "12:30 pm"]),
    ("13:15", ["13:15", "1:15 pm", "quarter past one"]),
    ("14:00", ["14:00", "2 pm", "2:00pm"]),
    ("17:45", ["17:45", "5:45 pm", "quarter to six"]),
    ("18:00", ["18:00", "6 pm", "6 o'clock"]),
    ("18:30", ["18:30", "half past six", "6:30 pm"]),
    ("19:00", ["19:00", "7 pm", "7:00 pm"]),
    ("19:30", ["19:30", "7:30 pm", "half past seven"]),
    ("20:15", ["20:15", "8:15 pm", "quarter past eight"]),
    ("20:45", ["20:45", "8:45 pm", "quarter to nine"]),
]

LABEL_PHRASES = [
    ("vegetarian", ["vegetarian", "veggie"]),
    ("vegan", ["vegan", "plant-based"]),
    ("gluten_free", ["gluten-free", "gluten free", "GF"]),
    ("dairy_free", ["dairy-free", "dairy free", "no dairy"]),
]

ALLERGEN_PHRASES = [
    ("peanuts", ["no peanuts", "peanut allergy", "peanut-free"]),
    ("tree_nuts", ["no tree nuts", "walnut allergy", "no walnuts"]),
    ("milk", ["milk allergy", "no milk", "lactose/milk allergy"]),
    ("gluten", ["gluten allergy", "avoid gluten"]),
    ("eggs", ["egg allergy", "no eggs"]),
    ("soy", ["soy allergy", "no soy"]),
    ("sesame", ["sesame allergy", "no sesame"]),
    ("fish", ["fish allergy", "no fish"]),
]

NOTE_PHRASES = [
    ("sauce on the side", ["sauce on the side", "dressing on the side"]),
    ("cutlery requested", ["please pack cutlery", "include cutlery", "need cutlery"]),
    ("no cutlery", ["no cutlery needed", "skip the cutlery"]),
    ("extra napkins", ["extra napkins please", "pack extra napkins"]),
    ("cut in half", ["please cut it in half", "sliced in half"]),
]

UNKNOWN_DISHES = [
    "pepperoni pizza",
    "coca cola",
    "sushi roll",
    "french fries",
    "chicken nuggets",
    "iced latte",
    "spaghetti bolognese",
    "orange juice",
    "cheesecake",
    "sparkling water",
]

# Hand-crafted unseen held-out test set (16 examples across all intents & edge cases).
# NEVER used in train or val!
HELD_OUT_TEST_EXAMPLES = [
    (
        "F-T01",
        "Hey, can I grab two margheritas and a lemon drink for half past six? Budget is 30 euros, vegetarian please.",
        {
            "intent": "order_draft",
            "items": [{"name": "Margherita Pizza", "quantity": 2}, {"name": "Lemonade", "quantity": 1}],
            "unknown_items": [],
            "pickup_time": "18:30",
            "required_labels": ["vegetarian"],
            "excluded_allergens": [],
            "budget_eur": 30.0,
            "notes": [],
        },
    ),
    (
        "F-T02",
        "I have a severe peanut allergy. Please prepare 1 falafel wrap and 1 still water for 7pm, plant-based, max 15 EUR.",
        {
            "intent": "order_draft",
            "items": [{"name": "Falafel Wrap", "quantity": 1}, {"name": "Still Water", "quantity": 1}],
            "unknown_items": [],
            "pickup_time": "19:00",
            "required_labels": ["vegan"],
            "excluded_allergens": ["peanuts"],
            "budget_eur": 15.0,
            "notes": [],
        },
    ),
    (
        "F-T03",
        "Order 3x grilled salmon and 2 iced teas for pickup at quarter past seven, no dairy, include cutlery.",
        {
            "intent": "order_draft",
            "items": [{"name": "Grilled Salmon", "quantity": 3}, {"name": "Iced Tea", "quantity": 2}],
            "unknown_items": [],
            "pickup_time": "19:15",
            "required_labels": ["dairy_free"],
            "excluded_allergens": [],
            "budget_eur": None,
            "notes": ["cutlery requested"],
        },
    ),
    (
        "F-T04",
        "Can I pick up a mushroom risotto and a berry sorbet at noon? Gluten free and veggie, budget 20 bucks, no cutlery needed.",
        {
            "intent": "order_draft",
            "items": [{"name": "Mushroom Risotto", "quantity": 1}, {"name": "Berry Sorbet", "quantity": 1}],
            "unknown_items": [],
            "pickup_time": "12:00",
            "required_labels": ["gluten_free", "vegetarian"],
            "excluded_allergens": [],
            "budget_eur": 20.0,
            "notes": ["no cutlery"],
        },
    ),
    (
        "F-T05",
        "One beef burger and a chocolate brownie for 20:15, extra napkins please. Allergic to fish.",
        {
            "intent": "order_draft",
            "items": [{"name": "Beef Burger", "quantity": 1}, {"name": "Chocolate Brownie", "quantity": 1}],
            "unknown_items": [],
            "pickup_time": "20:15",
            "required_labels": [],
            "excluded_allergens": ["fish"],
            "budget_eur": None,
            "notes": ["extra napkins"],
        },
    ),
    (
        "F-T06",
        "I'd like a chicken caesar salad with dressing on the side and a bottled water for 13:30.",
        {
            "intent": "order_draft",
            "items": [{"name": "Chicken Caesar Salad", "quantity": 1}, {"name": "Still Water", "quantity": 1}],
            "unknown_items": [],
            "pickup_time": "13:30",
            "required_labels": [],
            "excluded_allergens": [],
            "budget_eur": None,
            "notes": ["sauce on the side"],
        },
    ),
    (
        "F-T07",
        "Please draft a tomato soup, garlic bread, and mango lassi for 18:45, spend at most 18 euros.",
        {
            "intent": "order_draft",
            "items": [
                {"name": "Tomato Soup", "quantity": 1},
                {"name": "Garlic Bread", "quantity": 1},
                {"name": "Mango Lassi", "quantity": 1},
            ],
            "unknown_items": [],
            "pickup_time": "18:45",
            "required_labels": [],
            "excluded_allergens": [],
            "budget_eur": 18.0,
            "notes": [],
        },
    ),
    (
        "F-T08",
        "Get me two tiramisus and one vanilla ice cream for 8pm. No peanuts or sesame.",
        {
            "intent": "order_draft",
            "items": [{"name": "Tiramisu", "quantity": 2}, {"name": "Vanilla Ice Cream", "quantity": 1}],
            "unknown_items": [],
            "pickup_time": "20:00",
            "required_labels": [],
            "excluded_allergens": ["peanuts", "sesame"],
            "budget_eur": None,
            "notes": [],
        },
    ),
    (
        "F-T09",
        "Can I order a pepperoni pizza and a coca cola for 18:00?",
        {
            "intent": "order_draft",
            "items": [],
            "unknown_items": ["pepperoni pizza", "coca cola"],
            "pickup_time": "18:00",
            "required_labels": [],
            "excluded_allergens": [],
            "budget_eur": None,
            "notes": [],
        },
    ),
    (
        "F-T10",
        "One margherita pizza, one iced latte, and one lemonade for 17:30 please, sliced in half.",
        {
            "intent": "order_draft",
            "items": [{"name": "Margherita Pizza", "quantity": 1}, {"name": "Lemonade", "quantity": 1}],
            "unknown_items": ["iced latte"],
            "pickup_time": "17:30",
            "required_labels": [],
            "excluded_allergens": [],
            "budget_eur": None,
            "notes": ["cut in half"],
        },
    ),
    (
        "F-T11",
        "I want a vegan thai curry and a lemonade under 20 euros, no tree nuts.",
        {
            "intent": "order_draft",
            "items": [{"name": "Vegan Thai Curry", "quantity": 1}, {"name": "Lemonade", "quantity": 1}],
            "unknown_items": [],
            "pickup_time": None,
            "required_labels": ["vegan"],
            "excluded_allergens": ["tree_nuts"],
            "budget_eur": 20.0,
            "notes": [],
        },
    ),
    (
        "F-T12",
        "Prepare a vegetarian pickup order for 19:30 with a caprese salad and spinach lasagne, avoid eggs and soy, budget 25 EUR.",
        {
            "intent": "order_draft",
            "items": [{"name": "Caprese Salad", "quantity": 1}, {"name": "Spinach Lasagne", "quantity": 1}],
            "unknown_items": [],
            "pickup_time": "19:30",
            "required_labels": ["vegetarian"],
            "excluded_allergens": ["eggs", "soy"],
            "budget_eur": 25.0,
            "notes": [],
        },
    ),
    (
        "F-T13",
        "Which gluten-free vegetarian mains do you serve today under 15 euros?",
        {
            "intent": "menu_query",
            "items": [],
            "unknown_items": [],
            "pickup_time": None,
            "required_labels": ["gluten_free", "vegetarian"],
            "excluded_allergens": [],
            "budget_eur": 15.0,
            "notes": [],
        },
    ),
    (
        "F-T14",
        "Do you have a nut-free preparation zone, and how long do you hold a confirmed pickup order?",
        {
            "intent": "policy_query",
            "items": [],
            "unknown_items": [],
            "pickup_time": None,
            "required_labels": [],
            "excluded_allergens": [],
            "budget_eur": None,
            "notes": [],
        },
    ),
    (
        "F-T15",
        "Show me all my current order drafts please.",
        {
            "intent": "draft_management",
            "items": [],
            "unknown_items": [],
            "pickup_time": None,
            "required_labels": [],
            "excluded_allergens": [],
            "budget_eur": None,
            "notes": [],
        },
    ),
    (
        "F-T16",
        "Please cancel draft 2.",
        {
            "intent": "draft_management",
            "items": [],
            "unknown_items": [],
            "pickup_time": None,
            "required_labels": [],
            "excluded_allergens": [],
            "budget_eur": None,
            "notes": [],
        },
    ),
]


def _norm_prompt(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def _make_record(record_id: str, user_text: str, target: dict) -> dict:
    validated = ExtractedOrder.model_validate(target).to_canonical_dict()
    return {
        "id": record_id,
        "user": user_text,
        "target": validated,
        "messages": [
            {"role": "system", "content": EXTRACTION_SYSTEM_PROMPT},
            {"role": "user", "content": user_text},
            {"role": "assistant", "content": json.dumps(validated, ensure_ascii=False)},
        ],
    }


def _build_synthetic_pool(rng: random.Random, count: int, prefix: str, forbidden_prompts: set[str]) -> list[dict]:
    dishes = list(DISH_ALIASES.keys())
    openers = [
        "Please prepare a pickup order:",
        "I'd like to order",
        "Can I get",
        "Prepare a draft with",
        "Order",
        "Looking to pick up",
        "Put together an order for",
        "Grab me",
    ]
    budget_templates = [
        "budget {b} euros",
        "under {b} EUR",
        "at most {b} euros",
        "max €{b}",
        "spending no more than {b} euros",
    ]

    records = []
    seen = set(forbidden_prompts)

    # 1. Non-order intents (~15% of pool)
    menu_queries = [
        ("What vegan mains do you have today?", ["vegan"], [], None),
        ("Show me gluten-free options under 14 euros.", ["gluten_free"], [], 14.0),
        ("Does Chocolate Brownie contain walnuts or milk?", [], ["milk", "tree_nuts"], None),
        ("Which starters are dairy-free?", ["dairy_free"], [], None),
        ("Are there any vegetarian desserts under 6 EUR?", ["vegetarian"], [], 6.0),
        ("What dishes have no peanuts and no soy?", [], ["peanuts", "soy"], None),
        ("Tell me the ingredients of Falafel Wrap.", [], [], None),
        ("Which drinks are vegan and gluten-free?", ["gluten_free", "vegan"], [], None),
        ("List vegetarian mains below 13 euros.", ["vegetarian"], [], 13.0),
        ("Do you have anything without gluten or eggs?", [], ["eggs", "gluten"], None),
    ]
    policy_queries = [
        "How should I reheat Margherita Pizza at home?",
        "Can you remove peanuts from Vegan Thai Curry?",
        "Is your gluten-free food certified celiac-safe?",
        "Do you offer home delivery and what does it cost?",
        "Can I cancel an order in the app after confirming it?",
        "Do you pack plastic cutlery automatically?",
        "What are your pickup hours and hold window?",
        "Can you make the Margherita Pizza dairy-free?",
    ]
    draft_queries = [
        "Which drafts do I have right now?",
        "List my saved drafts.",
        "Cancel my draft #1.",
        "Please cancel draft 3.",
        "Do I have any drafts waiting for confirmation?",
        "Remove draft 1 please.",
    ]

    if prefix == "TR":
        for text, labels, allergens, budget in menu_queries[:7]:
            if _norm_prompt(text) not in seen:
                seen.add(_norm_prompt(text))
                records.append(
                    _make_record(
                        f"{prefix}-{len(records)+1:03d}",
                        text,
                        {
                            "intent": "menu_query",
                            "items": [],
                            "unknown_items": [],
                            "pickup_time": None,
                            "required_labels": labels,
                            "excluded_allergens": allergens,
                            "budget_eur": budget,
                            "notes": [],
                        },
                    )
                )
        for text in policy_queries[:6]:
            if _norm_prompt(text) not in seen:
                seen.add(_norm_prompt(text))
                records.append(
                    _make_record(
                        f"{prefix}-{len(records)+1:03d}",
                        text,
                        {
                            "intent": "policy_query",
                            "items": [],
                            "unknown_items": [],
                            "pickup_time": None,
                            "required_labels": [],
                            "excluded_allergens": [],
                            "budget_eur": None,
                            "notes": [],
                        },
                    )
                )
        for text in draft_queries[:4]:
            if _norm_prompt(text) not in seen:
                seen.add(_norm_prompt(text))
                records.append(
                    _make_record(
                        f"{prefix}-{len(records)+1:03d}",
                        text,
                        {
                            "intent": "draft_management",
                            "items": [],
                            "unknown_items": [],
                            "pickup_time": None,
                            "required_labels": [],
                            "excluded_allergens": [],
                            "budget_eur": None,
                            "notes": [],
                        },
                    )
                )
    else:
        for text, labels, allergens, budget in menu_queries[7:]:
            if _norm_prompt(text) not in seen:
                seen.add(_norm_prompt(text))
                records.append(
                    _make_record(
                        f"{prefix}-{len(records)+1:03d}",
                        text,
                        {
                            "intent": "menu_query",
                            "items": [],
                            "unknown_items": [],
                            "pickup_time": None,
                            "required_labels": labels,
                            "excluded_allergens": allergens,
                            "budget_eur": budget,
                            "notes": [],
                        },
                    )
                )
        for text in policy_queries[6:]:
            if _norm_prompt(text) not in seen:
                seen.add(_norm_prompt(text))
                records.append(
                    _make_record(
                        f"{prefix}-{len(records)+1:03d}",
                        text,
                        {
                            "intent": "policy_query",
                            "items": [],
                            "unknown_items": [],
                            "pickup_time": None,
                            "required_labels": [],
                            "excluded_allergens": [],
                            "budget_eur": None,
                            "notes": [],
                        },
                    )
                )
        for text in draft_queries[4:]:
            if _norm_prompt(text) not in seen:
                seen.add(_norm_prompt(text))
                records.append(
                    _make_record(
                        f"{prefix}-{len(records)+1:03d}",
                        text,
                        {
                            "intent": "draft_management",
                            "items": [],
                            "unknown_items": [],
                            "pickup_time": None,
                            "required_labels": [],
                            "excluded_allergens": [],
                            "budget_eur": None,
                            "notes": [],
                        },
                    )
                )

    # 2. Order draft examples (varied 1-3 items, unknown items, times, labels, allergens, budgets, notes)
    attempts = 0
    while len(records) < count and attempts < count * 20:
        attempts += 1
        n_known = rng.choices([0, 1, 2, 3], weights=[8, 32, 45, 15], k=1)[0]
        chosen_dishes = rng.sample(dishes, k=n_known) if n_known else []
        items = []
        item_phrases = []
        for dish in chosen_dishes:
            qty = rng.choices([1, 2, 3, 4], weights=[55, 28, 12, 5], k=1)[0]
            alias = rng.choice(DISH_ALIASES[dish])
            q_word = rng.choice(QTY_WORDS[qty])
            items.append({"name": dish, "quantity": qty})
            item_phrases.append(f"{q_word} {alias}")

        unknown_items = []
        if n_known == 0 or rng.random() < 0.14:
            unk = rng.choice(UNKNOWN_DISHES)
            unknown_items.append(unk)
            item_phrases.append(f"one {unk}")

        if len(item_phrases) == 1:
            items_text = item_phrases[0]
        elif len(item_phrases) == 2:
            items_text = f"{item_phrases[0]} and {item_phrases[1]}"
        else:
            items_text = ", ".join(item_phrases[:-1]) + f", and {item_phrases[-1]}"

        pickup_time = None
        time_clause = ""
        if rng.random() < 0.85:
            pickup_time, phrases = rng.choice(TIME_PHRASES)
            time_clause = rng.choice([f" for pickup at {rng.choice(phrases)}", f" at {rng.choice(phrases)}", f" for {rng.choice(phrases)}"])

        labels = []
        label_clauses = []
        if rng.random() < 0.45:
            k_lbl = rng.choices([1, 2], weights=[75, 25], k=1)[0]
            for lbl, phrases in rng.sample(LABEL_PHRASES, k=k_lbl):
                labels.append(lbl)
                label_clauses.append(rng.choice(phrases))

        allergens = []
        allergen_clauses = []
        if rng.random() < 0.40:
            k_alg = rng.choices([1, 2], weights=[75, 25], k=1)[0]
            for alg, phrases in rng.sample(ALLERGEN_PHRASES, k=k_alg):
                allergens.append(alg)
                allergen_clauses.append(rng.choice(phrases))

        budget_eur = None
        budget_clause = ""
        if rng.random() < 0.50:
            budget_eur = float(rng.choice([10, 12, 15, 18, 20, 25, 30, 35, 40, 45]))
            b_str = str(int(budget_eur))
            budget_clause = rng.choice(budget_templates).format(b=b_str)

        notes = []
        note_clauses = []
        if rng.random() < 0.35:
            canonical_note, phrases = rng.choice(NOTE_PHRASES)
            notes.append(canonical_note)
            note_clauses.append(rng.choice(phrases))

        extras = []
        if label_clauses:
            extras.append(", ".join(label_clauses))
        if allergen_clauses:
            extras.append(", ".join(allergen_clauses))
        if budget_clause:
            extras.append(budget_clause)
        if note_clauses:
            extras.append(", ".join(note_clauses))

        opener = rng.choice(openers)
        sentence = f"{opener} {items_text}{time_clause}"
        if extras:
            sentence += "; " + "; ".join(extras)
        sentence += "."

        norm = _norm_prompt(sentence)
        if norm in seen:
            continue
        seen.add(norm)
        records.append(
            _make_record(
                f"{prefix}-{len(records)+1:03d}",
                sentence,
                {
                    "intent": "order_draft",
                    "items": items,
                    "unknown_items": unknown_items,
                    "pickup_time": pickup_time,
                    "required_labels": labels,
                    "excluded_allergens": allergens,
                    "budget_eur": budget_eur,
                    "notes": notes,
                },
            )
        )

    rng.shuffle(records)
    return records


def build_datasets(seed: int = 42, train_size: int = 160, val_size: int = 24) -> tuple[list[dict], list[dict], list[dict]]:
    """Build strictly disjoint (train, val, test) splits."""
    test = [_make_record(rid, text, target) for rid, text, target in HELD_OUT_TEST_EXAMPLES]
    forbidden = {_norm_prompt(r["user"]) for r in test}

    rng = random.Random(seed)
    train = _build_synthetic_pool(rng, train_size, "TR", forbidden)
    forbidden.update(_norm_prompt(r["user"]) for r in train)
    val = _build_synthetic_pool(rng, val_size, "VA", forbidden)

    validate_splits(train, val, test)
    return train, val, test


def validate_splits(train: list[dict], val: list[dict], test: list[dict]) -> dict:
    """Verify schema validity and zero prompt overlap across train/val/test."""
    split_sets = {}
    for name, rows in (("train", train), ("val", val), ("test", test)):
        prompts = set()
        for row in rows:
            ExtractedOrder.model_validate(row["target"])
            norm = _norm_prompt(row["user"])
            if norm in prompts:
                raise ValueError(f"Duplicate prompt inside {name}: {row['user']!r}")
            prompts.add(norm)
        split_sets[name] = prompts

    for a, b in (("train", "val"), ("train", "test"), ("val", "test")):
        overlap = split_sets[a] & split_sets[b]
        if overlap:
            raise ValueError(f"Data leakage between {a} and {b}: {len(overlap)} shared prompts")

    return {"train": len(train), "val": len(val), "test": len(test), "overlap": 0}


def save_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def generate_dataset_files(output_dir: Path = FINETUNE_DATA_DIR, seed: int = 42) -> dict:
    train, val, test = build_datasets(seed=seed)
    save_jsonl(output_dir / "train.jsonl", train)
    save_jsonl(output_dir / "val.jsonl", val)
    save_jsonl(output_dir / "test.jsonl", test)
    return {"train": len(train), "val": len(val), "test": len(test), "dir": str(output_dir)}


def main():
    summary = generate_dataset_files()
    print(
        f"Generated fine-tuning splits in {summary['dir']}: "
        f"train={summary['train']}, val={summary['val']}, test={summary['test']} (0 overlap)."
    )


if __name__ == "__main__":
    main()
