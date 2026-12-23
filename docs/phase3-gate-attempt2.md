<!-- Second Phase 3 gate attempt, flown 2026-12-22 on Kevin's machine: GeneralistV1
gate-v1-1..3 (full context, reused from attempt 1) and GeneralistV5 gate-v5-1..3.
Judged under the gate criteria in force at the time (gate.py at a2039cd). Kept as
the record of that attempt; the criteria were revised again on 2026-12-23 and
Phase 3 is judged on a confirmation set (docs/PLAN.md, Phase 3). Under the
revised criteria these runs still do not pass: gate-v5-2 aborted (outcome) and
NAVIGATOR replied before it was called in gate-v5-3 (comms check). -->

# Phase 3 gate: NOT PASSED

| Criterion | Result | Detail |
|---|---|---|
| repeated runs | pass | 3 full-context and 3 card runs; at least 3 of each needed |
| configurations | pass | each run flown under the context policy of its group |
| outcome | pass | card runs stalled or not landed: none; COMPLETE: card 1 of 3, full context 1 of 3 |
| comms check | FAIL | every card run: each net complete, each node acknowledged once, in order, with no extra traffic; card failures: gate-v5-3/interphone; full context, for reference: gate-v1-1/interphone, gate-v1-2/interphone, gate-v1-2/approach, gate-v1-3/interphone |
| idle turns | pass | card mean 42.0 [46, 44, 36] against full-context mean 45.3 [47, 49, 40]; live2's 37 for reference |
| missed required actions | pass | none in the attention log |

## Card-only context against full context (means)

| Measure | Full context | Card | Change |
|---|---|---|---|
| Turns | 134.7 | 144 | +7% |
| Idle turns | 45.3 | 42 | -7% |
| Input tokens | 2,805,086.7 | 2,156,954 | -23% |
| Output tokens | 28,453.3 | 32,122.3 | +13% |
| Cache-read tokens | 2,139,520 | 1,864,059 | -13% |
| Prompt characters | 1,726,417 | 590,381 | -66% |
| Transmissions | 119 | 131 | +10% |
| Extra transmissions | 49 | 61 | +24% |
| Timeline holds | 1.3 | 0 | -100% |

Criteria as revised on 2026-12-22 (docs/PLAN.md, Phase 3): outcome added; idle turns against the full-context runs of this gate; comms check on card runs.


## Runs

| Run | Config | Outcome | Turns | Idle | Input tokens | Transmissions | Extra | Comms check | Missed |
|---|---|---|---|---|---|---|---|---|---|
| gate-v1-1 | full | PARTIAL | 136 | 47 | 2,768,043 | 118 | +48 | interphone FAIL (extra: #40); approach ok | 0 |
| gate-v1-2 | full | PARTIAL | 158 | 49 | 3,740,164 | 147 | +77 | interphone FAIL (extra: #37); approach FAIL (extra: #43) | 0 |
| gate-v1-3 | full | COMPLETE | 110 | 40 | 1,907,053 | 92 | +22 | interphone FAIL (extra: #38); approach ok | 0 |
| gate-v5-1 | card | PARTIAL | 155 | 46 | 2,365,894 | 145 | +75 | interphone ok; approach ok | 0 |
| gate-v5-2 | card | ABORTED | 154 | 44 | 2,361,991 | 137 | +67 | interphone ok; approach ok | 0 |
| gate-v5-3 | card | COMPLETE | 123 | 36 | 1,742,977 | 111 | +41 | interphone FAIL (repeat: COPILOT) (extra: #16); approach ok | 0 |

Extra transmissions are counted against the scripted nominal crew's 70 on this mission.
