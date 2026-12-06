"""Reproducible LoRA fine-tuning script for Qwen/Qwen3.5-4B structured order extraction (PBI-17).

Runs locally on Apple Silicon (MPS, bfloat16), NVIDIA GPU (CUDA, bfloat16 or 4-bit QLoRA on
<20 GB GPUs such as Colab T4), or CPU. Computes supervised loss ONLY on the assistant JSON
completion tokens and saves a lightweight PEFT LoRA adapter (`models/qwen35_4b_order_lora/`).

Run from the project root:
    python -m src.finetuning.train
"""

import argparse
from datetime import datetime
import json
import math
from pathlib import Path
import random
import time

from src.evaluation import RESULTS_DIR
from src.finetuning.dataset import FINETUNE_DATA_DIR, generate_dataset_files, load_jsonl
from src.finetuning.extractor import (
    DEFAULT_ADAPTER_DIR,
    DEFAULT_BASE_MODEL,
    load_base_model_and_tokenizer,
)


def _find_language_lora_targets(model) -> list[str]:
    """Select attention linear layers inside the language model (excluding the vision tower)."""
    import torch.nn as nn

    preferred_suffixes = ("q_proj", "k_proj", "v_proj", "o_proj", "in_proj_qkv", "out_proj")
    matched = []
    for name, module in model.named_modules():
        if not isinstance(module, nn.Linear):
            continue
        if "visual" in name or "vision" in name or "lm_head" in name:
            continue
        if any(name.endswith(f".{suffix}") for suffix in preferred_suffixes):
            matched.append(name)
    if not matched:
        raise RuntimeError("Could not locate language-model attention projections for LoRA.")
    return matched


def _tokenize_example(tokenizer, messages: list[dict], max_length: int = 768) -> dict:
    """Build (input_ids, labels) with prompt tokens masked to -100 so loss covers JSON output only."""
    prompt_text = tokenizer.apply_chat_template(
        messages[:-1],
        tokenize=False,
        add_generation_prompt=True,
        enable_thinking=False,
    )
    full_text = tokenizer.apply_chat_template(
        messages,
        tokenize=False,
        add_generation_prompt=False,
        enable_thinking=False,
    )
    prompt_ids = tokenizer(prompt_text, add_special_tokens=False)["input_ids"]
    full_ids = tokenizer(full_text, add_special_tokens=False)["input_ids"][:max_length]
    prompt_len = min(len(prompt_ids), len(full_ids))
    labels = [-100] * prompt_len + full_ids[prompt_len:]
    return {"input_ids": full_ids, "labels": labels}


def _evaluate_loss(model, samples: list[dict], device: str) -> float:
    import torch

    model.eval()
    total_loss = 0.0
    with torch.no_grad():
        for sample in samples:
            input_ids = torch.tensor([sample["input_ids"]], dtype=torch.long, device=device)
            labels = torch.tensor([sample["labels"]], dtype=torch.long, device=device)
            loss = model(input_ids=input_ids, labels=labels).loss
            total_loss += float(loss.item())
    return round(total_loss / max(len(samples), 1), 4)


