<!-- First Phase 3 gate attempt, flown 2026-12-21 on Kevin's machine: GeneralistV1
gate-v1-1..3 (full context) and GeneralistV4 gate-v4-1..3 (card set v3).
Judged under the gate criteria in force at the time (gate.py at bb59855). Kept
as the record of that attempt; the criteria were revised on 2026-12-22 and the
next attempt flies GeneralistV5 (docs/PLAN.md, Phase 3). Under the revised
criteria these runs still do not pass: gate-v4-1 stalled (outcome) and
gate-v4-1/2 repeated COPILOT's interphone acknowledgement (comms check). -->

# Phase 3 gate: NOT PASSED

| Criterion | Result | Detail |
|---|---|---|
| repeated runs | pass | 3 full-context and 3 card runs; at least 3 of each needed |
| configurations | pass | each run flown under the context policy of its group |
| comms check | FAIL | every net complete; each node acknowledged once, in order, with no extra traffic; failures: gate-v1-1/interphone, gate-v1-2/interphone, gate-v1-2/approach, gate-v1-3/interphone, gate-v4-1/interphone, gate-v4-2/interphone |
| idle turns | FAIL | card runs' idle turns [30, 45, 49] against the baseline's 37 |
| missed required actions | pass | none in the attention log |

## Card-only context against full context (means)

| Measure | Full context | Card | Change |
|---|---|---|---|
| Turns | 134.7 | 140.3 | +4% |
| Idle turns | 45.3 | 41.3 | -9% |
| Input tokens | 2,805,086.7 | 2,359,978.7 | -16% |
| Output tokens | 28,453.3 | 35,836.3 | +26% |
| Cache-read tokens | 2,139,520 | 2,028,658.7 | -5% |
| Prompt characters | 1,726,417 | 573,093 | -67% |
| Transmissions | 119 | 124.3 | +4% |
| Extra transmissions | 49 | 54.3 | +11% |
| Timeline holds | 1.3 | 1.7 | +25% |

## Runs

| Run | Config | Outcome | Turns | Idle | Input tokens | Transmissions | Extra | Comms check | Missed |
|---|---|---|---|---|---|---|---|---|---|
| gate-v1-1 | full | PARTIAL | 136 | 47 | 2,768,043 | 118 | +48 | interphone FAIL (extra: #40); approach ok | 0 |
| gate-v1-2 | full | PARTIAL | 158 | 49 | 3,740,164 | 147 | +77 | interphone FAIL (extra: #37); approach FAIL (extra: #43) | 0 |
| gate-v1-3 | full | COMPLETE | 110 | 40 | 1,907,053 | 92 | +22 | interphone FAIL (extra: #38); approach ok | 0 |
| gate-v4-1 | card | STALLED | 118 | 30 | 2,732,315 | 102 | +32 | interphone FAIL (repeat: COPILOT) (extra: #37, #43); approach ok | 0 |
| gate-v4-2 | card | PARTIAL | 152 | 45 | 2,290,028 | 139 | +69 | interphone FAIL (repeat: COPILOT) (extra: #16); approach ok | 0 |
| gate-v4-3 | card | COMPLETE | 151 | 49 | 2,057,593 | 132 | +62 | interphone ok; approach ok | 0 |

Extra transmissions are counted against the scripted nominal crew's 70 on this mission.
