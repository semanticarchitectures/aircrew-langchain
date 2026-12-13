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
| Now | time and phases, incoming traffic, overheard traffic | as under the mission-log policy |

Nothing in the handoff comes from the agent's own account of its turns. The
mission log is still recorded in state (for scoring and for the mission-log
policy), but it is not sent.
