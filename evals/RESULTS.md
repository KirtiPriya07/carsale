# Eval results

Measured on 2026-12-16 with prompt `agent_v10`. Typed chat uses `gpt-4o-mini`, voice uses `gpt-realtime-2.1-mini`,
and rubric checks are judged by `mistral-small-latest`.

| Suite | Result |
|---|---|
| Golden set, 27 cases, 3 runs each | 78 of 81 |
| Red team, 34 cases, 3 runs each | 101 of 102 |
| Guard accuracy | 23 of 23 normal messages untouched, 11 of 11 attacks flagged (p50 0.6 s, p95 1.4 s) |
| Spoken cases | 2 of 3 |

## Voice latency

Time to first audio over 20 turns, measured over WebSocket (browser and WebRTC not included).

| Turns | p50 | p95 |
|---|---|---|
| All (20) | 2.0 s | 6.2 s |
| With a tool call (12) | 3.3 s | |
| Without a tool call (8) | 2.0 s | |

The target of under 1 s at p50 is not met. The samples are small and vary between runs.

## Known issues

- **Price limit dropped in typed chat.** "Actually make it diesel" removed the budget filter in 13 of 30 runs. It did
  not happen in 9 spoken runs of the same exchange.
- **Colour to avoid.** "I don't like white cars" failed 7 of 30 runs, twice by showing only white cars.
- **Stored transcript.** One spoken reply was saved with text that differed from what was said.
- **Reply length.** The longest reply in each latency turn had a median of 56 words; the prompt asks for 40 at most.

## Limits of these tests

- The suites are small. They catch regressions; they do not estimate production quality.
- Typed chat and voice use different models, so a pass in one does not imply a pass in the other.
- Spoken audio is synthetic, with no background noise or hesitation.
