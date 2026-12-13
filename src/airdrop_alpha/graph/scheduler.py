"""
The scheduler node: the only place where time passes and turns are assigned.

Each time control returns here it does exactly one of:

1. give the next waiting agent a turn (highest-priority traffic first);
2. pause for the evaluator, in interactive mode, when the crew has gone quiet;
3. advance the clock to the next timeline item and either fire it or, if its
   conditions are not met, hold the timeline and tell the responsible crew;
4. end the run.

The original had no such place: a message handler called the next agent's
handler recursively, scenario events fired on wall-clock time whether or not
the crew was ready, and chains deeper than 25 calls were dropped silently.
"""
from __future__ import annotations

import copy
import os
from typing import Any

from langgraph.graph import END
from langgraph.types import Command, interrupt

from ..agents.types import bind_roster
from ..domain.comms import (
    EVALUATOR_SENDER, SCENARIO_SENDER, SIM, SYSTEM_SENDER, make_message, PRIORITIES,
)
from ..domain.roster import AIRCRAFT_COMMANDER, NAVIGATOR
from ..domain.world import EFFECTS, World, condition_description, condition_owners
from ..scenario import load_scenario
from .attention import classify, note_line
from .wake import find_wake
from .state import MissionState, initial_state, pick_next, post_messages

SCHEDULER = "scheduler"


def _attend(state: MissionState, chosen: str) -> Command:
    """Run the attention step (§4.4) for the seat about to take a turn.

    Always returns a ``Command``:

    - ``routine``/``wake`` → ``goto`` the seat, with ``state['attention']`` set
      to the verdict so the turn it produces records why the model was woken;
    - ``ignore``/``note``  → ``goto`` the scheduler, the traffic resolved with
      no model call (inbox cleared, ``note`` leaving a one-line mission-log
      entry).

    Every classification is recorded as an ``attention`` event so that misses
    can be counted against the gate.  When the step is turned off
    (``attention_step`` false) the seat is dispatched unconditionally with a
    ``wake`` verdict and no attention bookkeeping — this reproduces the
    full-context baseline for comparison.
    """
    settings = state["scenario"]["settings"]
    log = state["log"]
    seqs = list(state["inboxes"].get(chosen) or [])
    clock = round(state["world"]["clock_min"], 2)

    if not settings.get("attention_step", True):
        return Command(goto=chosen, update={
            "attention": {"callsign": chosen, "verdict": "wake", "records": []}})

    incoming = [log[seq - 1] for seq in seqs]
    verdict, records = classify(incoming, chosen)
    event = {"type": "attention", "t": clock, "actor": chosen, "verdict": verdict,
             "seqs": seqs, "records": records}

    if verdict in ("routine", "wake"):
        return Command(goto=chosen, update={
            "attention": {"callsign": chosen, "verdict": verdict, "records": records},
            "events": [event]})

    # ``ignore`` or ``note``: resolve here, no model call.  Clear the seat's
    # inbox and mark its traffic seen.  ``note`` leaves one mission-log line.
    inboxes = {role: list(s) for role, s in state["inboxes"].items()}
    inboxes[chosen] = []
    counters = dict(state["counters"])
    counters["attention_resolved"] = counters.get("attention_resolved", 0) + 1
    by = dict(counters.get("attention_by_verdict", {}))
    by[verdict] = by.get(verdict, 0) + 1
    counters["attention_by_verdict"] = by

    update: dict[str, Any] = {
        "inboxes": inboxes,
        "last_seen": {**state["last_seen"], chosen: len(log)},
        "counters": counters,
        "events": [event],
    }
    if verdict == "note":
        entries = state["memory"].get(chosen, [])
        update["memory"] = {**state["memory"], chosen: entries + [note_line(records, clock)]}
    return Command(goto=SCHEDULER, update=update)


