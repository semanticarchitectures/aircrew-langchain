# Design decisions and development plan

**Status:** v0.2, 2026-11-06. Section 2 records decisions Kevin made in the
design discussion of 2026-10-04. Section 3 records positions Claude proposed that
were not objected to but not explicitly confirmed. Section 6 lists what is still
open. Phases 0 to 2 are built and Phase 3 is in progress; Section 5 says what each
delivered and what was decided while building it. Phases 4 and 5 are not built.

This repository is a component of the Acquisition Knowledge System. Its Phases
1 and 2 gate AKS milestone D1, and Phases 3 to 5 gate D2.

## 1. Where the project stands

The LangGraph rebuild works end to end: a governed envelope (the graph owns the
clock, turn order, timeline gates and authority checks) around five agents that
decide what to say and do. 108 tests pass. Two live runs exist on Claude Sonnet 4.6:

| Run | Result | Turns | Input tokens | Cost |
|---|---|---|---|---|
| live1 | Drop called 4 min early, 0 of 5 delivered (re-scored) | 102 | 1.79M | about $3 (estimate) |
| live2 | Drop on target, 5 of 5 delivered, no findings | 102 | 1.77M (78% cached) | $1.88 to $2.17 |

Three measured facts from live2 drive this plan:

- Every model call carries the full role prompt, tool set and the agent's whole
  mission log. Input per call roughly doubled over the flight (about 5-6k tokens
  early, 8-12k late).
- 37 of 102 turns ended with the agent silent and no action taken. Those turns
  cost 317k input tokens, about 18% of the run.
- A doctrine audit found nothing in either run traceable to published doctrine,
  and both runs contained assertions with no basis in recorded state (live2:
  "clear of Romeo-4" while inside it; "no terrain conflicts" with no terrain data).

## 2. Decisions made

### Mission and context

1. **First mission.** ENSIM Mission 1 (Hickam-Luzon humanitarian airdrop).
2. **What agent context is.** Information about the enterprise, the mission and
   the agent's role, plus role- and mission-specific material that includes the
   results of earlier simulations.
3. **Rehearsals.** Earlier simulation runs act as mission rehearsals. Agents use
   them as validated examples of what is expected, and for awareness of
   situations that can occur. They are a guide, not lines to recite.
4. **Shared examples.** For a team, the same examples are shared by all members.
5. **Context is scoped.** Context is managed by mission, phase and situation, and
   the aim is to optimize it for each. An agent does not hold the whole mission
   in context all the time.
6. **Procedures and sleep.** An agent reads the mission plan, takes part in a
   procedure, and sleeps until its next action in the plan or until conditions
   change. The initial comms check is the reference example: the station running
   the check validates comms with each node on the net and each node acknowledges.

### Identity

7. **Roster from the mission order.** The mission order defines the roster. Every
   agent has a unique id and a role defined there.
8. **The id names a configuration.** Ids persist across runs so that different
   configurations (model version, context management) can be compared across
   simulations.
9. **Id form.** `<Type>V<version>.Instance<n>`, for example
   `LoadMasterV4.Instance2`: Kevin's "LoadMasterVersionX.InstanceN", and the form
   the AKS `decision-traces` spec uses for `decidedBy`. Role-specific agent types
   have processing and context optimized for a role, and several instances of one
   version can run in a large simulation. A general capability set assigned to a
   role is also a valid type.

### Authorization

10. **Role-based grants.** Each agent has an identity and a set of authorizations
    granted by its role. Authorizations are meaningful as actions: the loadmaster
    operates the cargo equipment, so holds the grants needed to command it.
11. **Tools are visible to the crew.** Crew agents see the crew's tools; the
    authority checks decide what succeeds.
12. **The commander can reassign grants.** In some circumstances the commander may
    take authorizations from one crew member and give them to another, for
    example from the loadmaster to the copilot.
13. **Two-agent control stays in place.** No reassignment may leave one agent
    holding both the approval and the execution of a two-agent-controlled action
    (today: door opening and bundle release). Read strictly: no emergency
    exception. See open item 6.

