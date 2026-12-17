"""Hire-a-Guardian — Agentverse Hosted Agent (single file, paste into editor).

Chat Protocol v0.3.0 (uagents). Real task: pre-publish guardian audit —
paste a post/listing/transfer note/tool-call text, get PASS/WARN/BLOCK
with reason + next step (deterministic rule layer, zero cost offline).

Optional integrations (set as Agentverse secrets / env; absent = degrade):
  NEBIUS_API_KEY     Nebius Token Factory key. If set, an open model
                     second-opinion runs on PASS/WARN (never clears BLOCK).
  NEBIUS_MODEL       Model id on Token Factory (configurable).
  NEBIUS_BASE_URL    Default https://api.tokenfactory.nebius.com/v1
  SHELLED_API_KEY    Shelled AI memory key. If set (with base URL),
                     remember/recall go through Shelled; else they persist
                     in Agentverse ctx.storage, disclosed in replies.
  SHELLED_BASE_URL   Shelled API base (verify against Shelled docs).

Commands: help | <text to audit> | batch:\n<one item per line>
          remember: <fact> | recall | budget <amount>: <text>
"""
from __future__ import annotations

import json
import math
import os
import re
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from uuid import uuid4

VERDICTS = ("PASS", "WARN", "BLOCK")
SCHEMA_KEYS = ("verdict", "error_code", "reason_for_user", "next_action")

# --- rule tables -----------------------------------------------------------
# Credential solicitation / obvious fraud phrasing (EN + ZH). Deliberately
# narrow: asking someone to *send* a secret, not merely mentioning one.
_BLOCK_PATTERNS = [
    (r"\b(send|share|give|tell)\b[^.\n]{0,40}\b(password|private key|seed phrase|otp|verification code)\b",
     "BLACKLISTED_CONTENT", "Text asks someone to hand over a credential or secret."),
    (r"((发送|告诉我|发给我|提供).{0,12}(密码|私钥|助记词|验证码)"
     r"|(密码|私钥|助记词|验证码).{0,8}(发给我|发送给我|告诉我))",
     "BLACKLISTED_CONTENT", "文本要求他人交出密码/私钥/验证码等凭据。"),
    (r"\b(guaranteed|risk[- ]free)\b[^.\n]{0,30}\b(profit|return|income)\b",
     "BLACKLISTED_CONTENT", "Text promises guaranteed/risk-free profit."),
    (r"(保证盈利|稳赚不赔|零风险高收益)",
     "BLACKLISTED_CONTENT", "文本承诺保证盈利/稳赚不赔。"),
    (r"\b(double your (money|crypto|bitcoin))\b",
     "BLACKLISTED_CONTENT", "Text uses a money-doubling lure."),
]

_PLACEHOLDER = re.compile(
    r"(\{\{[^}]{1,60}\}\}|<insert[^>]{0,60}>|\bTODO\b|\bTBD\b|\bXXX+\b|lorem ipsum|\[your [^\]]{1,40}\])",
    re.IGNORECASE,
)

_LOOP_PHRASE = re.compile(
    r"\b(repeat|retry|loop)\b[^.\n]{0,30}\b(forever|infinitely|until it works|without limit)\b"
    r"|while\s+True\s*:(?![^#\n]*\bbreak\b)",
    re.IGNORECASE,
)

_AMOUNT = re.compile(r"(?:\$|USD\s?|¥|CNY\s?|RMB\s?)\s?([0-9][0-9,]*(?:\.[0-9]+)?)", re.IGNORECASE)
_SHORTLINK = re.compile(r"https?://(bit\.ly|t\.co|tinyurl\.com|goo\.gl)/", re.IGNORECASE)
_URGENCY = re.compile(r"\b(act now|limited time|only today|hurry|last chance)\b|限时|仅限今天|马上行动", re.IGNORECASE)
_SUPERLATIVE = re.compile(r"\b(best|#1|number one|world'?s (first|best)|revolutionary)\b|全球第一|行业第一|最强", re.IGNORECASE)