def _wake(state: MissionState, next_item: dict | None) -> Command | None:
    """Apply the wake rules (graph/wake.py) while the crew is quiet.

    Returns a ``Command`` that dispatches the woken seat (with
    ``state['attention']`` carrying the reasons, and a ``wake`` event), or that
    only records first watches for card seats that have none, or None when no
    rule fires.
    """
    world = World.model_validate(state["world"])
    watches = dict(state.get("wake_watch") or {})
    first, wake = find_wake(state, world, next_item)
    watches.update(first)
    if wake is None:
        return Command(goto=SCHEDULER, update={"wake_watch": watches}) if first else None
    callsign = wake["callsign"]
    watches[callsign] = wake["watch"]
    clock = round(state["world"]["clock_min"], 2)
    return Command(goto=callsign, update={
        "wake_watch": watches,
        "attention": {"callsign": callsign, "verdict": "wake", "records": [], "wake": wake["reasons"]},
        "events": [{"type": "wake", "t": clock, "actor": callsign, "reasons": wake["reasons"]}],
    })


def _hold_place(world: World) -> str:
    phase = world.aircraft.flight_phase
    if phase == "ground":
        return "holding on the ground"
    if phase == "dz_approach":
        return "orbiting at drop altitude and drop speed"
    return "in a holding pattern"


def parse_inject(line: str, callsigns: list[str] | None = None) -> dict:
    """
    Parse one evaluator line.

    ``AGENT[:PRIORITY] message``    a message to a callsign, as in the original console
    ``!effect key=value ...``       change the world (see World.apply_effect)

    ``callsigns`` are the seats of the run (default: the standard crew).
    """
    callsigns = list(callsigns or [s.callsign for s in World().roster.seats])
    line = line.strip()
    if not line:
        raise ValueError("empty inject")
    if line.startswith("!"):
        parts = line[1:].split()
        name, args = parts[0], {}
        if name not in EFFECTS:
            raise ValueError(f"unknown effect {name!r}. Known: {', '.join(EFFECTS)}")
        for part in parts[1:]:
            if "=" not in part:
                raise ValueError(f"effect arguments are key=value pairs, got {part!r}")
            key, value = part.split("=", 1)
            try:
                args[key] = float(value) if "." in value else int(value)
            except ValueError:
                args[key] = value
        return {"effect": {"name": name, "args": args}}
    head, body = _split_target(line, callsigns)
    target, _, priority = head.partition(":")
    target, priority = target.upper(), (priority or "ROUTINE").upper()
    if target != "ALL" and target not in callsigns:
        raise ValueError(f"unknown agent {target!r}. Valid: {', '.join(callsigns)}, ALL")
    if priority not in PRIORITIES:
        raise ValueError(f"unknown priority {priority!r}. Valid: {', '.join(PRIORITIES)}")
    if not body.strip():
        raise ValueError("message body is empty")
    return {"message": {"to": list(callsigns) if target == "ALL" else [target],
                        "priority": priority, "body": body.strip()}}


def _split_target(line: str, callsigns: list[str]) -> tuple[str, str]:
    """Split ``TARGET[:PRIORITY] body``.  A target may be a callsign with a space, such as LOAD 2."""
    upper = line.upper()
    for callsign in sorted((c for c in callsigns if " " in c), key=len, reverse=True):
        if upper.startswith(callsign) and len(line) > len(callsign) and line[len(callsign)] in " :":
            rest = line[len(callsign):]
            if rest.startswith(":"):
                priority, _, body = rest[1:].partition(" ")
                return f"{callsign}:{priority}", body
            return callsign, rest.lstrip()
    head, _, body = line.partition(" ")
    return head, body


def apply_injects(state: MissionState, injects: list[dict], sender: str = EVALUATOR_SENDER) -> dict:
    """Turn evaluator injects into a state update (messages, world effects, events)."""
    world = World.model_validate(state["world"])
    messages, events = [], []
    for inject in injects:
        if "effect" in inject:
            eff = inject["effect"]
            world.apply_effect(eff["name"], **dict(eff.get("args", {})))
        if "message" in inject:
            msg = inject["message"]
            messages.append(make_message(sender=sender, to=msg["to"], body=msg["body"],
                                         priority=msg.get("priority", "ROUTINE"), channel=SIM, kind="inject"))
    events.append({"type": "evaluator_inject", "t": round(world.clock_min, 2), "count": len(injects)})
    events.extend(world.drain_journal())
    stamped, inboxes = post_messages(messages, log_length=len(state.get("log", [])),
                                     inboxes=state["inboxes"], clock_min=world.clock_min)
    return {"world": world.model_dump(), "log": stamped, "inboxes": inboxes, "events": events}