### Deferred

14. **Fast pre-filter.** Each agent gets a fast pre-filter that listens to every
    message and event and classifies it for the agent's main model, on the model
    of fast and slow thinking. A classifier model such as Jev is the candidate.
    Discussion deferred; the design leaves a seam for it (Section 4.4).

## 3. Proposed, not yet confirmed

- **Validation is per phase segment, not per run.** A segment becomes an example
  only if the phase ended in the right state, every statement about the world
  matches recorded state, and it is signed off.
- **Instruments outrank examples.** A shared example never overrides a reading.
- **Held-out situations.** At least one situation appears in no example, so runs
  measure judgment and not recall.
- **Mission order and scenario are separate files.** Agents may read the order.
  Hazards and injected faults stay in the scenario, which agents never see.
- **Three checks on every action.** Standing grant, required approval, equipment
  state. A refusal names the check that failed.
- **Four kinds of grant.** Operate (command a system), decide (gate another
  agent's action), communicate (transmit on a net), read (see information).
- **Limits on reassignment.** Only among roles that report to the commander; the
  commander's own decisions and anything held off the aircraft do not transfer;
  the receiving station must have a control for the system; appropriateness is
  scored, not blocked.
- **The procedure card and monitoring duty move with a grant.**
- **A version is a manifest.** Model pin, context policy, card set, filter rules
  and tool set, changed one component at a time where possible.
- **No memory carries across runs on an id.**
- **A generalist baseline type runs in every seat** as the reference to beat.
- **Every grant and card carries a source** or is marked "representative".

## 4. Target design

### 4.1 Mission order

Built in Phase 1; the format is in [`mission-order.md`](mission-order.md). One
file per mission, readable by agents: roster (id, role, callsign, duty
position), nets (control station, members), route, cargo, planned times.
Validated before a run against a pinned snapshot of ENSIM's operating model plus
a local supplement: every role must exist, every net member's role must have a
link to that system, every agent type must be qualified for its role. What
passes only because of the supplement is listed as representative in the
validated order and in every scorecard.

### 4.2 Authorization

Actions belong to systems; roles operate systems; the mission order seats agents
in roles. Grants are mission state: recorded, checkpointed and replayable. The
commander's reassignment action records grantor, grantee, scope, time and
reason, is announced on the interphone automatically, and wakes both agents.

ENSIM supplies four `Operates` relations (including loadmaster to the CDS release
mechanism) and the reports-to chain. Its `authorities` field is empty for 13 of
14 roles and its systems have no command sets, so most grants originate in this
project and are marked accordingly.

### 4.3 Procedures and context

The unit of work is a procedure with a card: who runs it, the sequence, expected
responses, completion condition, source. A turn's context is the agent's standing
layer, the card for the procedure in hand, and a handoff derived by the graph
from recorded state. The full mission log is no longer sent every turn.

### 4.4 Attention step

One step per agent between every message or event and that agent's turn. It
returns ignore, note, routine response, or wake the main model. Version 1 is
rules in code. Every classification is logged so that misses can be counted.
A classifier model can replace the rules later without other changes.

### 4.5 Examples and evaluation

Examples are extracted from scored runs by phase segment, checked, and stored in
a versioned library keyed by mission type, phase and role. The evaluation harness
adds configuration as a dimension, swaps one seat at a time, forks from a
checkpoint just before the phase under test, and repeats each cell.

## 5. Development plan

Each phase ends with a gate that must pass before the next begins. Phases 1 to 4
are built on the existing scenario, because that is where a baseline exists.
Mission 1 follows in Phase 5 (see open item 5).

**Phase 0. Baseline.** Done. On 2026-10-05 the Mac copy was brought up to date
and the project put under version control at
`semanticarchitectures/Aircrew-LangChain`. On 2026-11-06 live2 was recorded as
the baseline of configuration `GeneralistV1` in every seat:
`baselines/GeneralistV1/live2/` holds its scorecard, messages, events and a
`baseline.json` with the roster, the configuration fingerprint and the caveats.
*Gate:* all tests pass; the baseline record exists. Passed.

**Phase 1. Mission order and identity.** Mission-order schema and loader. Split
the current scenario into order and scenario. Build the graph from the roster.
Separate id, role and callsign throughout; key authority by role. Store the
roster and version manifests in every run record. Validate orders against the
ENSIM snapshot.
*Gate:* the existing mission runs from an order with unchanged scripted
scorecards; a run with two loadmaster instances works; an invalid order is
rejected with the reason.

*Built (2026-11-06, branch `phase-1/mission-order`).* Gate passed:

- Unchanged scorecards: the five scripted cases (nominal, abort, rogue, eager,
  party line) give scorecards identical to Phase 0, except for the new
  `roster` section. Their message logs, events and agent memories were also
  compared and are identical apart from the added identity fields. The Phase 0
  scorecards are kept in `tests/fixtures/phase0/` and checked by a test.
- Two loadmasters: `scenarios/airdrop_alpha_two_loadmasters.order.yaml` adds
  `LOAD 2`. The scripted mission completes with 5 of 5 delivered; history, fork
  and injects to `LOAD 2` work.
- Invalid orders are rejected with every reason at once (`OrderError.problems`).

Decided while building, within the decisions above:

- **Graph nodes, inboxes and agent memory are keyed by callsign, one per seat.**
  The agent id is attached wherever something is attributed: world actions
  (`agent_id` and `role` in every journal entry), messages (`sender_id`), turns,
  LangSmith metadata, and the run's roster. Swapping the agent in a seat therefore
  changes no routing, and saved runs stay readable.
- **Authority is keyed by role.** `PERMISSIONS` and the gate owners in
  `CONDITIONS` name role ids. The world resolves an actor's agent id to its seat
  and role; the graph binds the id, so a model cannot choose it.
- **Role ids are ENSIM's.** `aircraft-commander`, `copilot`, `loadmaster` and
  `air-traffic-controller` exist in ENSIM at `aa7b714`. `navigator` does not, so
  it is defined in `operating_model/local.yaml` and reported as representative.
  So are three communication links ENSIM lacks (copilot on the intercom and the
  radio, navigator on the intercom).
- **The order is this project's format.** ENSIM's step 6 artifact ("Mission
  tasking") has a name and no content, so ENSIM does not emit orders yet. The
  format is offered as input to the AKS simulation-interface decision due
  2027-01-31.
- **A scripted crew is recorded as what flew.** `--crew scripted` turns
  `GeneralistV1.Instance4` into `ScriptedNominalV1.Instance4` and records the id
  it was ordered as. A model given on the command line or in the environment is
  recorded as an override of the type's model.
- **`GeneralistV1` is fingerprinted.** A hash of its prompt templates, tool
  schemas, model and middleware is pinned in `agents/types.py` and checked by a
  test. The same hash comes out of `d320516`, the code live2 flew, so the
  baseline describes this configuration. Editing a prompt or a tool description
  fails the test until a new version is added.
- **Forks may change the crew; resumes may not.** A fork rebinds the seats and
  records a `crew_bound` event, which is how one configuration will be compared
  with another from the same checkpoint. Resuming a run with a different crew is
  refused.
- **live1 is not a `GeneralistV1` result.** It flew before the drop-accuracy
  change altered what two tools return.

Known limits, carried to later phases:

- **The crew cannot command the descent to drop altitude; it can now see it
  (2026-12-23).** The aircraft follows the scripted profile and no tool
  commands a descent, by design: the graph owns the sim clock. A crew that
  expected to descend sooner saw "no descent registering" and aborted
  (gate-v5-2). `get_aircraft_state` now reports `next_phase_change` (the phase,
  the planned minute with any hold slip, minutes away) and a note that nothing
  commands it. No tool or guard changed, so scripted scorecards are unchanged.
  The instruments changed for both context policies, so the Phase 3
  confirmation runs fly both configurations (V1 and V5) after this change.
- **B-03 released about 4 minutes before the CARP, 9 NM short,** in gate-v1-1,
  v1-2, v4-2 and v5-1: both context policies, so not a card-context effect.
  Cause, from the code (the recorded runs are on the Mac and not yet re-read):
  the release guard accepts any release on the drop run (from T+60) while the
  window opens at the CARP (T+64), so the early release follows COMMANDER
  authorizing at drop-run entry. `authorize_airdrop` returned only
  `drop_authorized`, with no timing at the decision. It now returns
  `release_timing` and, outside the window, a warning. The guard is unchanged:
  releasing early stays a crew error the scorecard counts, not a refusal. Open:
  confirm in the recorded runs that COMMANDER authorized at drop-run entry.

- `GeneralistV1`'s prompts and tool descriptions name the standard callsigns. An
  order with other callsigns runs, but its agents are told the old names. A
  roster-aware prompt set is a new type version.
- Standard calls addressed to a role go to the first seat holding it (the
  loadmaster's door and drop authorizations go to `LOADMASTER`, not `LOAD 2`).
  Duty positions are recorded but do not yet change who receives what.
- Grants are not yet reassignable, and roles are not yet linked to the systems
  they operate. Both are Phase 2.

**Phase 2. Authorization.** Grant model and the three checks. Action to system
to role. All crew tools visible to all crew agents; current grants shown each
turn. Reassignment action with its limits and the two-agent-control rule. A
loadmaster-incapacitated fault.
*Gate:* out-of-role attempts are refused and counted per agent; a reassignment
survives checkpoint replay; any reassignment that would give one agent both keys
is refused; the scripted incapacitation case completes with the copilot
releasing under the commander's approval.

*Built (2026-12-11, branches `phase-2/*`, merged to `main`).* Gate passed. The
four gate clauses are verified as one group in `tests/test_phase2_gate.py`, one
test per clause mapped to the wording above:

- Out-of-role attempts are refused with rule `role_authority` and counted in
  `world.out_of_role_attempts` per agent id, not globally.
- A reassignment survives a SQLite-checkpoint round-trip: the test persists a
  run with `open_checkpointer`, reloads its state with `state_at`, and confirms
  a reassignment applied to the reloaded world holds through a dump/validate
  cycle (`grant.baseline` flips to `False`).
- A reassignment that would leave one agent holding both keys of a dual-key pair
  is refused with rule `two_agent_control`; the grant is unchanged.
- The loadmaster-incapacitated case completes: the incapacitated seat's action
  is refused with rule `incapacitated`, the commander reassigns `execute_airdrop`
  to the copilot, and the copilot releases under the commander's `authorize_airdrop`
  — two-agent control preserved (authorize and execute held by different roles).

Scripted scorecards are unchanged from Phase 0/1, and authorization decisions
are now emitted as pinned-schema decision traces (`src/airdrop_alpha/traces/`),
one `trace:aircrew-langchain/<run>/<n>` id per decision in run state.
Follow-up (2026-12-12, umbrella `decision-traces` tasks 4–5): with LangSmith
tracing on, each trace's `runRef.langsmith` names its turn's LangSmith run; a
trace that cannot be written raises `TraceRecordingError`, the turn commits
nothing, and the run ends with status `trace_recording_failed` and a
`trace_record_failed` event naming the decision and the cause.

**Phase 3. Procedures, cards and sleep: the comms check.** Procedure cards,
per-turn context assembly, graph-derived handoff, attention step (rules), wake
rules. Add the comms check to the mission.
*Gate:* each node acknowledges once, in order, with no extra traffic; over
repeated live runs, card-only context is compared with full context on turns,
tokens and extra transmissions; idle turns fall below the baseline's 37 of 102;
the attention log shows no missed required action.

*Gate as revised 2026-12-22,* after the first attempt (see "Found flying the
gate" below): no card run stalls or fails to land, and card runs complete the
mission at least as often as the full-context runs; every *card* run passes
the comms check (full-context runs reported for reference); the card runs'
mean idle turns fall below the mean of the full-context runs flown for the
same gate (live2's 37 reported for reference); the attention log shows no
missed required action.

*Gate as revised again 2026-12-23,* before the confirmation runs: a card run
also fails the outcome criterion by ending ABORTED or otherwise without at
least a PARTIAL delivery; and the comms check counts only check traffic (a
member's second reply, a reply before the member is called, the station
calling a member again), reporting other traffic on the net while the check
runs instead of failing it. The confirmation set is three new GeneralistV5
runs judged against these criteria, with the three gate-v1 runs reused.

*In progress (branches `phase-3/*`).*

- **PR 1, attention step** (merged, #8): `graph/attention.py`, called from the
  scheduler before each turn; setting `attention_step`, default on. Addressed
  traffic always wakes the model: suppressing group-broadcast turns stalled the
  scripted mission, because recipients owe readbacks by role.
- **PR 2, procedure cards and card-scoped context.** Card model, loader and
  checks in `procedures/cards.py`; card set `procedures/airdrop_alpha_v1.cards.yaml`
  (12 cards, each citing the knowledge sections it follows); format in
  [`procedure-cards.md`](procedure-cards.md). Under the `card` context policy a
  turn carries the standing layer, the card in hand and a handoff derived from
  recorded state, not the mission log (`procedures/context.py`,
  `graph/crew.py`). The scripted crew flies the mission on cards with identical
  transmissions and scorecard and 42% fewer turn-prompt characters (246k
  against 425k over 84 turns; the system prompt is the same under both).
- **PR 3, the comms check and wake rules.** The comms check is part of the
  mission for every crew (MISSION_BRIEF_ALPHA 9.1): after engine start COMMANDER,
  interphone net control, calls COPILOT, NAVIGATOR and LOADMASTER in turn and
  each acknowledges once; then COPILOT runs a radio check with Alpha Approach and
  ATC answers once. Takeoff now requires `interphone_check` and `radio_check`.
  Calls and acknowledgements are recognised from posted traffic
  (`World.observe_transmissions`) and journalled as `comms_check_call` and
  `comms_check_ack` with an `in_order` flag. Card set `airdrop_alpha_v2` adds
  the `interphone-check` and `radio-check` cards; GeneralistV3 flies it. Wake
  rules (`graph/wake.py`, setting `wake_rules`) wake a card-policy seat with no
  traffic when a procedure it runs comes due or a condition it had met is lost.
- **PR 4, the Phase 3 gate.** `airdrop gate` (`gate.py`) reads recorded runs
  and checks the gate; it never calls a model. `scenarios/airdrop_alpha_v3.order.yaml`
  seats GeneralistV3 so the card configuration can be flown live. Rehearsed on
  scripted runs of both configurations (passes). **Not yet passed:** the
  repeated live runs it compares have not been flown (README, "The Phase 3
  gate").

Decided while building PR 2:

- **Context policy belongs to the agent type, not to a scenario setting.**
  Decision 8 makes context management part of what an id names, so the card
  policy is a new version, `GeneralistV2`: V1's model, role prompts, tools and
  middleware, with the card policy, card set `airdrop_alpha_v1` and a protocol
  text that describes the new context. Its fingerprint covers the card-set file,
  so editing a card needs a new version. `GeneralistV1` and its fingerprint are
  unchanged, and the gate comparison is V1 against V2 in the same seats.
- **The mission log is still recorded** under the card policy; it is not sent.
- **Steps follow grants.** A step whose tool is a granted action is shown as done
  by the role holding the grant now. This builds the Section 3 proposal that the
  card moves with a grant; monitoring duty does not move yet.
- **The scripted crew's record is the handoff.** Its rules that test what was
  "logged" read the handoff under the card policy, never the card, so a tool
  named on a card is not mistaken for a tool used.
- Turn events now record `context` and `prompt_chars`, and `card` under the card
  policy, for the gate's comparison.

Decided while building PR 3:

- **The comms check is recognised from traffic, not recorded with a tool.** A
  new tool would change the tool schemas, and with them GeneralistV1's pinned
  fingerprint, which must keep matching what live2 flew. A call is a
  transmission from the net's check station that names a check ("interphone
  check", "radio check", not "check complete"); an acknowledgement is the
  called member's first transmission back to the station on that net while its
  call is outstanding. The station is the net's control station, or for a net
  with none (the approach net), its member aboard the aircraft.
- **Interphone and radio, for all crews.** Both nets are checked, and the check
  is in the mission every crew flies, so V1 and the card types are compared on
  the same mission. Every Phase 0 scripted scorecard gains exactly the check's
  ten transmissions and ten turns and nothing else; `tests/fixtures/phase3`
  holds the new scorecards and a test pins the difference from Phase 0.
- **A new card set and a new type.** Adding cards edits the card set, which
  PR 2 decided needs a new version: `airdrop_alpha_v2` and GeneralistV3, with
  GeneralistV2 and `airdrop_alpha_v1` unchanged. `--crew scripted-card` now
  flies v2 (ScriptedNominalCardV2).
- **Wake on a lost condition, not on every change.** Waking a seat on every
  change of a completion condition of a card it takes part in gave six wakes in
  the nominal card run, all idle turns. A condition becoming met means a
  procedure is done; what follows is the card-due rule's. So a condition wakes
  only the seat whose card it completes, and only when it is lost. With that,
  the nominal mission has no wakes: its traffic always reaches a seat first.
  Removing the CARP call from the timeline shows the card-due rule: NAVIGATOR is
  woken at the start of the DZ approach phase with its DZ preparation in hand.
- **Wakes wait for a quiet crew and a moving clock**, and skip a seat the next
  timeline item addresses, so a wake never duplicates traffic about to arrive.
- **A seat no playbook scripts answers the interphone check**, so the scripted
  crew completes the check for any roster (LOAD 2 in the two-loadmaster order).

Found flying the gate (2026-12-21), fixed in card set v3:

- **A live GeneralistV3 run stalled in PREFLIGHT.** Card set v2's ATC step
  "Approve the flight plan and issue the IFR clearance" carried only
  `issue_clearance`. ATC confirmed the clearance by voice and never called
  `approve_flight_plan`, so no squawk was assigned and items 4 (Flight plan)
  and 9 (ATC squawk code) never completed; COPILOT and COMMANDER correctly
  asked for a system event that never came. Full context (GeneralistV1) does
  not have the gap. This is a gate finding in its own right: card-only context
  can drop an action that full context performs when a card leaves its tool out.
- **Card set v3** gives every step the tool its text asks for (one tool per
  action, `docs/procedure-cards.md`): ATC approves the flight plan as its own
  step, and three LOADMASTER steps that bundled a second action are split.
  `tool_mismatches()` is the lint; v3 has none, v2 has four.
- **GeneralistV4** is GeneralistV3 flying card set v3
  (`scenarios/airdrop_alpha_v4.order.yaml`); the gate's card configuration is
  now V4. V3 stays as flown, with its pin. The V1 gate runs are unaffected.

First gate attempt (2026-12-21, `docs/phase3-gate-attempt1.md`): NOT PASSED.
GeneralistV1 gate-v1-1..3 against GeneralistV4 gate-v4-1..3.

- **Card-only context loses track of the seat's own completed steps.** The
  card fix held: ATC approved the plan and issued the IFR clearance in all
  three V4 runs. But in the turn COPILOT heard the clearance it filed the same
  flight plan again, in all three; no V1 run ever refiled. In gate-v4-1 ATC had
  moved to another card and never re-approved, so PREFLIGHT held on Flight plan
  and ATC squawk code and the run stalled at T+20. The comms-check failures in
  gate-v4-1/2 (repeat: COPILOT) are the same pattern. The handoff listed the
  seat's traffic and the recorded state but not its own actions, and the card
  showed every step without marking any done.
- **The simulation made the repeat costly.** `file_flight_plan` replaced the
  plan on file, silently cancelling ATC's approval and the assigned squawk.
  Now refiling the plan already on file changes nothing and says so, and an
  amended plan says it cancels the approval.
- **GeneralistV5** is GeneralistV4 with handoff version 2
  (`AgentType.handoff`): the handoff adds "Your actions this phase" from the
  recorded events, and the card marks each step whose tool its performer has
  recorded this phase as done (a checklist run that left items open is marked
  tried, not done). V1-V4 and their pins are unchanged; the next attempt flies
  V5 (`scenarios/airdrop_alpha_v5.order.yaml`).
- **The gate's criteria were revised before the next attempt**, because three
  of them measured the wrong thing:
  - a stalled run passed every criterion (missed required actions only counts
    stalls caused by the attention step): added the *outcome* criterion;
  - live2's 37 idle turns predates the comms check; GeneralistV1 idles 40-49 on
    today's mission, so the reference configuration failed the threshold.
    Idle turns are now compared with the full-context runs of the same gate;
  - the comms check failed all three V1 runs, whose prompts predate the comms
    check and which have no comms-check cards. It is now required of card runs
    and reported for full-context runs. Its definition is unchanged.
  Under the revised criteria the first attempt still does not pass (outcome:
  gate-v4-1 stalled; comms check: gate-v4-1/2), so the revision corrects the
  measurement without changing that verdict.

Second gate attempt (2026-12-22, GeneralistV5 gate-v5-1..3 against the gate-v1
runs): NOT PASSED on the comms check alone (gate-v5-3). No stalls, refiles or
timeline holds; 23% fewer input tokens and 66% fewer prompt characters than full
context. Reading every flagged message, and the runs, before a third attempt:

- **The comms check failed required traffic, not check errors.** None of the
  eight messages flagged across both attempts was a duplicate acknowledgement:
  they were a clearance brief (v5-3 #16), COMMANDER starting the radio check
  (the V1 flags, v4-1 #37) and COPILOT reporting it (v4-1 #43). In v4-2 the
  simulation recorded COPILOT's clearance brief as its acknowledgement, because
  it records the first message to the station after the call whatever it says,
  so COPILOT's real "Loud and clear" was flagged as a repeat. The gate now
  re-reads the traffic: a reply is a message from the member to the station
  that reads as one (`COMMS_CHECK_REPLY`), a call must ask for a reply, and only
  check traffic fails a net. Re-read this way, one real check error remains in
  the card runs: in v5-3 NAVIGATOR answered "Loud and clear" (#11) before it was
  called (#17), so v5-3 still fails.
- **gate-v5-2 aborted on a simulation gap and passed the outcome criterion.**
  At T+51 the crew, at FL140 with 11 minutes to the CARP, tried to descend and
  saw no change: the aircraft follows the scripted profile and no tool commands
  a descent. COMMANDER aborted, reasonably for what he saw; by T+60 the
  profile had put the aircraft on the drop run. Card runs delivered 9 of 15
  bundles against full context's 12. An aborted card run, or one ending
  without at least a PARTIAL delivery, now fails the outcome criterion. This
  tightens the gate.
- **Both revisions were tested against the runs already flown and change no
  verdict:** attempt 1 still fails on outcome; attempt 2 still fails on outcome
  (v5-2) and the comms check (v5-3). Because the criteria were revised after
  reading these runs, Phase 3 is judged on a new confirmation set.

Decided while building PR 4:

- **The gate is a report on recorded runs.** Live runs are flown with
  `airdrop run` and checked afterwards, so a run can be re-checked, and the gate
  never spends tokens. At least three runs of each configuration by default
  (`--min-runs`).
- **Both configurations fly the new mission.** live2 predates the comms check,
  so V1 is re-flown with it; live2 remains the baseline only for the idle-turn
  limit (37 of 102), which the gate reproduces from live2's events.
- **Idle turn**: the agent sent nothing and took no action (no `action` or
  `guard_denied` event of its own in that turn). On live2 this is exactly the
  37 turns and 317,170 input tokens the plan cites.
- **Extra transmissions** are agent transmissions beyond the scripted nominal
  crew's count on the same mission (70 with the comms check), the least traffic
  that flies it.
- **Comms check**, per net in the order: complete, each member acknowledged
  once, in call order, and no other transmission by a net member on the net
  from the first call until the check station next transmits there.
- **Missed required action**: a timeline hold or stall whose unmet condition
  belongs to a seat that had traffic set aside by the attention step (`ignore`
  or `note`) since its last turn. That is the one path by which traffic reaches
  a seat without its model seeing it.
- **Prompt characters** are reported beside tokens: the one size measure a
  scripted rehearsal has.

Known limits of PR 2: the card in hand is chosen by phase, completion and
message triggers, not by tracking which procedure each agent has started, so a
readback that closes one card can be shown the next open card (the handoff still
shows the first as complete). Only the airdrop-alpha mission has cards.

**Phase 4. Validated examples and evaluation.** Segment extraction, claim check
against recorded state, sign-off flag, example library, shared phase cards.
Harness: configuration as a dimension, one-seat swaps, forked trials,
repetitions, per-agent measures, one held-out situation.
*Gate:* the claim check catches the known false calls in live1 and live2; the
drop-run experiment reports a baseline failure rate and a with-card rate over
repeated forked trials.

**Phase 5. ENSIM Mission 1.** Mission order for Mission 1 from the ENSIM record:
C-17, nine roles including those off the aircraft. Upstream steps from ENSIM's
run as the enterprise skeleton. Role cards generated from the operating-model
bundle with source ids and caveat notes carried across. Clock and scheduling
across the tasking chain.
*Gate:* Mission 1 runs end to end scripted, then live; every grant and card has
a source or is marked representative; the doctrine audit is repeated and reports
traced against untraced assertions.

**Later, not scheduled.** Classifier pre-filter in the attention step. Doctrine
retrieval at page level (depends on ENCAP's index, which is not built).
Role-specific agent types tuned and compared against the baseline.

**Model spend.** Scripted runs cost nothing. A full live run is about $2 on
Sonnet 4.6. Phases 3 and 4 need repeated live trials; forked trials cost a
fraction of a full run. Estimate: $40 to $60 through Phase 4. Phase 5 is not
estimated, since it has more agents and a longer timeline.

## 6. Open decisions

Raised by Phase 1:

- **Where mission orders come from.** The AKS integrated plan says Phases 1 and 2
  take mission orders from ENSIM. ENSIM does not emit them yet, so orders are
  written in this repository's format and checked against ENSIM's records. Who
  produces orders after the simulation-interface decision is open.
- **ENSIM's NOTICE file** still has its placeholder copyright line
  ("[YEAR] [YOUR NAME OR ORGANIZATION]"). The snapshot copies it unchanged; the
  fix belongs in ENSIM.

From the design discussion:

1. **Example sign-off.** A person approves each example, or machine checks alone.
   Proposed: a person, since live2 passed the scorecard with false calls in it.
2. **Optimization target.** Mission outcome, fidelity (fewer unsupported claims)
   and token cost pull in different directions. Proposed: fidelity first.
3. **Source of rehearsal content.** ENSIM's Mission 1 run output is the ten
   planned steps marked complete, with no decisions or failures. Proposed:
   scored runs of this simulator supply the examples; ENSIM supplies the
   upstream skeleton.
4. **Citation target for doctrine text.** Verbatim publication pages or ENCAP's
   synthesized bundles. Proposed: verbatim pages, with the bundles as the map.
5. **Order of work.** Proposed above: prove the mechanisms on the existing
   scenario, then move to Mission 1. The alternative is to start on Mission 1,
   which changes mission and mechanisms together and loses the baseline.
6. **Two-agent control in an emergency.** Recorded strictly in decision 13. An
   exception after a declared emergency is not included.
7. **Corpus for the cockpit.** The three publications on hand cover the AOC and
   mobility level. DAFMAN 13-217 and AFMAN 11-231 are not on hand, and the C-17
   flight manual is not public, so cockpit checklists stay representative.
8. **Classifier access.** Jev is in early access behind a waitlist.
