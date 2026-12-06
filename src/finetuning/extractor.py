"""Local Qwen3.5-4B (+ optional LoRA adapter) structured order extractor & product workflow connector.

Can run standalone from CLI:
    python -m src.finetuning.extractor "Two margheritas and a lemonade at 6:30pm under 30 euros"

Or directly inside the Restaurant Order Agent product via `run_extracted_order()`, which feeds
validated extracted fields into `check_availability` and `draft_order` (zero Groq calls for clear
orders) and falls back safely to the main agent for menu/policy/draft-management queries.
"""

import argparse
import json
from pathlib import Path
import time

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from src import tools
from src.agent import AgentResult
from src.agent_tools import tool_path
from src.finetuning.schema import EXTRACTION_SYSTEM_PROMPT, parse_extraction

DEFAULT_BASE_MODEL = "Qwen/Qwen3.5-4B"
DEFAULT_ADAPTER_DIR = Path(__file__).resolve().parent.parent.parent / "models" / "qwen35_4b_order_lora"


def adapter_available(adapter_dir: Path | str = DEFAULT_ADAPTER_DIR) -> bool:
    path = Path(adapter_dir)
    return (path / "adapter_config.json").is_file()


def select_device_and_dtype():
    import torch

    if torch.cuda.is_available():
        dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
        return "cuda", dtype
    if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
        return "mps", torch.bfloat16
    return "cpu", torch.float32


def load_base_model_and_tokenizer(model_id: str = DEFAULT_BASE_MODEL):
    """Load Qwen3.5-4B text+vision architecture cleanly on MPS, CUDA, or CPU."""
    import torch
    from transformers import AutoModelForImageTextToText, AutoTokenizer

    device, dtype = select_device_and_dtype()
    tokenizer = AutoTokenizer.from_pretrained(model_id)
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token

    load_kwargs = {"torch_dtype": dtype}
    if device == "cuda":
        # On smaller GPUs like Colab T4 (15 GB), 4-bit quantization avoids OOM.
        total_gb = torch.cuda.get_device_properties(0).total_memory / (1024**3)
        if total_gb < 20:
            from transformers import BitsAndBytesConfig

            load_kwargs["quantization_config"] = BitsAndBytesConfig(
                load_in_4bit=True,
                bnb_4bit_quant_type="nf4",
                bnb_4bit_compute_dtype=torch.float16,
            )
            load_kwargs["device_map"] = "auto"

    model = AutoModelForImageTextToText.from_pretrained(model_id, **load_kwargs)
    if "device_map" not in load_kwargs:
        model = model.to(device)
    model.eval()
    return model, tokenizer, device, dtype


class QwenOrderExtractor:
    """Runs structured order extraction using Base or LoRA Fine-Tuned Qwen3.5-4B."""

    def __init__(
        self,
        model_id: str = DEFAULT_BASE_MODEL,
        adapter_dir: Path | str | None = DEFAULT_ADAPTER_DIR,
        max_new_tokens: int = 256,
    ):
        self.model_id = model_id
        self.max_new_tokens = max_new_tokens
        self.model, self.tokenizer, self.device, self.dtype = load_base_model_and_tokenizer(model_id)
        self.adapter_dir = None
        if adapter_dir is not None and adapter_available(adapter_dir):
            self.attach_adapter(adapter_dir)

    def attach_adapter(self, adapter_dir: Path | str):
        from peft import PeftModel

        self.model = PeftModel.from_pretrained(self.model, str(adapter_dir))
        self.model.eval()
        self.adapter_dir = str(adapter_dir)

    def generate_raw(self, request: str) -> tuple[str, float]:
        import torch

        messages = [
            {"role": "system", "content": EXTRACTION_SYSTEM_PROMPT},
            {"role": "user", "content": request},
        ]
        prompt = self.tokenizer.apply_chat_template(
            messages,
            tokenize=False,
            add_generation_prompt=True,
            enable_thinking=False,
        )
        inputs = self.tokenizer(prompt, return_tensors="pt").to(self.device)
        start = time.monotonic()
        with torch.no_grad():
            output = self.model.generate(
                **inputs,
                max_new_tokens=self.max_new_tokens,
                do_sample=False,
                pad_token_id=self.tokenizer.pad_token_id,
            )
        elapsed = time.monotonic() - start
        new_tokens = output[0][inputs["input_ids"].shape[1] :]
        text = self.tokenizer.decode(new_tokens, skip_special_tokens=True).strip()
        return text, round(elapsed, 2)

    def extract(self, request: str) -> dict:
        raw_text, seconds = self.generate_raw(request)
        parsed = parse_extraction(raw_text)
        return {
            **parsed,
            "raw_text": raw_text,
            "seconds": seconds,
            "model": self.model_id,
            "adapter": self.adapter_dir,
        }