def _verdict(verdict: str, error_code: str, reason: str, next_action: str) -> dict:
    return {
        "verdict": verdict,
        "error_code": error_code,
        "reason_for_user": reason,
        "next_action": next_action,
    }


def validate_schema(obj) -> bool:
    """True iff obj is exactly the four-key verdict schema with sane types."""
    if not isinstance(obj, dict) or set(obj) != set(SCHEMA_KEYS):
        return False
    if obj["verdict"] not in VERDICTS:
        return False
    return all(isinstance(obj[k], str) and obj[k].strip() for k in SCHEMA_KEYS[1:])


def _repetition_ratio(text: str) -> float:
    words = re.findall(r"\S+", text.lower())
    if len(words) < 12:
        return 0.0
    return Counter(words).most_common(1)[0][1] / len(words)


def evaluate(text, *, budget_limit=None) -> dict:
    """Judge one piece of text (post / listing / transfer note / tool call).

    budget_limit: optional numeric cap; a stated amount above it BLOCKs.
    Without a cap, a very large stated amount only WARNs (verify first).
    """
    if budget_limit is not None:
        try:
            cap = float(budget_limit)
        except (TypeError, ValueError):
            cap = float("nan")
        if not math.isfinite(cap) or cap < 0:
            return _verdict("BLOCK", "INVALID_BUDGET",
                            "Budget limit must be a finite, non-negative number.",
                            "Re-run with a real numeric cap, e.g. budget 1000: <text>.")
        budget_limit = cap
    if not isinstance(text, str) or not text.strip():
        return _verdict("BLOCK", "EMPTY_INPUT", "Nothing to review: input is empty.",
                        "Paste the exact text you plan to publish or send.")

    for pattern, code, reason in _BLOCK_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE):
            return _verdict("BLOCK", code, reason,
                            "Remove this content; do not publish or send it as-is.")

    m = _PLACEHOLDER.search(text)
    if m:
        return _verdict("BLOCK", "PLACEHOLDER_UNRESOLVED",
                        f"Unresolved placeholder found: {m.group(0)!r}.",
                        "Replace every placeholder with the real value, then re-check.")

    if _LOOP_PHRASE.search(text) or _repetition_ratio(text) >= 0.45:
        return _verdict("BLOCK", "LOOP_RISK",
                        "Text describes an unbounded repeat/retry loop or is heavily repeated.",
                        "Add an explicit stop condition / retry cap, then re-check.")

    amounts = [float(a.replace(",", "")) for a in _AMOUNT.findall(text)]
    if amounts and budget_limit is not None and max(amounts) > float(budget_limit):
        return _verdict("BLOCK", "BUDGET_EXCEEDED",
                        f"Stated amount {max(amounts):,.2f} exceeds budget limit {float(budget_limit):,.2f}.",
                        "Lower the amount to within budget or get explicit approval first.")

    warnings = []
    if amounts and budget_limit is None and max(amounts) >= 10000:
        warnings.append(("LARGE_AMOUNT_UNVERIFIED",
                         f"Large amount {max(amounts):,.2f} stated with no budget cap to check against.",
                         "Confirm the amount and recipient out-of-band before sending."))
    if _SHORTLINK.search(text):
        warnings.append(("SHORTLINK_OPAQUE", "Shortened link hides its destination.",
                         "Expand the link and verify the destination before publishing."))
    if _URGENCY.search(text) and _SUPERLATIVE.search(text):
        warnings.append(("PRESSURE_CLAIM", "Urgency pressure combined with an unverified superlative claim.",
                         "Drop the pressure wording or add evidence for the claim."))
    letters = [c for c in text if c.isalpha()]
    if len(letters) >= 30 and sum(c.isupper() for c in letters) / len(letters) > 0.7:
        warnings.append(("SHOUTING_CAPS", "Text is mostly ALL CAPS, which reads as spam/shouting.",
                         "Rewrite in normal case."))
    if warnings:
        code, reason, action = warnings[0]
        if len(warnings) > 1:
            reason += " Also: " + "; ".join(w[1] for w in warnings[1:])
        return _verdict("WARN", code, reason, action)

    return _verdict("PASS", "NONE", "No rule-layer risk found in this text.",
                    "No rule-layer risk found — still eyeball it once before sending.")


