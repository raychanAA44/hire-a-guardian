"""Fetch.ai / ASI:One entry point.

handle_message() is pure and unit-tested. main() wires it to uAgents
Agent Chat Protocol in mailbox mode so no public endpoint is needed.

API surface and Agentverse registration fields must be re-checked against
the live docs + the Merry Shipmas in-app requirement checklist before
"""
from __future__ import annotations

import os

from guardian.llm import evaluate_with_llm
from guardian.rules import evaluate_batch, format_card

HELP = ("Hire-a-Guardian: paste any post / listing / transfer note / tool-call "
        "text and I return PASS / WARN / BLOCK with a reason and next step. "
        "Batch mode: start with 'batch:' then one item per line.")


def handle_message(text: str) -> str:
    text = (text or "").strip()
    if not text or text.lower() in ("help", "?", "hi", "hello"):
        return HELP
    if text.lower().startswith("batch:"):
        items = [ln.strip() for ln in text[len("batch:"):].splitlines() if ln.strip()]
        if not items:
            return HELP
        out = evaluate_batch(items)
        cards = "\n---\n".join(format_card(r) for r in out["results"])
        return f"{cards}\nSummary: {out['summary']} (total {out['total']})"
    return format_card(evaluate_with_llm(text))


def main() -> None:  # pragma: no cover - needs uAgents + Agentverse account
    try:
        from uagents import Agent, Context, Protocol
        from uagents_core.contrib.protocols.chat import (
            ChatAcknowledgement, ChatMessage, EndSessionContent,
            TextContent, chat_protocol_spec,
        )
    except ImportError:
        raise SystemExit(
            "uagents not installed. Rule layer works standalone:\n"
            "  python -m guardian.cli \"your text\"\n"
            "For ASI:One: pip install -r requirements.txt, "
            "set AGENT_SEED_PHRASE, then run again.")
    seed = os.environ.get("AGENT_SEED_PHRASE")
    if not seed:
        raise SystemExit("Set AGENT_SEED_PHRASE in the environment (never commit it).")
    from datetime import datetime, timezone
    from uuid import uuid4
    agent = Agent(name="hire-a-guardian", seed=seed, port=8001,
                  mailbox=True, publish_agent_details=True)
    protocol = Protocol(spec=chat_protocol_spec)

    @protocol.on_message(ChatMessage)
    async def on_chat(ctx: Context, sender: str, msg: ChatMessage):
        await ctx.send(sender, ChatAcknowledgement(
            timestamp=datetime.now(timezone.utc),
            acknowledged_msg_id=msg.msg_id))
        text = "".join(i.text for i in msg.content if isinstance(i, TextContent))
        await ctx.send(sender, ChatMessage(
            timestamp=datetime.now(timezone.utc), msg_id=uuid4(),
            content=[TextContent(text=handle_message(text)), EndSessionContent()]))

    @protocol.on_message(ChatAcknowledgement)
    async def on_ack(ctx: Context, sender: str, msg: ChatAcknowledgement):
        pass

    agent.include(protocol, publish_manifest=True)
    agent.run()


if __name__ == "__main__":
    main()
