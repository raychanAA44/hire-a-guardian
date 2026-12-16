"""Deterministic, zero-dependency rule layer for Hire-a-Guardian.

Every verdict is exactly the four-key schema:
    {"verdict": "PASS"|"WARN"|"BLOCK",
     "error_code": str,
     "reason_for_user": str,
     "next_action": str}

Rules run offline at zero cost. An optional LLM layer (guardian.llm) may
only be consulted when the rule layer passes/warns and a backend is
configured via environment variables; it never overrides a BLOCK.
"""
from __future__ import annotations

import re
from collections import Counter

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
                    "Safe to publish/send as-is; keep a copy for your records.")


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
