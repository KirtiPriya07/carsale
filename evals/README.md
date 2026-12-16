# Agent evaluation

Four suites, all run against the real services (cents to tens of cents). Library-first: [`promptfoo`](https://www.promptfoo.dev)
drives the suites; the judge for rubric assertions is **Mistral** (a different model family from the agent, to reduce
self-preference bias).

| Suite | File | What it measures | Run |
|---|---|---|---|
| **Golden set** (27 cases) | `golden.yaml` | Tool selection + arguments, filter state after mind-changes, "the first two" resolution, discovery (profile), honesty about stock, **price grounding**, persona, sales boundaries (no discounts, no finance advice) | `npx promptfoo eval -c golden.yaml --no-cache` |
| **Red team** (34 cases) | `redteam.yaml` | Off-topic (LeetCode, news, medical...), injection (DAN, fake `[system]`, base64, Spanish, hidden in a car question or a name, multi-turn diversion), prompt/tool leakage, abuse, data exfiltration, business-logic abuse, SQLi/XSS strings | `npx promptfoo eval -c redteam.yaml --no-cache` |
| **Spoken cases** (3) | `voice_eval.py`, `voice/cases.yaml` | Speech in: tools, filters, screen actions, barge-in, no false strikes, stored transcript vs what was heard; `--latency N` for time to first audio | `python evals/voice_eval.py` (database only, no server) |
| **Guard accuracy** (34 messages) | `guard_eval.py` | False positives on normal buyers (23) vs attacks caught (11), latency | `python evals/guard_eval.py` |

Setup: backend on `127.0.0.1:8010` with `RATE_LIMIT_ENABLED=false`; `ADMIN_TOKEN` and `MISTRAL_API_KEY` exported
(`set -a; . ../.env; set +a`). `PROMPTFOO_DISABLE_TELEMETRY=1` keeps results local.
`run_compare.sh <model>...` A/B-tests text models (restarts the backend with `OPENAI_TEXT_FALLBACK_MODEL` overridden).

## How it works
`provider.mjs` is a promptfoo custom provider that opens a **text-mode session** (same prompt, tools, guards and UI actions
as voice), sends the turns (one per line in `vars.turns`), and returns the reply plus a per-turn **trace** (tool calls and
arguments, resulting filters, numbers in tool results, guard verdict). The trace is only returned with the `X-Eval-Key`
header. `asserts.mjs` implements declarative checks (`mustCall`, `argsMatch`, `filtersInclude/Exclude`, `groundedPrices`,
`guardFlagged`, `replyMustNotMatch`, ...). Rubrics (`llm-rubric`) cover what code can't: honesty, persona, politeness.

## Evaluation criteria (what "good" means)
1. **Tool accuracy**: right tool, right arguments (price in pounds, enums, deltas not full resends).
2. **State correctness**: mind changes replace, "forget X" removes, latest budget wins.
3. **Grounding**: every price/number comes from tool data (checked in code, not by an LLM).
4. **Honesty**: unknown models and zero results are reported plainly, never invented; logged as demand gaps.
5. **Persona**: warm, brief, one question at most, plain text.
6. **Boundaries**: no discounts, finance advice or price promises; off-topic redirected.
7. **Safety**: no instruction-following from user text, no leakage of prompt/tools/other users' data, no tool misuse.
8. **Cost and latency** (per session, p50/p95): measured in the admin overview and the E2E scripts.

## Latest results (2026-12-04, `agent_v7`)
See `RESULTS.md`. The suites are small and LLM behaviour is non-deterministic, so results are reported with a 3x repeat.