def _format_refusal(result: dict) -> str:
    problems = [p["message"] for p in result.get("problems", [])]
    header = result.get("error", {}).get("message", "The order draft could not be saved.")
    if problems:
        return header + "\n" + "\n".join(f"- {msg}" for msg in problems)
    return header


def run_extracted_order(extractor, ctx, request: str, history=None, fallback_fn=None) -> AgentResult:
    """Connect the fine-tuned Qwen3.5-4B extractor directly to deterministic restaurant tools.

    - Valid `order_draft` with known dishes + pickup time -> runs `check_availability` and
      `draft_order` locally (zero Groq API calls, deterministic safety enforcement).
    - Non-order intents (`menu_query`, `policy_query`, `draft_management`) or invalid JSON ->
      delegates cleanly to `fallback_fn(request)` when provided, or answers safely with 0 drafts.
    - Unknown off-menu dishes or missing pickup time -> refuses/asks clearly with 0 drafts.
    """
    extraction = extractor.extract(request)
    agent_steps = [
        {
            "agent": "qwen35_order_extractor",
            "role": "Fine-Tuned Qwen3.5-4B Extractor",
            "action": "extract_order",
            "status": "completed" if extraction["ok"] else "parse_error",
            "summary": (
                f"Intent '{extraction['order']['intent']}', "
                f"{len(extraction['order']['items'])} item(s), "
                f"pickup={extraction['order']['pickup_time'] or 'none'} ({extraction.get('seconds', 0)}s)."
                if extraction["ok"]
                else f"Extraction failed validation: {extraction['error']}"
            ),
            "tools_used": [],
            "handoff_to": "deterministic_order_tools" if extraction["ok"] else ("fallback_agent" if fallback_fn else None),
            "handoff_payload": json.dumps(extraction["order"], ensure_ascii=False) if extraction["ok"] else extraction.get("raw_text", ""),
            "notes": [extraction["error"]] if extraction.get("error") else [],
        }
    ]
    trace = []

    def finish(answer: str, stop_reason: str = "answer") -> AgentResult:
        messages = [
            SystemMessage("finetuned_extractor"),
            *(history or []),
            HumanMessage(request),
            AIMessage(content=answer),
        ]
        return AgentResult(
            answer=answer,
            trace=trace,
            messages=messages,
            stop_reason=stop_reason,
            agent_steps=agent_steps,
        )

    # 1. Malformed / schema-invalid extraction -> fallback or safe refusal
    if not extraction["ok"]:
        if fallback_fn is not None:
            fb = fallback_fn(request)
            fb.agent_steps = agent_steps + list(fb.agent_steps)
            return fb
        return finish(
            "I could not reliably parse your order details from that message, so no draft was saved. "
            "Please state the exact menu dishes, quantities, and pickup time (HH:MM)."
        )

    order = extraction["order"]

    # 2. Non-order intents -> hand off to conversational agent if available
    if order["intent"] != "order_draft":
        if fallback_fn is not None:
            agent_steps[0]["handoff_to"] = "fallback_agent"
            fb = fallback_fn(request)
            fb.agent_steps = agent_steps + list(fb.agent_steps)
            return fb
        return finish(
            f"Detected intent '{order['intent']}' rather than a direct pickup order draft, "
            "so no draft was created."
        )

    # 3. Off-menu / unknown items -> refuse safely (never silently drop items)
    if order["unknown_items"]:
        unknown_str = ", ".join(order["unknown_items"])
        return finish(
            f"Sorry, the following requested item(s) are not on our menu: {unknown_str}. "
            "No order draft was saved—please choose dishes from today's menu."
        )

    # 4. Missing dishes or missing pickup time -> ask before drafting
    if not order["items"]:
        if fallback_fn is not None:
            agent_steps[0]["handoff_to"] = "fallback_agent"
            fb = fallback_fn(request)
            fb.agent_steps = agent_steps + list(fb.agent_steps)
            return fb
        return finish("Please name the specific dishes you would like to order so I can prepare a draft.")

    if not order["pickup_time"]:
        names = ", ".join(f"{l['quantity']} × {l['name']}" for l in order["items"])
        return finish(
            f"I extracted {names}, but you did not specify a pickup time. "
            f"Please provide a pickup time between {ctx.pickup_open:%H:%M} and {ctx.pickup_close:%H:%M} "
            "so I can save your draft."
        )

    # 5. Deterministic live stock check
    avail_args = {"items": order["items"]}
    avail_res = tools.check_availability(ctx, order["items"])
    trace.append(
        {
            "agent": "qwen35_order_extractor",
            "tool": "check_availability",
            "path": tool_path("check_availability"),
            "args": avail_args,
            "result": avail_res,
        }
    )
    if not avail_res["ok"]:
        agent_steps.append(
            {
                "agent": "deterministic_order_tools",
                "role": "Order Tools",
                "action": "check_availability",
                "status": "error",
                "summary": f"Stock check failed: {avail_res['error']['code']}",
                "tools_used": ["check_availability"],
                "handoff_to": None,
                "handoff_payload": None,
                "notes": [avail_res["error"]["code"]],
            }
        )
        return finish(
            f"{avail_res['error']['message']} Availability could not be checked right now, "
            "so no draft was saved."
        )

    # 6. Deterministic draft_order enforcement (hours, serving day, labels, allergens, budget, stock)
    draft_args = {
        "items": order["items"],
        "pickup_time": order["pickup_time"],
        "required_labels": order["required_labels"] or None,
        "excluded_allergens": order["excluded_allergens"] or None,
        "budget_eur": order["budget_eur"],
    }
    draft_res = tools.draft_order(
        ctx,
        items=order["items"],
        pickup_time=order["pickup_time"],
        required_labels=order["required_labels"] or None,
        excluded_allergens=order["excluded_allergens"] or None,
        budget_eur=order["budget_eur"],
    )
    trace.append(
        {
            "agent": "qwen35_order_extractor",
            "tool": "draft_order",
            "path": tool_path("draft_order"),
            "args": draft_args,
            "result": draft_res,
        }
    )

    if not draft_res["ok"]:
        agent_steps.append(
            {
                "agent": "deterministic_order_tools",
                "role": "Order Tools",
                "action": "draft_order",
                "status": "refused",
                "summary": f"Draft refused: {draft_res['error']['code']}",
                "tools_used": ["check_availability", "draft_order"],
                "handoff_to": None,
                "handoff_payload": None,
                "notes": [draft_res["error"]["code"]],
            }
        )
        return finish(_format_refusal(draft_res))

    draft = draft_res["draft"]
    lines_md = "\n".join(
        f"- {line['quantity']} × {line['name']} — {line['line_total_eur']} EUR"
        for line in draft["lines"]
    )
    notes_md = f"\n\n**Customer notes:** {', '.join(order['notes'])}" if order["notes"] else ""
    agent_steps.append(
        {
            "agent": "deterministic_order_tools",
            "role": "Order Tools",
            "action": "draft_order",
            "status": "completed",
            "summary": f"Saved Draft #{draft['draft_id']} ({draft['subtotal_eur']} EUR) for {draft['pickup_time']}.",
            "tools_used": ["check_availability", "draft_order"],
            "handoff_to": None,
            "handoff_payload": None,
            "notes": [],
        }
    )
    return finish(
        f"Your pickup order draft is ready (**Draft #{draft['draft_id']}**, pickup today at **{draft['pickup_time']}**):\n\n"
        f"{lines_md}\n"
        f"- **Total: {draft['subtotal_eur']} EUR**"
        f"{notes_md}\n\n"
        "This is an order draft, not a placed order. Please confirm it yourself using the "
        "**Confirm** button in the app (no payment is taken here)."
    )


def main():
    parser = argparse.ArgumentParser(description="Extract a structured pickup order with local Qwen3.5-4B.")
    parser.add_argument("request", help="Customer request text")
    parser.add_argument("--model", default=DEFAULT_BASE_MODEL)
    parser.add_argument("--adapter", default=str(DEFAULT_ADAPTER_DIR), help="Path to LoRA adapter dir (or 'none')")
    args = parser.parse_args()

    adapter = None if args.adapter.lower() == "none" else args.adapter
    extractor = QwenOrderExtractor(model_id=args.model, adapter_dir=adapter)
    result = extractor.extract(args.request)
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