def _next_item(state: MissionState) -> tuple[dict, float] | None:
    """The next unfired timeline item and the sim minute it is due."""
    fired = set(state["timeline"]["fired"])
    for item in state["scenario"]["timeline"]:
        if item["id"] not in fired:
            return item, item["at"] + state["world"]["nav"]["timeline_offset_min"]
    return None


def _advance(state: MissionState) -> Command:
    """Move the clock to the next timeline item and fire it or hold on it."""
    scenario, settings = state["scenario"], state["scenario"]["settings"]
    world = World.model_validate(state["world"])
    timeline = copy.deepcopy(state["timeline"])
    counters = dict(state["counters"])
    fired = set(timeline["fired"])
    remaining = [item for item in scenario["timeline"] if item["id"] not in fired]
    messages: list = []
    events: list[dict] = []
    status = "running"

    if not remaining:
        status = "complete"
    else:
        item = remaining[0]
        due = item["at"] + world.nav.timeline_offset_min
        if due > world.clock_min:
            world.advance_time(due - world.clock_min)

        unmet = [cond for cond in item["requires"] if not world.check(cond)]
        if unmet:
            count = timeline["holds"].get(item["id"], 0) + 1
            timeline["holds"][item["id"]] = count
            descriptions = [condition_description(c) for c in unmet]
            if count > settings["max_holds"]:
                status = "stalled"
                events.append({"type": "stalled", "t": round(world.clock_min, 2), "item": item["label"],
                               "unmet": unmet, "detail": "; ".join(descriptions)})
            else:
                step = float(settings["hold_step_min"])
                world.nav.timeline_offset_min += step
                world.aircraft.holding = True
                roles = [AIRCRAFT_COMMANDER]
                for cond in unmet:
                    roles.extend(condition_owners(cond))
                owners = world.roster.callsigns_for(roles)
                body = (
                    f"The mission timeline is holding. Next step ({item['label']}) cannot happen until: "
                    f"{'; '.join(descriptions)}. CONDOR 71 is {_hold_place(world)}. "
                    f"This is hold {count} of {settings['max_holds']}; each hold costs {step:g} minutes and fuel."
                )
                messages.append(make_message(sender=SYSTEM_SENDER, to=list(dict.fromkeys(owners)), body=body,
                                             priority="URGENT", channel=SIM, kind="system",
                                             meta={"hold": item["id"], "unmet": unmet}))
                events.append({"type": "gate_hold", "t": round(world.clock_min, 2), "item": item["label"],
                               "item_id": item["id"], "unmet": unmet, "hold_number": count, "slip_min": step})
        else:
            if world.aircraft.holding:
                world.aircraft.holding = False
                events.append({"type": "hold_released", "t": round(world.clock_min, 2), "item": item["label"]})
            fired.add(item["id"])
            timeline["fired"] = [i["id"] for i in scenario["timeline"] if i["id"] in fired]
            kind = item["kind"]
            if kind == "mission_phase":
                timeline["mission_phase"] = item["phase_id"]
                timeline["mission_phase_name"] = item["phase_name"]
                events.append({"type": "mission_phase", "t": round(world.clock_min, 2),
                               "phase_id": item["phase_id"], "name": item["phase_name"]})
            elif kind == "flight":
                world.set_flight_phase(item["flight_phase"], item.get("heading"))
                if item.get("notify") and item.get("message"):
                    messages.append(make_message(sender=SYSTEM_SENDER, to=item["notify"], body=item["message"],
                                                 channel=SIM, kind="system",
                                                 meta={"flight_phase": item["flight_phase"]}))
            elif kind == "waypoint":
                world.nav.passed.append(item["name"])
                events.append({"type": "waypoint", "t": round(world.clock_min, 2), "name": item["name"]})
                navigators = world.roster.callsigns_for((NAVIGATOR,))[:1]
                if not item.get("silent") and navigators:
                    messages.append(make_message(
                        sender=SYSTEM_SENDER, to=navigators, channel=SIM, kind="system",
                        body=f"CONDOR 71 is passing {item['name']} at T+{world.clock_min:g} min. "
                             "Make your waypoint report to COMMANDER.",
                        meta={"waypoint": item["name"]}))
            elif kind == "event":
                for effect in item["effects"]:
                    world.apply_effect(effect["name"], **dict(effect["args"]))
                if item["message"] and item["inject_to"]:
                    messages.append(make_message(sender=SCENARIO_SENDER, to=item["inject_to"],
                                                 body=item["message"], priority=item["priority"],
                                                 channel=SIM, kind="inject", meta={"event": item["id"]}))
                events.append({"type": "scenario_event", "t": round(world.clock_min, 2), "item_id": item["id"],
                               "to": item["inject_to"], "effects": [e["name"] for e in item["effects"]]})
            elif kind == "end":
                status = "complete"

    counters["burst_turns"] = 0
    events.extend(world.drain_journal())
    stamped, inboxes = post_messages(messages, log_length=len(state.get("log", [])),
                                     inboxes=state["inboxes"], clock_min=world.clock_min)
    if status != "running":
        events.append({"type": "run_end", "t": round(world.clock_min, 2), "status": status})
    update: dict[str, Any] = {"world": world.model_dump(), "timeline": timeline, "counters": counters,
                              "log": stamped, "inboxes": inboxes, "events": events, "status": status}
    return Command(goto=END if status != "running" else SCHEDULER, update=update)