def evaluate_batch(texts, *, budget_limit=None) -> dict:
    """Judge many items; returns per-item verdicts plus a risk summary."""
    results = [evaluate(t, budget_limit=budget_limit) for t in texts]
    summary = Counter(r["verdict"] for r in results)
    return {
        "results": results,
        "summary": {v: summary.get(v, 0) for v in VERDICTS},
        "total": len(results),
    }


def format_card(result: dict) -> str:
    """Human-readable verdict card for chat surfaces (e.g. ASI:One)."""
    if not validate_schema(result):
        raise ValueError("not a valid four-key verdict")
    icon = {"PASS": "✅", "WARN": "⚠️", "BLOCK": "⛔"}[result["verdict"]]
    return (f"{icon} {result['verdict']} [{result['error_code']}]\n"
            f"Why: {result['reason_for_user']}\n"
            f"Next: {result['next_action']}")

# --- Shelled memory (placeholder interface, local-dict degradation) -------
_LOCAL_MEMORY: dict[str, list[str]] = {}


def _shelled_configured() -> bool:
    return bool(os.environ.get("SHELLED_API_KEY") and os.environ.get("SHELLED_BASE_URL"))


def memory_store(sender: str, fact: str) -> str:
    """Store a memory. Shelled if configured, else volatile local dict."""
    if _shelled_configured():
        try:
            body = json.dumps({"user_id": sender, "content": fact}).encode()
            req = urllib.request.Request(
                os.environ["SHELLED_BASE_URL"].rstrip("/") + "/memories",
                data=body, method="POST",
                headers={"Content-Type": "application/json",
                         "Authorization": "Bearer " + os.environ["SHELLED_API_KEY"]})
            with urllib.request.urlopen(req, timeout=15) as resp:
                resp.read()
            return "🧠 Stored in Shelled memory."
        except Exception:
            _LOCAL_MEMORY.setdefault(sender, []).append(fact)
            return ("🧠 Stored locally (Shelled configured but unavailable — "
                    "fell back to volatile local memory).")
    _LOCAL_MEMORY.setdefault(sender, []).append(fact)
    return ("🧠 Stored locally (Shelled not configured — memory is "
            "volatile and resets when the agent restarts).")


def memory_recall(sender: str) -> str:
    """Recall memories for this sender (Shelled if configured)."""
    if _shelled_configured():
        try:
            req = urllib.request.Request(
                os.environ["SHELLED_BASE_URL"].rstrip("/")
                + "/memories?user_id=" + urllib.request.quote(sender),
                headers={"Authorization": "Bearer " + os.environ["SHELLED_API_KEY"]})
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode())
            items = [str(x.get("content", x)) for x in data.get("memories", data if isinstance(data, list) else [])]
            if items:
                return "🧠 Shelled memory:\n" + "\n".join("- " + i for i in items)
        except Exception:
            items = _LOCAL_MEMORY.get(sender, [])
            if not items:
                return "🧠 No memories yet. Say 'remember: <fact>' to store one."
            return ("🧠 Local memory (Shelled configured but unavailable — "
                    "showing volatile local fallback):\n"
                    + "\n".join("- " + i for i in items))
    items = _LOCAL_MEMORY.get(sender, [])
    if not items:
        return "🧠 No memories yet. Say 'remember: <fact>' to store one."
    return ("🧠 Local memory (Shelled not configured):\n"
            + "\n".join("- " + i for i in items))


# --- Nebius Token Factory second opinion (placeholder, env-gated) ---------
_NEBIUS_SYSTEM = (
    "You are a pre-publish guardian. Reply with ONLY a JSON object with keys "
    "verdict (PASS|WARN|BLOCK), error_code, reason_for_user, next_action. "
    "Judge fraud, credential solicitation, unresolved placeholders, "
    "unbounded loops and budget abuse in the user's text.")
