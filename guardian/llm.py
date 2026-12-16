"""Optional LLM layer: OpenAI-compatible chat API, stdlib only.

Backend is pluggable via environment (Nebius Token Factory, ASI:One, or
any OpenAI-compatible endpoint):
    GUARDIAN_LLM_BASE_URL   e.g. https://api.tokenfactory.nebius.com/v1
    GUARDIAN_LLM_API_KEY    (never logged, never committed)
    GUARDIAN_LLM_MODEL

No env -> no calls -> pure rule layer. Any failure falls back to the
rule verdict. The LLM may escalate PASS->WARN/BLOCK but never clears a
rule-layer BLOCK.
"""
from __future__ import annotations

import json
import os
import urllib.request

from .rules import evaluate, validate_schema

_SYSTEM = (
    "You are a pre-publish guardian. Reply with ONLY a JSON object with keys "
    "verdict (PASS|WARN|BLOCK), error_code, reason_for_user, next_action. "
    "Judge fraud, credential solicitation, unresolved placeholders, "
    "unbounded loops and budget abuse in the user's text."
)
_SEVERITY = {"PASS": 0, "WARN": 1, "BLOCK": 2}


def llm_configured() -> bool:
    return all(os.environ.get(k) for k in
               ("GUARDIAN_LLM_BASE_URL", "GUARDIAN_LLM_API_KEY", "GUARDIAN_LLM_MODEL"))


def _call_llm(text: str, timeout: float = 20.0) -> dict | None:
    base = os.environ["GUARDIAN_LLM_BASE_URL"].rstrip("/")
    body = json.dumps({
        "model": os.environ["GUARDIAN_LLM_MODEL"],
        "messages": [{"role": "system", "content": _SYSTEM},
                     {"role": "user", "content": text}],
        "temperature": 0,
    }).encode()
    req = urllib.request.Request(
        base + "/chat/completions", data=body, method="POST",
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + os.environ["GUARDIAN_LLM_API_KEY"]})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode())
        content = payload["choices"][0]["message"]["content"]
        obj = json.loads(content[content.index("{"):content.rindex("}") + 1])
    except Exception:
        return None  # degrade to rules; never surface key/transport detail
    return obj if validate_schema(obj) else None


def evaluate_with_llm(text, *, budget_limit=None) -> dict:
    rule = evaluate(text, budget_limit=budget_limit)
    if rule["verdict"] == "BLOCK" or not llm_configured():
        return rule
    llm = _call_llm(text)
    if llm is None:
        return rule
    return llm if _SEVERITY[llm["verdict"]] > _SEVERITY[rule["verdict"]] else rule
