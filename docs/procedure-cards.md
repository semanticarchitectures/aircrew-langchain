# Procedure cards

A procedure card is the unit of work in the target design (PLAN §4.3): who runs a
procedure, the sequence, the responses expected, what completes it, and where it
comes from. A card set is one file, `procedures/<id>.cards.yaml`. Its id is part
of an agent type's manifest and the file's content is part of the type's
fingerprint, so changing a card means a new type version.

## Format

```yaml
card_set:
  id: airdrop_alpha_v1          # file name without .cards.yaml
  mission: airdrop-alpha        # the mission order id it is written for
  cards:
    - id: door-and-release
      name: Door open and release (two-agent control)
      run_by: aircraft-commander          # role id from the mission order
      phases: [dz_approach]               # scenario mission-phase ids, or [any]
      triggers:                           # optional: put the card in hand whatever its order
        kinds: [abort]                    #   message kinds
        priorities: [EMERGENCY]           #   message priorities
        patterns: ['\bABORT AIRDROP\b']   #   regexes on message bodies
      steps:
        - by: loadmaster
          do: Open the door only after the authorization; report "Cargo door open".
          tool: open_door                 # optional; must be in that role's tool set
          expect: {from: [aircraft-commander], response: ...}   # optional
      completion: [drop_resolved, door_closed]   # world conditions, all must hold; [] = recurring
      source:                             # knowledge document and exact section heading
        - {doc: AC_SOP, section: "5. AIRDROP AUTHORIZATION"}
      # or: representative: true, note: why there is no source
```

`procedures.cards.load_card_set` rejects a set with every problem listed:
unknown roles, a tool outside the step role's tool set, unknown conditions or
checklists, unknown phases, a missing source, or a cited section heading that
does not exist in the named knowledge document.

## Which card is in hand

For the seat's role in the current mission phase (`procedures/context.py`):

1. a card whose triggers match this turn's incoming traffic;
2. else the first card of the phase, in file order, whose completion is not met
   (recurring cards are never met);
3. else, when all of them are complete, the last of them (the turn is most
   likely the readback or relay that closes it);
4. else none.

A role takes part in a card if it runs it, does a step, or is expected to
respond. A step whose tool is a granted action is shown as done by the role that
holds the grant now, so a reassignment moves the step and the card with it.

## The turn prompt under the card policy

| Layer | Contents | From |
|---|---|---|
| Standing | callsign, agent id, role, position, nets, current authorized actions | roster, grant model |
| Procedure in hand | the card, with YOU on the seat's steps and each completion condition met or not | card set, world |
| Handoff | status of the role's cards this phase; recorded state (GO, clearances, checklists, CARP, door, authorizations, releases, holds, incapacitation, reassigned grants); the seat's traffic since the phase began (last 8); its refused actions this phase | world, message log, events |
| Now | time and phases, why the seat was woken if no traffic woke it, incoming traffic, overheard traffic | as under the mission-log policy; wake rules |

Nothing in the handoff comes from the agent's own account of its turns. The
mission log is still recorded in state (for scoring and for the mission-log
policy), but it is not sent.

## Card sets

| Set | Cards | Flown by |
|---|---|---|
| `airdrop_alpha_v1` | 12 | GeneralistV2, ScriptedNominalCardV1 |
| `airdrop_alpha_v2` | v1 plus `interphone-check` and `radio-check` (14) | GeneralistV3, ScriptedNominalCardV2 (`--crew scripted-card`) |

A card set file is never edited once a type flies it: a change is a new set and
a new type version.

## Wake rules

A seat flown under the card policy also takes a turn with no traffic when
(`graph/wake.py`, setting `wake_rules`, default on):

- **its procedure comes due**: the card in hand with no traffic is one its role
  runs, is not recurring, is not complete, and is not the card it last had in
  hand (a phase start, or the procedure before it completing);
- **a condition it had met is lost**: a completion condition of a card its role
  runs in this phase was met at its last turn and is not now.

The scheduler checks only when the crew is quiet and the clock is about to move,
and skips a seat the next timeline item will address anyway. Each wake is a
`wake` event, and the turn it produces records `wake` with the reasons, which
also open the NOW section of the prompt. Mission-log seats are never woken.

## One tool per action

A step's text asks for at most the one action its `tool` performs. Under the
card context policy an agent acts on the step's tool, so a step that names two
actions and carries one tool can drop the other: card set v2's ATC step
"Approve the flight plan and issue the IFR clearance" carried only
`issue_clearance`, and a live GeneralistV3 run stalled in PREFLIGHT because ATC
never called `approve_flight_plan`. Split such a step into one step per action.
`tool_mismatches()` (`procedures/cards.py`) finds steps whose text names an
action tool of the step's role that the step does not carry; card set v3 and
later must have none (`tests/test_cards_lint.py`).
