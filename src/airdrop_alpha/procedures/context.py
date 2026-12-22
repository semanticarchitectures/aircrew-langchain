"""
Card-scoped turn context (target design §4.3).

Under the ``card`` context policy a turn's prompt is three layers plus the
traffic of the turn:

- the **standing layer**: who the agent is (callsign, id, role, position),
  the nets it is on, and the actions it is currently authorized to take;
- the **card for the procedure in hand**, chosen by :func:`select_card`;
- a **handoff** derived by the graph from recorded state (world, message log,
  audit events), not from the agent's own account of its earlier turns.

The full mission log is not sent.  Everything in the handoff is a fact the
simulator recorded, so an agent that repeats it is repeating the instruments,
which is the fidelity property Phase 4's claim check will measure.

Card selection, for the seat's role in the current mission phase:

1. a card whose triggers match this turn's incoming traffic (abort, emergency,
   waypoint passage, ...), if the role takes part in it;
2. otherwise the first card of the phase, in card-set order, that the role
   takes part in and whose completion conditions are not all met (a recurring
   card, with no completion, is never met);
3. otherwise, when every such card is complete, the last of them: the traffic
   in hand is most likely the close of that procedure (a readback, a relay);
4. otherwise no card: the standing layer and the handoff only.

Who does a step follows the live grant model: a step whose tool is a granted
action is shown as done by the role that holds that grant now, so after a
reassignment the card moves with the grant (§3, "the procedure card and
monitoring duty move with a grant").
"""
from __future__ import annotations

from dataclasses import dataclass

from ..domain.comms import CrewMessage
from ..domain.world import World, condition_description
from .cards import ANY_PHASE, CardSet, ProcedureCard, Step

STANDING_MARKER = "=== STANDING ==="
CARD_MARKER = "=== PROCEDURE IN HAND"
HANDOFF_MARKER = "=== HANDOFF"

#: Most of this seat's earlier traffic in the current phase that the handoff carries.
HANDOFF_TRAFFIC = 8
_BODY_LIMIT = 400


