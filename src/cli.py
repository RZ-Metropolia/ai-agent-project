"""Command-line chat with the restaurant order agent.

Run from the project root:
    python -m src.cli                     # Qwen on Groq (single agent)
    python -m src.cli --trace             # also show the tool calls
    python -m src.cli --no-rag            # disable the RAG policy tool (baseline)
    python -m src.cli --multi-agent       # run the multi-agent workflow
    python -m src.cli --extractor         # use local fine-tuned Qwen3.5-4B order extractor
    python -m src.cli --mode local        # local Qwen3.5-4B (needs a GPU)

The chat starts its own mock inventory API in the background. The MCP client starts the
MCP server when a draft is listed, cancelled, or confirmed.
"""

import argparse
import re
from dataclasses import replace

from src import app_logic
from src.agent import build_model, print_trace, run_agent
from src.agent_tools import make_tools
from src.config import load_context
from src.db import ensure_db
from src.finetuning import QwenOrderExtractor, run_extracted_order
from src.inventory_api import BackgroundServer
from src.inventory_client import InventoryClient
from src.multi_agent import build_multi_agent_models, run_multi_agent
from src.rag.pipeline import ensure_index


def main():
    parser = argparse.ArgumentParser(description="Chat with the restaurant order agent.")
    parser.add_argument("--mode", choices=["groq", "local"], default="groq")
    parser.add_argument("--trace", action="store_true", help="show the tool calls")
    parser.add_argument("--no-rag", action="store_true", help="disable the RAG policy tool")
    parser.add_argument("--multi-agent", action="store_true", help="use the multi-agent workflow")
    parser.add_argument(
        "--extractor",
        action="store_true",
        help="use local fine-tuned Qwen3.5-4B structured order extractor before falling back to chat",
    )
    args = parser.parse_args()
    include_rag = not args.no_rag

    context = load_context()
    if ensure_db(context.db_path):
        print(f"Created {context.db_path}")
    if include_rag:
        ensure_index(context.knowledge_dir, context.rag_index_path)
    model = (
        build_multi_agent_models(args.mode, include_rag=include_rag)
        if args.multi_agent
        else build_model(args.mode, include_rag=include_rag)
    )
    extractor = QwenOrderExtractor() if args.extractor else None

    with BackgroundServer() as server:
        ctx = replace(
            context, inventory=InventoryClient(server.url), session_id=app_logic.new_session_id()
        )
        tool_map = make_tools(ctx, include_rag=include_rag)
        workflow = "multi-agent" if args.multi_agent else "single-agent"
        if args.extractor:
            workflow += " + fine-tuned extractor"
        print(f"Service day: {ctx.service_date:%A %Y-%m-%d} ({workflow} mode).")
        print("Type 'confirm 1' to confirm draft 1 yourself, or 'quit' to stop.")
        history = []
        while True:
            try:
                request = input("\nYou: ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if request.lower() in {"quit", "exit"}:
                break
            if not request:
                continue
            # Confirming is the customer's own action, so it does not go through the model.
            confirm = re.fullmatch(r"confirm\s+#?(\d+)", request, flags=re.I)
            if confirm:
                print(app_logic.change_draft(ctx, "confirm", int(confirm[1]))[1])
                continue
            def fallback(req):
                if args.multi_agent:
                    return run_multi_agent(model, ctx, req, history=history, include_rag=include_rag)
                return run_agent(model, ctx, tool_map, req, history)

            if extractor is not None:
                result = run_extracted_order(extractor, ctx, request, history=history, fallback_fn=fallback)
            else:
                result = fallback(request)
            history = result.messages[1:]  # Without the system prompt.
            if args.trace:
                print_trace(result)
            print(f"\nAgent: {result.answer}")


if __name__ == "__main__":
    main()
