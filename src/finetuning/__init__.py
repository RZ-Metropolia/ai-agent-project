"""LoRA fine-tuning, structured order extraction, and evaluation for Qwen/Qwen3.5-4B (PBI-17)."""

from src.finetuning.extractor import (
    DEFAULT_ADAPTER_DIR,
    DEFAULT_BASE_MODEL,
    QwenOrderExtractor,
    adapter_available,
    run_extracted_order,
)
from src.finetuning.schema import (
    CANONICAL_ALLERGENS,
    CANONICAL_DISHES,
    CANONICAL_LABELS,
    EXTRACTION_SYSTEM_PROMPT,
    ExtractedOrder,
    parse_extraction,
    score_extraction,
)

__all__ = [
    "CANONICAL_ALLERGENS",
    "CANONICAL_DISHES",
    "CANONICAL_LABELS",
    "DEFAULT_ADAPTER_DIR",
    "DEFAULT_BASE_MODEL",
    "EXTRACTION_SYSTEM_PROMPT",
    "ExtractedOrder",
    "QwenOrderExtractor",
    "adapter_available",
    "parse_extraction",
    "run_extracted_order",
    "score_extraction",
]