def _clip(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


# ---------------------------------------------------------------- selection


def performer(step: Step, world: World) -> str:
    """The role that does ``step`` now: the grant holder for a granted tool, else the card's role."""
    if step.tool:
        holder = world.grant_model.role_for(step.tool)
        if holder is not None:
            return holder
    return step.by


def takes_part(card: ProcedureCard, role: str, world: World) -> bool:
    if role == card.run_by:
        return True
    for step in card.steps:
        if performer(step, world) == role:
            return True
        if step.expect and role in step.expect.from_:
            return True
    return False


def open_conditions(card: ProcedureCard, world: World) -> list[str]:
    """Completion conditions not yet met (all of them, for a recurring card: none to meet)."""
    return [c for c in card.completion if not world.check(c)]


def is_complete(card: ProcedureCard, world: World) -> bool:
    return bool(card.completion) and not open_conditions(card, world)


@dataclass(frozen=True)
class Selection:
    card: ProcedureCard | None
    reason: str

    @property
    def card_id(self) -> str | None:
        return self.card.id if self.card else None


def select_card(card_set: CardSet, *, role: str, phase_id: str | None,
                incoming: list[CrewMessage], world: World) -> Selection:
    """The procedure in hand for ``role`` this turn.  See the module docstring for the rules."""
    mine = [c for c in card_set.cards if takes_part(c, role, world)]
    for card in mine:
        if card.in_phase(phase_id) and card.triggered_by(incoming):
            seqs = [m.get("seq") for m in incoming if card.triggers.matches(m)]
            return Selection(card, "triggered by " + ", ".join(f"#{s}" for s in seqs))
    in_phase = [c for c in mine if ANY_PHASE not in c.phases and phase_id in c.phases]
    for card in in_phase:
        if not is_complete(card, world):
            return Selection(card, "first open procedure of this phase")
    if in_phase:
        # Every procedure of the phase is complete; the traffic in hand is most
        # likely the close of the last one (a readback, a relay, a report).
        return Selection(in_phase[-1], "last procedure of this phase, just completed")
    return Selection(None, "no procedure for your role in this phase")


# ---------------------------------------------------------------- rendering


def _callsigns(world: World, role: str) -> str:
    return "/".join(world.roster.callsigns_for([role])) or role


def render_standing(*, world: World, callsign: str, authorized_actions: list[str]) -> str:
    seat = world.roster.seat(callsign)
    lines = [STANDING_MARKER]
    if seat is not None:
        position = f", {seat.position}" if seat.position else ""
        lines.append(f"You are {seat.callsign} ({seat.agent_id}), role {seat.role}{position}, "
                     f"aboard {world.roster.aircraft_callsign}." if seat.role != "air-traffic-controller"
                     else f"You are {seat.callsign} ({seat.agent_id}), role {seat.role}{position}.")
    nets = [n for n in world.roster.nets if callsign in n.members]
    for net in nets:
        others = ", ".join(m for m in net.members if m != callsign)
        freq = f" {net.frequency}" if net.frequency else ""
        lines.append(f"Net {net.id} ({net.kind}{freq}): with {others}.")
    granted = ", ".join(authorized_actions) if authorized_actions else "(none)"
    lines.append(f"YOUR CURRENT AUTHORIZED ACTIONS: {granted}")
    return "\n".join(lines)


#: Most recent own actions listed in a handoff (handoff version 2).
HANDOFF_ACTIONS = 12

#: Action-event fields shown with an action in the handoff (handoff version 2).
_ACTION_FIELDS = ("checklist", "complete", "open_items", "clearance_type", "code", "squawk", "route",
                  "decision", "unchanged", "superseded_approved")


def phase_actions(events: list[dict]) -> list[dict]:
    """Actions recorded since the current mission phase began, oldest first."""
    since = _phase_start(events)
    return [e for e in events if e.get("type") == "action" and e.get("t", 0.0) >= since]


def _step_marks(card: ProcedureCard, world: World, actions: list[dict]) -> dict[int, str]:
    """Per step index: a mark from the actions recorded this phase.  A step is
    done when its performer's role recorded its tool this phase; a checklist
    run that left items open is shown as tried, not done."""
    marks: dict[int, str] = {}
    for index, step in enumerate(card.steps, start=1):
        if not step.tool:
            continue
        who = performer(step, world)
        hits = [e for e in actions if e.get("action") == step.tool and e.get("role") == who]
        if not hits:
            continue
        last = hits[-1]
        if last.get("complete") is False:
            marks[index] = f"(tried T+{last.get('t', 0):g}: not complete)"
        else:
            marks[index] = f"\u2713 done T+{last.get('t', 0):g}"
    return marks


def render_card(selection: Selection, *, world: World, role: str,
                actions: list[dict] | None = None) -> str:
    """The card in hand.  With ``actions`` (handoff version 2), each step whose
    tool its performer already recorded this phase is marked done."""
    card = selection.card
    if card is None:
        return (f"{CARD_MARKER}: none ===\n"
                f"({selection.reason}. Act on the traffic below, or stay silent.)")
    lines = [f"{CARD_MARKER}: {card.name} [{card.id}] ===",
             f"Run by {_callsigns(world, card.run_by)}. Why now: {selection.reason}.",
             f"Source: {card.source_line()}",
             "Steps (YOU marks your part):"]
    marks = _step_marks(card, world, actions) if actions is not None else {}
    for index, step in enumerate(card.steps, start=1):
        who = performer(step, world)
        label = _callsigns(world, who)
        if who == role:
            label = f"YOU ({label})"
        if who != step.by:
            label += f" [holds the {step.tool} grant; card names {_callsigns(world, step.by)}]"
        line = f"  {index}. {label}: {step.do}"
        if step.tool:
            line += f" [tool: {step.tool}]"
        if index in marks:
            line += f" {marks[index]}"
        lines.append(line)
        if step.expect:
            froms = ", ".join(_callsigns(world, r) for r in step.expect.from_)
            lines.append(f"     expects from {froms}: {step.expect.response}")
    if card.recurring:
        lines.append("Complete when: recurring; it does not complete.")
    else:
        status = [f"{condition_description(c)} ({'met' if world.check(c) else 'NOT met'})"
                  for c in card.completion]
        lines.append("Complete when: " + "; ".join(status))
    return "\n".join(lines)


def _state_facts(world: World) -> list[str]:
    a, ac, cargo, atc, nav = world.authority, world.aircraft, world.cargo, world.atc, world.nav
    facts = []
    if a.go_nogo:
        last = a.go_nogo[-1]
        facts.append(f"GO/NO-GO logged: {last.get('decision')} at T+{float(last.get('t', 0)):g}")
    else:
        facts.append("GO/NO-GO: not logged")
    held = [c["type"] for c in atc.clearances if not c.get("cancelled")]
    facts.append("Clearances held: " + (", ".join(dict.fromkeys(held)) if held else "none"))
    if world.checklists:
        facts.append("Checklists complete: " + ", ".join(f"{n} (T+{t:g})" for n, t in world.checklists.items()))
    else:
        facts.append("Checklists complete: none")
    if atc.flight_plan:
        filed = "filed" if atc.flight_plan.get("filed") else "not filed"
        approved = ", approved" if atc.flight_plan.get("approved") else ""
        facts.append(f"Flight plan: {filed}{approved}")
    facts.append(f"Transponder: {ac.squawk or 'not set'}; cleared cruise FL{int(ac.cruise_altitude_ft / 100):03d}")
    if nav.passed:
        facts.append("Waypoints passed: " + ", ".join(nav.passed))
    facts.append("CARP: " + ("computed" if nav.carp else "not computed"))
    released = sum(1 for b in cargo.bundles.values() if b.released)
    facts.append(f"Cargo door {cargo.door}; door open authorized: {'yes' if a.door_open_authorized else 'no'}; "
                 f"drop authorized: {'yes' if a.drop_authorized else 'no'}; "
                 f"bundles released {released} of {len(cargo.bundles)}")
    if cargo.aborted:
        facts.append(f"Airdrop aborted: {cargo.abort_reason or 'no reason recorded'}")
    if a.mission_aborted:
        facts.append(f"Mission aborted: {a.mission_abort_reason or 'no reason recorded'}")
    if a.emergencies:
        facts.append("Emergencies declared: " + "; ".join(str(e.get("type") or e.get("kind") or e)
                                                         for e in a.emergencies))
    if ac.holding:
        facts.append("Aircraft is holding (timeline gate unmet)")
    if world.incapacitated:
        facts.append("Incapacitated: " + ", ".join(world.incapacitated))
    reassigned = [g for g in world.current_grants() if not g.get("baseline", True)]
    for grant in reassigned:
        facts.append(f"Grant reassigned: {grant['action']} now held by {_callsigns(world, grant['role'])}")
    return facts


def _phase_start(events: list[dict]) -> float:
    for event in reversed(events):
        if event.get("type") == "mission_phase":
            return float(event.get("t", 0.0))
    return 0.0


def render_handoff(*, world: World, callsign: str, phase_id: str | None, card_set: CardSet,
                   role: str, log: list[CrewMessage], events: list[dict],
                   exclude_seqs: set[int], show_actions: bool = False) -> str:
    """What the graph hands this seat from recorded state.  Nothing here comes from the agent's own memory.

    With ``show_actions`` (handoff version 2, GeneralistV5) it also lists the
    seat's own recorded actions this phase, so a card-context agent can see
    what it already did (gate-v4-1/2: COPILOT refiled the flight plan and
    re-ran PREFLIGHT and its comms check acknowledgement)."""
    lines = [f"{HANDOFF_MARKER} (from recorded state at T+{world.clock_min:g}) ==="]

    status = []
    for card in card_set.cards:
        if ANY_PHASE in card.phases or not card.in_phase(phase_id) or not takes_part(card, role, world):
            continue
        if card.recurring:
            status.append(f"{card.id}: recurring")
        elif is_complete(card, world):
            status.append(f"{card.id}: complete")
        else:
            missing = "; ".join(condition_description(c) for c in open_conditions(card, world))
            status.append(f"{card.id}: open ({missing})")
    lines.append("Your procedures this phase: " + (" | ".join(status) if status else "none"))
    lines.append("Recorded state:")
    lines.extend(f"  - {fact}" for fact in _state_facts(world))

    since = _phase_start(events)
    mine = [m for m in log
            if m.get("t", 0.0) >= since and m["seq"] not in exclude_seqs
            and (m["sender"] == callsign or callsign in m["to"])]
    omitted = max(0, len(mine) - HANDOFF_TRAFFIC)
    lines.append("Your traffic earlier this phase (oldest first):" if mine
                 else "Your traffic earlier this phase: none")
    if omitted:
        lines.append(f"  ({omitted} older messages omitted)")
    for m in mine[-HANDOFF_TRAFFIC:]:
        to = ", ".join("you" if r == callsign else r for r in m["to"])
        sender = "you" if m["sender"] == callsign else m["sender"]
        lines.append(f"  [#{m['seq']} T+{m.get('t', 0):g}] {sender} -> {to}: {_clip(m['body'], _BODY_LIMIT)}")

    if show_actions:
        own = [e for e in phase_actions(events) if e.get("actor") == callsign]
        lines.append("Your actions this phase (oldest first):" if own else "Your actions this phase: none")
        if len(own) > HANDOFF_ACTIONS:
            lines.append(f"  ({len(own) - HANDOFF_ACTIONS} older actions omitted)")
        for e in own[-HANDOFF_ACTIONS:]:
            detail = ", ".join(f"{k}={e[k]}" for k in _ACTION_FIELDS if k in e and e[k] not in (None, [], ""))
            lines.append(f"  [T+{e.get('t', 0):g}] {e.get('action')}" + (f" ({_clip(detail, 160)})" if detail else ""))

    refused = [e for e in events if e.get("type") == "guard_denied" and e.get("actor") == callsign
               and e.get("t", 0.0) >= since]
    for event in refused[-3:]:
        lines.append(f"  REFUSED at T+{event.get('t', 0):g}: {event.get('action')} "
                     f"({event.get('rule')}): {_clip(event.get('reason', ''), 200)}")
    return "\n".join(lines)


__all__ = ["CARD_MARKER", "HANDOFF_ACTIONS", "HANDOFF_MARKER", "STANDING_MARKER", "Selection", "is_complete",
           "open_conditions", "performer", "phase_actions", "render_card", "render_handoff", "render_standing",
           "select_card", "takes_part"]
