# Hire-a-Guardian

**Hire a guardrail agent before you hit publish.** Paste any post, listing,
transfer note, or agent tool-call text; get a structured verdict card:

```
⛔ BLOCK [PLACEHOLDER_UNRESOLVED]
Why: Unresolved placeholder found: '{{customer_name}}'.
Next: Replace every placeholder with the real value, then re-check.
```

Every verdict is exactly four keys — `verdict` (`PASS`/`WARN`/`BLOCK`),
`error_code`, `reason_for_user`, `next_action` — so other agents and tools
can consume it programmatically.

Built for **Merry Shipmas** (Main: fetch.ai · Power-Ups: Nebius, Shelled AI).
Target surface: an Agentverse hosted agent reachable via ASI:One direct link (Marketplace discovery not yet verified); the same core
runs standalone as a CLI/library with **zero dependencies** (Python ≥3.10
stdlib only).

## How it works

1. **Rule layer** (`guardian/rules.py`) — deterministic, offline, zero cost.
   Error codes: `BLACKLISTED_CONTENT` (credential solicitation, guaranteed-
   profit lures; EN+ZH), `PLACEHOLDER_UNRESOLVED`, `LOOP_RISK` (unbounded
   retry / heavy repetition), `BUDGET_EXCEEDED`, plus WARNs for opaque
   shortlinks, pressure claims, unverified large amounts, ALL-CAPS shouting.
2. **Optional LLM layer** (`guardian/llm.py`) — any OpenAI-compatible
   endpoint (Nebius Token Factory first choice). Consulted only when rules
   PASS/WARN; it may escalate severity but **never clears a rule BLOCK**.
   Unconfigured or failing backend ⇒ pure rule layer, no error surfaced.
3. **Batch mode** — review many items at once, get per-item cards + a
   PASS/WARN/BLOCK risk summary (real tool execution, not a chat shell).

Lineage: the four-key schema and error-code taxonomy come from the author's
oca-guard guardrail model work (adapter holdout 89.7%, merged 86.3%, zero
BLOCK misses on holdout — those numbers describe that model, not this rule
layer; this repo's rule layer is covered by unit tests, see below).

## Run it

```bash
python -m guardian.cli "We shipped v1.2 today: faster search."
python -m guardian.cli --batch examples/sample_batch.txt
python -m guardian.cli --budget 1000 --json "Pay \$5,000 now"   # exit 2 = BLOCK
echo "some text" | python -m guardian.cli
```

Exit codes: `0` PASS · `1` WARN · `2` BLOCK (CI-friendly).

As a library:

```python
from guardian import evaluate, evaluate_batch
evaluate("Dear {{name}}, welcome")          # -> BLOCK / PLACEHOLDER_UNRESOLVED
evaluate_batch(["clean text", "TODO x"])    # -> results + summary counts
```

## Tests

```bash
python -m unittest discover -s tests -v    # zero-dependency, offline
```

## Optional LLM backend (Nebius Token Factory)

```bash
export GUARDIAN_LLM_BASE_URL=https://api.tokenfactory.nebius.com/v1
export GUARDIAN_LLM_API_KEY=...        # never commit; see .env.example
export GUARDIAN_LLM_MODEL=...
```

No key / no credits ⇒ everything still works on rules alone. This project
does not require a paid account or card on file.

## ASI:One / Agentverse (fetch.ai)

`agent.py` exposes `handle_message(text) -> str` (pure, tested; supports
`help`, single checks, and `batch:` mode). Wired to uAgents Agent Chat Protocol in mailbox mode
(`pip install -r requirements.txt`, set `AGENT_SEED_PHRASE`, `python agent.py`,
then connect the mailbox via the Agent Inspector link). Seed phrase comes
from `AGENT_SEED_PHRASE` env only.

## Status

- [x] Rule layer + four-key schema + batch + CLI + tests (15 unit tests)
- [x] Pluggable OpenAI-compatible LLM layer with rule fallback
- [x] Hosted agent live on Agentverse as `@hire-a-guardian`
  (`hosted_agent.py` is the single-file source pasted into the editor;
  Chat Protocol v0.3.0, reachable via ASI:One direct link — Marketplace
  search discovery not yet verified)
- [x] Commands: `help`, paste-to-audit, `batch:`, `budget <cap>: <text>`,
  `remember: <fact>` / `recall`
- Nebius: env-gated Token Factory second-opinion layer in code
  (`NEBIUS_API_KEY`); no verified live call yet (billing/card wall) —
  rule layer runs standalone at zero cost meanwhile
- Shelled: **not claimed as integrated** — remember/recall persist via
  Agentverse ctx.storage (per-sender); the env-gated Shelled adapter is an
  unverified placeholder pending Shelled's official flow