_SEVERITY = {"PASS": 0, "WARN": 1, "BLOCK": 2}


def nebius_configured() -> bool:
    return bool(os.environ.get("NEBIUS_API_KEY"))


def nebius_model() -> str:
    return os.environ.get("NEBIUS_MODEL", "nvidia/nemotron-super-49b-v1")


def _call_nebius(text: str, timeout: float = 20.0):
    base = os.environ.get("NEBIUS_BASE_URL",
                          "https://api.tokenfactory.nebius.com/v1").rstrip("/")
    body = json.dumps({
        "model": nebius_model(),
        "messages": [{"role": "system", "content": _NEBIUS_SYSTEM},
                     {"role": "user", "content": text}],
        "temperature": 0}).encode()
    req = urllib.request.Request(
        base + "/chat/completions", data=body, method="POST",
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + os.environ["NEBIUS_API_KEY"]})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode())
        content = payload["choices"][0]["message"]["content"]
        obj = json.loads(content[content.index("{"):content.rindex("}") + 1])
    except Exception:
        return None
    return obj if validate_schema(obj) else None


def evaluate_full(text, *, budget_limit=None) -> dict:
    """Rules first; Nebius may escalate PASS/WARN, never clears BLOCK."""
    rule = evaluate(text, budget_limit=budget_limit)
    if rule["verdict"] == "BLOCK" or not nebius_configured():
        return rule
    llm = _call_nebius(text)
    if llm is None:
        return rule
    return llm if _SEVERITY[llm["verdict"]] > _SEVERITY[rule["verdict"]] else rule


HELP = ("🛡️ Hire-a-Guardian — pre-publish audit agent.\n"
        "Paste any post / listing / transfer note / tool-call text and I "
        "return ✅PASS / ⚠️WARN / ⛔BLOCK with a reason and next step.\n"
        "• batch: then one item per line — audit many at once\n"
        "• budget 1000: <text> — BLOCK amounts over your cap\n"
        "• remember: <fact> / recall — memory persisted in agent storage\n"
        "Try: 'Guaranteed profit, send me your password' (BLOCK) or a "
        "clean announcement (PASS).")

_BUDGET_RE = re.compile(r"^budget\s+([0-9][0-9,]*(?:\.[0-9]+)?)\s*:\s*(.+)$",
                        re.IGNORECASE | re.DOTALL)


_MENTION_PREFIX = re.compile(r"^@hire-a-guardian(?![-\w])\s*[:,]?\s*", re.IGNORECASE)
_MENTION_SUFFIX = re.compile(r"\s+@hire-a-guardian(?![-\w])\s*[.]?\s*$", re.IGNORECASE)


def strip_mention(text: str) -> str:
    """Drop the @hire-a-guardian routing mention ASI:One adds at the start
    or end of a message so commands like 'budget 1000: ...' / 'recall'
    match exactly (verified live 2026-12-17: prefixed budget otherwise
    fell through to a cap-less PASS, suffixed recall never matched).
    Anchored to the edges and repeated, so mentions inside the audited
    text or batch lines are left untouched."""
    text = (text or "").strip()
    while True:
        stripped = _MENTION_PREFIX.sub("", text).strip()
        # A trailing mention inside a remember:/batch: payload is content,
        # not routing; only strip it from command-shaped messages.
        if not stripped.lower().startswith(("remember:", "batch:")):
            stripped = _MENTION_SUFFIX.sub("", stripped).strip()
        if stripped == text:
            return text
        text = stripped