def train_lora(
    model_id: str = DEFAULT_BASE_MODEL,
    data_dir: Path = FINETUNE_DATA_DIR,
    output_dir: Path = DEFAULT_ADAPTER_DIR,
    epochs: int = 3,
    lr: float = 2e-4,
    grad_accum: int = 4,
    rank: int = 8,
    alpha: int = 16,
    dropout: float = 0.05,
    seed: int = 42,
    max_train_examples: int | None = None,
) -> dict:
    import torch
    from peft import LoraConfig, get_peft_model

    random.seed(seed)
    torch.manual_seed(seed)

    train_path = Path(data_dir) / "train.jsonl"
    val_path = Path(data_dir) / "val.jsonl"
    if not train_path.is_file() or not val_path.is_file():
        generate_dataset_files(Path(data_dir), seed=seed)

    train_rows = load_jsonl(train_path)
    val_rows = load_jsonl(val_path)
    if max_train_examples:
        train_rows = train_rows[:max_train_examples]

    print(f"Loading base model {model_id}...", flush=True)
    model, tokenizer, device, dtype = load_base_model_and_tokenizer(model_id)
    print(f"Loaded on device={device}, dtype={dtype}", flush=True)

    target_modules = _find_language_lora_targets(model)
    lora_config = LoraConfig(
        r=rank,
        lora_alpha=alpha,
        lora_dropout=dropout,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=target_modules,
    )
    model = get_peft_model(model, lora_config)

    trainable_params = sum(p.numel() for p in model.parameters() if p.requires_grad)
    total_params = sum(p.numel() for p in model.parameters())
    print(
        f"LoRA attached to {len(target_modules)} language-model linear layers: "
        f"{trainable_params:,} / {total_params:,} trainable params "
        f"({100.0 * trainable_params / total_params:.3f}%).",
        flush=True,
    )

    train_samples = [_tokenize_example(tokenizer, r["messages"]) for r in train_rows]
    val_samples = [_tokenize_example(tokenizer, r["messages"]) for r in val_rows]

    optimizer = torch.optim.AdamW(
        [p for p in model.parameters() if p.requires_grad],
        lr=lr,
        weight_decay=0.01,
    )
    total_opt_steps = max(1, math.ceil(len(train_samples) / grad_accum) * epochs)
    warmup_steps = max(1, int(0.1 * total_opt_steps))

    def lr_lambda(step: int) -> float:
        if step < warmup_steps:
            return float(step + 1) / float(warmup_steps)
        progress = (step - warmup_steps) / max(1, total_opt_steps - warmup_steps)
        return max(0.05, 0.5 * (1.0 + math.cos(math.pi * progress)))

    scheduler = torch.optim.lr_scheduler.LambdaLR(optimizer, lr_lambda)

    start_time = time.monotonic()
    initial_val_loss = _evaluate_loss(model, val_samples, device)
    print(f"Epoch 0 (before training) | val_loss={initial_val_loss:.4f}", flush=True)

    history = [{"epoch": 0, "train_loss": None, "val_loss": initial_val_loss, "elapsed_seconds": 0.0}]

    for epoch in range(1, epochs + 1):
        model.train()
        order = list(range(len(train_samples)))
        random.shuffle(order)
        optimizer.zero_grad()
        running_loss = 0.0

        for idx, sample_idx in enumerate(order, 1):
            sample = train_samples[sample_idx]
            input_ids = torch.tensor([sample["input_ids"]], dtype=torch.long, device=device)
            labels = torch.tensor([sample["labels"]], dtype=torch.long, device=device)
            loss = model(input_ids=input_ids, labels=labels).loss
            running_loss += float(loss.item())
            (loss / grad_accum).backward()

            if idx % grad_accum == 0 or idx == len(order):
                torch.nn.utils.clip_grad_norm_(
                    [p for p in model.parameters() if p.requires_grad], 1.0
                )
                optimizer.step()
                scheduler.step()
                optimizer.zero_grad()

            if idx % 40 == 0 or idx == len(order):
                print(
                    f"  Epoch {epoch}/{epochs} | step {idx}/{len(order)} | "
                    f"avg_train_loss={running_loss / idx:.4f} | elapsed={time.monotonic() - start_time:.1f}s",
                    flush=True,
                )

        train_loss = round(running_loss / max(len(order), 1), 4)
        val_loss = _evaluate_loss(model, val_samples, device)
        elapsed = round(time.monotonic() - start_time, 1)
        print(
            f"Epoch {epoch}/{epochs} done | train_loss={train_loss:.4f} | "
            f"val_loss={val_loss:.4f} | elapsed={elapsed}s",
            flush=True,
        )
        history.append(
            {
                "epoch": epoch,
                "train_loss": train_loss,
                "val_loss": val_loss,
                "elapsed_seconds": elapsed,
            }
        )

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(str(output_dir))
    tokenizer.save_pretrained(str(output_dir))

    adapter_file = output_dir / "adapter_model.safetensors"
    adapter_mb = round(adapter_file.stat().st_size / (1024**2), 2) if adapter_file.is_file() else None

    metrics = {
        "date": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "base_model": model_id,
        "device": device,
        "dtype": str(dtype),
        "train_examples": len(train_samples),
        "val_examples": len(val_samples),
        "epochs": epochs,
        "learning_rate": lr,
        "grad_accum": grad_accum,
        "lora_r": rank,
        "lora_alpha": alpha,
        "lora_dropout": dropout,
        "target_module_count": len(target_modules),
        "trainable_params": trainable_params,
        "total_params": total_params,
        "trainable_pct": round(100.0 * trainable_params / total_params, 4),
        "adapter_dir": str(output_dir),
        "adapter_size_mb": adapter_mb,
        "total_seconds": round(time.monotonic() - start_time, 1),
        "history": history,
    }
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    metrics_path = RESULTS_DIR / "finetune_train_metrics.json"
    metrics_path.write_text(json.dumps(metrics, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSaved LoRA adapter to {output_dir} ({adapter_mb} MB) and metrics to {metrics_path}", flush=True)
    return metrics


def main():
    parser = argparse.ArgumentParser(description="Fine-tune Qwen3.5-4B locally with LoRA.")
    parser.add_argument("--model", default=DEFAULT_BASE_MODEL)
    parser.add_argument("--output-dir", default=str(DEFAULT_ADAPTER_DIR))
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--lr", type=float, default=2e-4)
    parser.add_argument("--grad-accum", type=int, default=4)
    parser.add_argument("--rank", type=int, default=8)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    train_lora(
        model_id=args.model,
        output_dir=Path(args.output_dir),
        epochs=args.epochs,
        lr=args.lr,
        grad_accum=args.grad_accum,
        rank=args.rank,
        seed=args.seed,
    )


if __name__ == "__main__":
    main()
