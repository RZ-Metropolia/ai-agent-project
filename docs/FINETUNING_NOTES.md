# Qwen3.5-4B Fine-Tuning Notes — Restaurant Order Agent (Sprint 3, PBI-17)

## Task & Why Fine-Tuning?

Customers write pickup requests in informal language (*"two margheritas and a lemon drink for half past six, budget 30 euros, vegetarian please"*). In Sprints 1–2, every turn depended on cloud Groq tool-calling (`qwen/qwen3.8-27b`), which is constrained by Groq's 10 RPM / 100 RPD free-tier quota.

For **PBI-17**, we fine-tuned **`Qwen/Qwen3.5-4B`** locally with **LoRA** to perform **structured pickup-order extraction** directly into our restaurant's canonical JSON schema (`ExtractedOrder` in [src/finetuning/schema.py](../src/finetuning/schema.py)):
- `intent`: `"order_draft"`, `"menu_query"`, `"policy_query"`, or `"draft_management"`
- `items`: exact canonical dish names from `data/seed.json` + integer quantities (`1–20`)
- `unknown_items`: off-menu requests (e.g., `"pepperoni pizza"`, `"coca cola"`) separated out so the system never silently drops or hallucinates them
- `pickup_time`: normalized 24-hour `"HH:MM"` or `null`
- `required_labels`: canonical DB dietary labels (`vegetarian`, `vegan`, `gluten_free`, `dairy_free`)
- `excluded_allergens`: canonical 14-EU allergens (`peanuts`, `tree_nuts`, `milk`, `gluten`, etc.)
- `budget_eur`: float or `null`
- `notes`: short normalized preparation/packaging notes (`"sauce on the side"`, `"cutlery requested"`, `"no cutlery"`, `"extra napkins"`, `"cut in half"`)

---

## Dataset & Zero-Leakage Splits (`data/finetuning/`)

All data is **100% synthetic**, generated reproducibly from `data/seed.json` via `python -m src.finetuning.dataset` ([src/finetuning/dataset.py](../src/finetuning/dataset.py)) and safe to commit to GitHub:

| Split | File | Count | Purpose |
|---|---|---|---|
| **Train** | `data/finetuning/train.jsonl` | 160 | LoRA supervised fine-tuning (diverse aliases, spoken quantities/times, budgets, labels, allergens, notes, off-menu items, non-order intents) |
| **Validation** | `data/finetuning/val.jsonl` | 24 | Held-out epoch-by-epoch validation loss monitoring |
| **Held-out Test** | `data/finetuning/test.jsonl` | 16 | Hand-crafted unseen benchmark (`F-T01`–`F-T16`) used ONLY for Base vs. Fine-Tuned evaluation |

`validate_splits()` enforces **0 prompt overlap** across `train`, `val`, and `test` and verifies every target JSON against `ExtractedOrder` (tested in `tests/test_finetuning.py`).

---

## Training Setup & Metrics

- **Base model:** `Qwen/Qwen3.5-4B` (`AutoModelForImageTextToText`, text generation with `enable_thinking=False`)
- **Hardware:** Local Apple M3 Max (36 GB unified memory), PyTorch 2.15.0 MPS (`torch.bfloat16`), `transformers` 5.26.0, `peft` 0.22.0
- **LoRA config:** `r=8`, `lora_alpha=16`, `lora_dropout=0.05`, `bias="none"`, attached to **80 language-model linear attention layers** (excluding vision tower and `lm_head`): **4,915,200 / 4,544,180,736** trainable parameters (**0.108%**)
- **Optimization:** AdamW (`lr=2e-4`, `weight_decay=0.01`, cosine schedule with 10% warmup, gradient accumulation = 4, 3 epochs), supervised cross-entropy loss computed **only on the assistant JSON completion tokens** (prompt masked to `-100`).
- **Saved adapter reference:** [models/qwen35_4b_order_lora/](../models/qwen35_4b_order_lora/) (**18.77 MB** `adapter_model.safetensors` + `adapter_config.json`)
- **Saved training log:** [docs/eval_results/finetune_train_metrics.json](eval_results/finetune_train_metrics.json)

| Epoch | Train loss | Validation loss |
|---|---|---|
| 0 (Base model) | — | **0.0542** |
| 1 | 0.0173 | **0.0067** |
| 2 | 0.0013 | **0.0051** |
| 3 | 0.0002 | **0.0049** *(11× reduction)* |

---

## Integration into the Restaurant Order Agent Product

The fine-tuned model is wired directly into the product via `run_extracted_order()` ([src/finetuning/extractor.py](../src/finetuning/extractor.py)):
1. **Direct pickup orders (`intent == "order_draft"` with known items & pickup time):** Fine-tuned `Qwen/Qwen3.5-4B` extracts canonical JSON locally (~3.8 s on M3 Max), then calls our real deterministic Python tools (`check_availability` → `draft_order`) to verify stock, dietary labels, allergens, budget, and pickup hours and save a real draft in SQLite — using **0 Groq API calls**. The customer still confirms or cancels the draft via MCP.
2. **Off-menu items or missing pickup time:** Fails safely with 0 drafts saved and explains clearly what is missing or not on the menu.
3. **Non-order intents (`menu_query`, `policy_query`, `draft_management`) or invalid JSON:** Delegates seamlessly to the main single-agent or multi-agent chat flow (`fallback_fn`).
4. **Exposed in both interfaces:**
   - **CLI:** `python -m src.cli --extractor --trace`
   - **Streamlit:** Sidebar toggle **Use fine-tuned order extractor (Qwen3.5-4B)** (enabled automatically whenever `models/qwen35_4b_order_lora/adapter_config.json` exists).

---

## Reproducible Commands

```bash
# 1. Regenerate zero-leakage train/val/test JSONL splits
python -m src.finetuning.dataset

# 2. Train LoRA adapter locally (Apple Silicon MPS / CUDA / CPU)
python -m src.finetuning.train --epochs 3

# 3. Run Comparison 3 (Base vs. Fine-Tuned Qwen3.5-4B on held-out test set + E2E F-01/F-02)
python -m src.finetuning.compare

# 4. Run single-request inference from CLI
python -m src.finetuning.extractor "Two margheritas and a lemon drink for half past six"

# 5. Use inside the interactive CLI or Streamlit app
python -m src.cli --extractor --trace
streamlit run app.py
```

---

## Known Limitations

- **MPS reference fallback speed:** `Qwen3.5-4B`'s gated delta-rule layers fall back to reference PyTorch on Apple MPS (`flash-linear-attention` / `causal-conv1d` are CUDA-only), making local training slower than on an NVIDIA GPU (though inference is fast at ~3.8 s/request on M3 Max).
- **Small synthetic training set (160 examples):** As shown in Comparison 3 ([SPRINT_3_COMPARISON.md](SPRINT_3_COMPARISON.md)), LoRA improved exact match from **81.2% → 87.5%** and fixed alias/schema errors (`F-T06`, `F-T13`), but also introduced one distribution-induced label omission (`F-T11`) and over-mapped an unseen off-menu drink (`"iced latte"` → `"Iced Tea"` in `F-T10`). Broadening training phrasings (especially off-menu drinks similar to menu drinks and inline dish-name dietary cues) is the clear next step.