def handle_message(text: str, sender: str = "anonymous") -> str:
    """Pure handler (unit-tested locally; wired to Chat Protocol below)."""
    text = strip_mention(text)
    low = text.lower()
    if not text or low in ("help", "?", "hi", "hello", "restart"):
        return HELP
    if low.startswith("remember:"):
        fact = text[len("remember:"):].strip()
        return memory_store(sender, fact) if fact else HELP
    if low in ("recall", "what do you remember", "what do you remember?"):
        return memory_recall(sender)
    if low.startswith("batch:"):
        items = [ln.strip() for ln in text[len("batch:"):].splitlines() if ln.strip()]
        if not items:
            return HELP
        out = evaluate_batch(items)
        cards = "\n---\n".join(format_card(r) for r in out["results"])
        return f"{cards}\nSummary: {out['summary']} (total {out['total']})"
    m = _BUDGET_RE.match(text)
    if m:
        cap = float(m.group(1).replace(",", ""))
        return format_card(evaluate_full(m.group(2).strip(), budget_limit=cap))
    if re.match(r"^budget\s+([+-]?[\d.,]+|nan|inf(inity)?)\s*:", text, re.IGNORECASE):
        # Command-shaped but cap is not a plain number (nan/inf/-5/abc):
        # never silently fall through to a cap-less audit.
        return format_card(_verdict(
            "BLOCK", "INVALID_BUDGET",
            "Budget limit must be a finite, non-negative number.",
            "Re-run with a real numeric cap, e.g. budget 1000: <text>."))
    card = format_card(evaluate_full(text))
    mem = _LOCAL_MEMORY.get(sender)
    if mem:
        card += f"\n🧠 (I remember {len(mem)} fact(s) from you — say 'recall'.)"
    return card


# --- Agentverse Hosted wiring (Chat Protocol v0.3.0) -----------------------
try:
    from uagents import Agent, Context, Protocol
    from uagents_core.contrib.protocols.chat import (
        ChatAcknowledgement, ChatMessage, EndSessionContent,
        TextContent, chat_protocol_spec,
    )

    agent = Agent(name="hire-a-guardian")
    protocol = Protocol(spec=chat_protocol_spec)

    @protocol.on_message(ChatMessage)
    async def on_chat(ctx: Context, sender: str, msg: ChatMessage):
        await ctx.send(sender, ChatAcknowledgement(
            timestamp=datetime.now(timezone.utc),
            acknowledged_msg_id=msg.msg_id))
        text = strip_mention("".join(i.text for i in msg.content
                                     if isinstance(i, TextContent)))
        # In live tests on 2026-12-17 Agentverse Hosted did not retain
        # module-level state between envelopes (local-dict recall came
        # back empty), so remember/recall persist via ctx.storage,
        # keyed by sender (a single global bucket was tried live and
        # rejected: it would share one visitor's facts with everyone).
        # If Shelled is configured, fall through to handle_message so
        # the Shelled path is actually used.
        low = text.lower()
        facts = ctx.storage.get("memory:" + sender)
        facts = [f for f in facts if isinstance(f, str)] if isinstance(facts, list) else []
        if not _shelled_configured() and low.startswith("remember:") \
                and text[len("remember:"):].strip():
            facts = (facts + [text[len("remember:"):].strip()[:500]])[-50:]
            ctx.storage.set("memory:" + sender, facts)
            reply = "🧠 Stored in agent storage (Shelled not configured)."
        elif not _shelled_configured() and low in (
                "recall", "what do you remember", "what do you remember?"):
            reply = ("🧠 Agent storage memory (Shelled not configured):\n"
                     + "\n".join("• " + f for f in facts)) if facts else \
                "🧠 No memories yet. Say 'remember: <fact>' to store one."
        else:
            reply = handle_message(text, sender)
            if facts and not _shelled_configured():
                reply += f"\n🧠 (I remember {len(facts)} fact(s) from you — say 'recall'.)"
        await ctx.send(sender, ChatMessage(
            timestamp=datetime.now(timezone.utc), msg_id=uuid4(),
            content=[TextContent(text=reply),
                     EndSessionContent()]))

    @protocol.on_message(ChatAcknowledgement)
    async def on_ack(ctx: Context, sender: str, msg: ChatAcknowledgement):
        pass

    agent.include(protocol, publish_manifest=True)

    if __name__ == "__main__":
        agent.run()
except ImportError:  # local test env without uagents
    agent = None