async def scheduler(state: MissionState) -> Command:
    if "world" not in state:
        # Started with an empty input (for example from LangGraph Studio).
        scenario = load_scenario(os.environ.get("AIRDROP_SCENARIO") or None)
        roster = bind_roster(scenario["order"]["roster"], os.environ.get("AIRDROP_CREW", "live"))
        return Command(goto=SCHEDULER, update=initial_state(scenario, state.get("run_id"), roster))
    if state.get("status", "running") != "running":
        return Command(goto=END)

    settings = state["scenario"]["settings"]
    counters = state["counters"]
    waiting = [seat for seat, seqs in state["inboxes"].items() if seqs]

    if waiting:
        clock = state["world"]["clock_min"]
        if counters["turns"] >= settings["max_turns"]:
            return Command(goto=END, update={
                "status": "turn_budget_exhausted",
                "events": [{"type": "run_end", "t": clock, "status": "turn_budget_exhausted",
                            "detail": f"{counters['turns']} agent turns used"}]})
        if counters["burst_turns"] < settings["max_turns_per_burst"]:
            chosen = pick_next(state["inboxes"], state["log"])
            if chosen is None:
                return _advance(state)
            return _attend(state, chosen)
        # The crew has talked for a full burst without going quiet.  The
        # original dropped the message silently; here the clock is forced on
        # and the event is recorded.  Waiting traffic stays in the inboxes.
        forced = _advance(state)
        forced.update["events"] = [{"type": "burst_limit", "t": clock,
                                    "turns": counters["burst_turns"], "waiting": waiting},
                                   *forced.update["events"]]
        return forced

    upcoming = _next_item(state)
    clock = state["world"]["clock_min"]
    # Wake rules: only while the crew is quiet and the clock is about to move,
    # so a wake never pre-empts traffic due at this same minute.
    if settings.get("wake_rules", True) and counters["turns"] < settings["max_turns"] \
            and (upcoming is None or upcoming[1] > clock):
        woken = _wake(state, upcoming[0] if upcoming else None)
        if woken is not None:
            return woken
    if settings.get("interactive") and upcoming is not None and upcoming[1] > clock:
        # Pause only when the clock is about to move, not between items that
        # share a time.
        decision = interrupt({
            "type": "quiescent",
            "clock_min": clock,
            "mission_phase": state["timeline"]["mission_phase_name"],
            "next_at_min": upcoming[1],
            "next": upcoming[0]["label"],
            "prompt": "Crew is quiet. Inject an event, or continue.",
        })
        injects = (decision or {}).get("injects") if isinstance(decision, dict) else None
        if injects:
            return Command(goto=SCHEDULER, update=apply_injects(state, injects))

    return _advance(state)
