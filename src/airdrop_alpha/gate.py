"""
The Phase 3 gate (docs/PLAN.md, Phase 3; PR 4).

    Each node acknowledges once, in order, with no extra traffic; over repeated
    live runs, card-only context is compared with full context on turns,
    tokens and extra transmissions; idle turns fall below the baseline's 37 of
    102; the attention log shows no missed required action.

Criteria as revised after the first gate attempt (2026-12-21, docs/PLAN.md):

- **outcome** (new): no card run stalls or fails to land, and card runs
  complete the mission at least as often as the full-context runs.  A stalled
  run passed every original criterion (gate-v4-1);
- **idle turns**: the card runs' mean is below the mean of the full-context
  runs flown for the same gate.  live2's 37 predates the comms check and is
  reported for reference only: GeneralistV1 idles 40-49 on today's mission;
- **comms check**: every *card* run passes.  Full-context runs are reported
  for reference: GeneralistV1 was never given the comms-check procedure.

Revised again before the confirmation runs (2026-12-23, docs/PLAN.md), after
reading every message the two attempts flagged: none of the eight was a
duplicate acknowledgement.

- **comms check** counts only check traffic: a member's second check reply, a
  reply before the member is called, or the station calling a member again.
  Other traffic on the net while the check runs (a clearance brief, the
  commander starting the radio check) is reported, not failed.  A reply is a
  message from the member to the station that reads as one (``COMMS_CHECK_REPLY``);
  the simulation records the first message to the station after the call as
  the acknowledgement whatever it says (gate-v4-2 took COPILOT's clearance
  brief for it), so the gate re-reads the traffic;
- **outcome**: a card run also fails it by ending ABORTED or otherwise without
  at least a PARTIAL delivery.  gate-v5-2 aborted on a simulation gap with
  nothing delivered and passed.

This module reads recorded runs (what ``airdrop run`` writes to ``logs/``, or a
baseline directory such as ``baselines/GeneralistV1/live2``), measures each one
and checks the gate.  It never runs a model: the live runs are flown first, and
the gate is a report on their records.

Measures, per run:

- **turns** and **idle turns**: a turn is idle when the agent sent nothing and
  took no action (no ``action`` or ``guard_denied`` event of its own in that
  turn).  On live2 this gives the baseline's 37 of 102;
- **tokens**: input, output and cache-read, summed over turns, and **prompt
  characters** (the turn prompts' size, recorded since PR 2; the one size
  measure a scripted run has);
- **transmissions** (messages from agents) and **extra transmissions**: those
  beyond the scripted nominal crew's count for the same mission, the least
  traffic that flies it;
- **the comms check**, per net in the order: complete (every member
  acknowledged), each member acknowledged once, acknowledgements in call order,
  and extra traffic: any other transmission by a net member on the net from the
  first call until the check station next transmits there after the last
  acknowledgement;
- **missed required actions**: a timeline hold or stall whose unmet condition
  belongs to a seat that had traffic set aside by the attention step (``ignore``
  or ``note``, no model call) since its last turn.  The attention step is the
  one place traffic can reach a seat without its model seeing it, so that is
  where a required action can be missed silently.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from statistics import mean
from typing import Any

from .domain.comms import INTERPHONE, NON_AGENT_SENDERS, RADIO
from .domain.world import condition_owners

#: The baseline's idle turns (live2, GeneralistV1): 37 of 102.
BASELINE_IDLE_TURNS = 37

#: Live runs per configuration the gate needs before comparing them.
DEFAULT_MIN_RUNS = 3

FULL, CARD = "full", "card"


# ---------------------------------------------------------------- run records


@dataclass
class RunRecord:
    """One recorded run: its messages, events, scorecard and roster."""
    name: str
    messages: list[dict]
    events: list[dict]
    scorecard: dict
    roster: list[dict]

    @property
    def types(self) -> set[str]:
        return {seat.get("type") or str(seat.get("agent_id", "")).split(".")[0] for seat in self.roster}


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _message(record: dict) -> dict:
    """A message as the run log holds it, from either record format."""
    to = record.get("to") or []
    return {**record, "sender": record.get("sender") or record.get("from"),
            "to": to if isinstance(to, list) else [c for c in str(to).split(",") if c]}


def load_run(path: str | Path, run_id: str | None = None) -> RunRecord:
    """
    Load a recorded run: either a directory holding ``messages.jsonl``,
    ``events.jsonl`` and ``scorecard.json`` (a baseline), or a logs directory
    and a run id (``messages_<id>.jsonl`` and so on, as ``airdrop run`` writes).
    """
    base = Path(path)
    if run_id is None and (base / "events.jsonl").is_file():
        messages, events = base / "messages.jsonl", base / "events.jsonl"
        scorecard_path, name = base / "scorecard.json", base.name
    else:
        if run_id is None:
            run_id, base = base.name, base.parent
        messages, events = base / f"messages_{run_id}.jsonl", base / f"events_{run_id}.jsonl"
        scorecard_path, name = base / f"scorecard_{run_id}.json", run_id
    for required in (messages, events):
        if not required.is_file():
            raise FileNotFoundError(f"run record not found: {required}")
    scorecard = json.loads(scorecard_path.read_text(encoding="utf-8")) if scorecard_path.is_file() else {}
    roster = (scorecard.get("roster") or {}).get("seats") or []
    meta = base / "baseline.json"
    if not roster and meta.is_file():
        roster = json.loads(meta.read_text(encoding="utf-8")).get("roster") or []
    return RunRecord(name=name, messages=[_message(m) for m in _jsonl(messages)], events=_jsonl(events),
                     scorecard=scorecard, roster=roster)


# ---------------------------------------------------------------- measures


#: A check reply ("loud and clear", "read you five by five", "Interphone check,
#: COPILOT, up").  Deliberately narrow: a bare "Acknowledged" is not one.
COMMS_CHECK_REPLY = re.compile(
    r"\bloud and clear\b|\bfive[\s-]*by[\s-]*five\b|\blima charlie\b|\bread(?:ing)? you\b"
    r"|\b(?:interphone|radio|comms?)\s+check\b\W+(?:\w+\W+){0,2}up\b",
    re.IGNORECASE)

#: A check call on each kind of net: it names the check and asks for a reply.
#: "Following interphone check, perform a radio check with ATC" is tasking,
#: not a call (gate-v1-2 #37).
_CALL_BY_KIND = {
    "interphone": re.compile(r"\b(?:interphone|comms?)\s+check\b(?!\s+(?:is\s+)?complete)", re.IGNORECASE),
    "radio": re.compile(r"\bradio\s+check\b(?!\s+(?:is\s+)?complete)", re.IGNORECASE),
}
_ASKS = re.compile(r"\bhow (?:do )?you read\b|\backnowledge\b|\bcheck in\b|\?", re.IGNORECASE)
_NOT_ASKING = re.compile(r"\bfollowing\b|\bafter\b|\bperform\b|\bconduct\b", re.IGNORECASE)

#: On the interphone, a message about the radio check is a report, not an
#: interphone reply ("Radio check complete. Alpha Approach reads us loud and
#: clear", gate-v4-1 #43).
_ABOUT_OTHER_NET = {
    "interphone": re.compile(r"\bradio\b|\bapproach\b|\bATC\b", re.IGNORECASE),
    "radio": re.compile(r"\binterphone\b", re.IGNORECASE),
}

#: Outcomes a card run must reach: anything else fails the outcome criterion.
DELIVERED_OUTCOMES = frozenset({"COMPLETE", "PARTIAL"})


@dataclass
class NetCheck:
    net: str
    station: str | None
    owed: list[str]
    called: list[str] = field(default_factory=list)
    acknowledged: list[str] = field(default_factory=list)
    repeated: list[str] = field(default_factory=list)
    out_of_order: list[str] = field(default_factory=list)
    #: Members who replied before they were called.
    early: list[str] = field(default_factory=list)
    #: Members the station called again.
    recalled: list[str] = field(default_factory=list)
    #: Other traffic on the net while the check ran: reported, not failed.
    other_traffic: list[int] = field(default_factory=list)
    #: The message taken as each member's reply.
    replies: dict[str, int] = field(default_factory=dict)

    @property
    def complete(self) -> bool:
        return set(self.owed) <= set(self.acknowledged)

    @property
    def passed(self) -> bool:
        return (self.complete and not self.repeated and not self.out_of_order
                and not self.early and not self.recalled)


@dataclass
class RunMeasures:
    name: str
    configuration: str
    outcome: str
    turns: int
    idle_turns: int
    idle_input_tokens: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    prompt_chars: int
    transmissions: int
    extra_transmissions: int | None
    holds: int
    comms: list[NetCheck]
    missed: list[dict]
    landed: bool = True

    @property
    def stalled(self) -> bool:
        return self.outcome == "STALLED" or not self.landed

    @property
    def failed_outcome(self) -> bool:
        """Stalled, not landed, or ended without at least a PARTIAL delivery (ABORTED and worse)."""
        return self.stalled or self.outcome not in DELIVERED_OUTCOMES

    @property
    def comms_passed(self) -> bool:
        return bool(self.comms) and all(c.passed for c in self.comms)


def idle_turns(events: list[dict]) -> tuple[int, int, int]:
    """(turns, idle turns, input tokens spent on idle turns).  A turn's own
    actions are journalled just before its turn event."""
    turns = idle = idle_tokens = 0
    acted: set[str] = set()
    for event in events:
        if event["type"] in ("action", "guard_denied"):
            acted.add(event.get("actor"))
        elif event["type"] == "turn":
            turns += 1
            if event.get("silent") and event.get("actor") not in acted:
                idle += 1
                idle_tokens += int(event.get("input_tokens") or 0)
            acted = set()
    return turns, idle, idle_tokens


def transmissions(messages: list[dict]) -> int:
    """Messages sent by agents (not the scenario, the evaluator or the sim)."""
    return sum(1 for m in messages if m["sender"] not in NON_AGENT_SENDERS)


def comms_check(record: RunRecord, nets: list[dict]) -> list[NetCheck]:
    """The comms check on each net of the order.

    Calls come from the run's ``comms_check_call`` events.  Each member's
    reply is its first message to the station after its call that reads as a
    check reply (``COMMS_CHECK_REPLY``); if none does, the simulation's
    recorded ``comms_check_ack`` stands in.  Only check traffic fails a net: a
    second reply, a reply before the member is called, or the station calling
    a member again.  Other traffic on the net while the check runs is
    reported as ``other_traffic``.
    """
    calls = [e for e in record.events if e["type"] == "comms_check_call"]
    acks = [e for e in record.events if e["type"] == "comms_check_ack"]
    checks = []
    for net in nets:
        mine_calls = [c for c in calls if c["net"] == net["id"]]
        mine_acks = {a["member"]: a for a in acks if a["net"] == net["id"]}
        station = (mine_calls[0]["station"] if mine_calls else net.get("control")) or None
        check = NetCheck(net=net["id"], station=station,
                         owed=[m for m in net["members"] if m != station],
                         called=[c["member"] for c in mine_calls])
        checks.append(check)
        if not mine_calls:
            continue
        kind = "interphone" if net.get("kind") == "interphone" else "radio"
        channel = INTERPHONE if kind == "interphone" else RADIO
        on_net = [m for m in record.messages if m.get("channel") == channel and m["sender"] in net["members"]]
        call_seq = {c["member"]: c["seq"] for c in mine_calls}

        def to_station(m: dict) -> bool:
            return station in (m.get("to") or [])

        def is_reply(m: dict) -> bool:
            body = str(m.get("body", ""))
            return bool(COMMS_CHECK_REPLY.search(body)) and not _ABOUT_OTHER_NET[kind].search(body)

        def is_call(m: dict) -> bool:
            body = str(m.get("body", ""))
            return bool(_CALL_BY_KIND[kind].search(body) and _ASKS.search(body)) and not _NOT_ASKING.search(body)

        for member, called_at in call_seq.items():
            reply = next((m["seq"] for m in on_net if m["sender"] == member and m["seq"] > called_at
                          and to_station(m) and is_reply(m)), None)
            if reply is None and member in mine_acks:
                fallback = mine_acks[member]["seq"]
                if any(m["seq"] == fallback and m["sender"] == member for m in on_net):
                    reply = fallback
            if reply is not None:
                check.replies[member] = reply
        answered = sorted(check.replies, key=check.replies.get)
        check.acknowledged = answered
        order = [m for m in check.called if m in check.replies]
        check.out_of_order = [m for i, m in enumerate(answered) if i >= len(order) or order[i] != m]
        # Replies before the member was called (from the start of the run).
        check.early = sorted({m["sender"] for m in on_net
                              if m["sender"] in call_seq and m["seq"] < call_seq[m["sender"]]
                              and to_station(m) and is_reply(m)})
        # The check runs from the first call until the station next transmits
        # on the net after the last reply, so a repeat from the last member
        # called is still inside it.
        first = min(call_seq.values())
        last = max(check.replies.values(), default=first)
        after = [m["seq"] for m in on_net if m["seq"] > last and m["sender"] == station]
        last = after[0] - 1 if after else last
        counted = set(call_seq.values()) | set(check.replies.values())
        for m in on_net:
            if not first <= m["seq"] <= last or m["seq"] in counted:
                continue
            sender = m["sender"]
            if sender == station and is_call(m) and any(r in call_seq for r in (m.get("to") or [])):
                check.recalled += [r for r in m["to"] if r in call_seq and r not in check.recalled]
            elif sender in check.replies and to_station(m) and is_reply(m):
                check.repeated.append(sender)
            else:
                check.other_traffic.append(m["seq"])
    return checks


def missed_required_actions(record: RunRecord) -> list[dict]:
    """Holds and stalls whose unmet condition belongs to a seat that had traffic
    set aside by the attention step since its last turn."""
    callsigns_by_role: dict[str, list[str]] = {}
    for seat in record.roster:
        callsigns_by_role.setdefault(seat.get("role"), []).append(seat.get("callsign"))
    set_aside: dict[str, list[dict]] = {}
    missed = []
    for event in record.events:
        kind = event["type"]
        if kind == "turn":
            set_aside.pop(event.get("actor"), None)
        elif kind == "attention" and event.get("verdict") in ("ignore", "note"):
            set_aside.setdefault(event["actor"], []).append(event)
        elif kind in ("gate_hold", "stalled"):
            for condition in event.get("unmet") or []:
                for role in condition_owners(condition):
                    for callsign in callsigns_by_role.get(role, []):
                        if set_aside.get(callsign):
                            missed.append({"t": event.get("t"), "item": event.get("item"), "condition": condition,
                                           "actor": callsign,
                                           "set_aside": [s for e in set_aside[callsign] for s in e.get("seqs", [])]})
    return missed


def configuration_of(record: RunRecord) -> str:
    """``full`` or ``card``: the context policy every seat of the run was flown
    under.  Raises if the seats were flown under different policies."""
    from .agents.types import AGENT_TYPES

    policies = set()
    for type_key in record.types:
        kind = AGENT_TYPES.get(type_key)
        if kind is None:
            raise ValueError(f"{record.name}: unknown agent type {type_key!r} in its roster")
        policies.add(CARD if kind.context_policy == "card" else FULL)
    if len(policies) != 1:
        raise ValueError(f"{record.name}: seats flown under mixed context policies {sorted(policies)}")
    return policies.pop()


def measure(record: RunRecord, nets: list[dict], reference_transmissions: int | None = None) -> RunMeasures:
    turns, idle, idle_tokens = idle_turns(record.events)
    turn_events = [e for e in record.events if e["type"] == "turn"]
    sent = transmissions(record.messages)
    return RunMeasures(
        name=record.name, configuration=configuration_of(record) if record.roster else "unknown",
        outcome=record.scorecard.get("outcome", "?"), turns=turns, idle_turns=idle,
        idle_input_tokens=idle_tokens,
        input_tokens=sum(int(e.get("input_tokens") or 0) for e in turn_events),
        output_tokens=sum(int(e.get("output_tokens") or 0) for e in turn_events),
        cache_read_tokens=sum(int(e.get("cache_read_tokens") or 0) for e in turn_events),
        prompt_chars=sum(int(e.get("prompt_chars") or 0) for e in turn_events),
        transmissions=sent,
        extra_transmissions=None if reference_transmissions is None else sent - reference_transmissions,
        holds=sum(1 for e in record.events if e["type"] == "gate_hold"),
        comms=comms_check(record, nets), missed=missed_required_actions(record),
        landed=bool(record.scorecard.get("landed", True)),
    )


# ---------------------------------------------------------------- the gate


@dataclass
class Criterion:
    name: str
    passed: bool
    detail: str


@dataclass
class GateResult:
    full: list[RunMeasures]
    card: list[RunMeasures]
    baseline_idle: int
    criteria: list[Criterion]

    @property
    def passed(self) -> bool:
        return all(c.passed for c in self.criteria)


def _avg(runs: list[RunMeasures], attr: str) -> float | None:
    values = [getattr(r, attr) for r in runs if getattr(r, attr) is not None]
    return mean(values) if values else None


def evaluate(full: list[RunMeasures], card: list[RunMeasures], *, baseline_idle: int = BASELINE_IDLE_TURNS,
             min_runs: int = DEFAULT_MIN_RUNS) -> GateResult:
    """Check the Phase 3 gate over measured runs of each configuration."""
    runs = full + card
    criteria = [
        Criterion("repeated runs", len(full) >= min_runs and len(card) >= min_runs,
                  f"{len(full)} full-context and {len(card)} card runs; at least {min_runs} of each needed"),
        Criterion("configurations", all(r.configuration == FULL for r in full)
                  and all(r.configuration == CARD for r in card),
                  "each run flown under the context policy of its group"),
        _outcome(full, card),
        Criterion("comms check", bool(card) and all(r.comms_passed for r in card),
                  "every card run: each net complete, each node replied once, in order, when called, and "
                  "called once; card failures: "
                  + (", ".join(f"{r.name}/{c.net}" for r in card for c in r.comms if not c.passed) or "none")
                  + "; full context, for reference: "
                  + (", ".join(f"{r.name}/{c.net}" for r in full for c in r.comms if not c.passed) or "no failures")),
        _idle(full, card, baseline_idle),
        Criterion("missed required actions", all(not r.missed for r in runs),
                  "none in the attention log" if all(not r.missed for r in runs) else
                  "; ".join(f"{r.name}: {m['actor']} {m['condition']} at T+{m['t']}" for r in runs for m in r.missed)),
    ]
    return GateResult(full=full, card=card, baseline_idle=baseline_idle, criteria=criteria)


def _outcome(full: list[RunMeasures], card: list[RunMeasures]) -> Criterion:
    """No card run stalls, fails to land, or ends without at least a PARTIAL delivery; card runs
    complete at least as often as full context."""
    stuck = [f"{r.name} ({r.outcome}{'' if r.landed else ', not landed'})" for r in card if r.failed_outcome]
    done = lambda runs: sum(1 for r in runs if r.outcome == "COMPLETE")  # noqa: E731
    passed = bool(card) and not stuck and done(card) >= done(full)
    detail = (f"card runs stalled, aborted or without a PARTIAL delivery: {', '.join(stuck) or 'none'}; "
              f"COMPLETE: card {done(card)} of {len(card)}, full context {done(full)} of {len(full)}")
    return Criterion("outcome", passed, detail)


def _idle(full: list[RunMeasures], card: list[RunMeasures], baseline_idle: int) -> Criterion:
    """The card runs' mean idle turns below the full-context runs' mean from the same gate."""
    a, b = _avg(full, "idle_turns"), _avg(card, "idle_turns")
    passed = a is not None and b is not None and b < a
    fmt = lambda v: "n/a" if v is None else f"{v:.1f}"  # noqa: E731
    return Criterion("idle turns", passed,
                     f"card mean {fmt(b)} {[r.idle_turns for r in card]} against full-context mean {fmt(a)} "
                     f"{[r.idle_turns for r in full]}; live2's {baseline_idle} for reference")


def render_report(result: GateResult) -> str:
    """The gate as Markdown: verdict, criteria, comparison, and every run."""
    lines = [f"# Phase 3 gate: {'PASSED' if result.passed else 'NOT PASSED'}", "",
             "| Criterion | Result | Detail |", "|---|---|---|"]
    lines += [f"| {c.name} | {'pass' if c.passed else 'FAIL'} | {c.detail} |" for c in result.criteria]
    lines += ["", "## Card-only context against full context (means)", "",
              "| Measure | Full context | Card | Change |", "|---|---|---|---|"]
    for label, attr in (("Turns", "turns"), ("Idle turns", "idle_turns"), ("Input tokens", "input_tokens"),
                        ("Output tokens", "output_tokens"), ("Cache-read tokens", "cache_read_tokens"), ("Prompt characters", "prompt_chars"),
                        ("Transmissions", "transmissions"), ("Extra transmissions", "extra_transmissions"),
                        ("Timeline holds", "holds")):
        a, b = _avg(result.full, attr), _avg(result.card, attr)
        change = "" if a in (None, 0) or b is None else f"{(b - a) / a:+.0%}"
        fmt = lambda v: "n/a" if v is None else f"{v:,.1f}".rstrip("0").rstrip(".")  # noqa: E731
        lines.append(f"| {label} | {fmt(a)} | {fmt(b)} | {change} |")
    lines += ["", "Criteria as revised on 2026-12-22 and 2026-12-23 (docs/PLAN.md, Phase 3): outcome added, "
              "and an aborted or undelivered card run fails it; idle turns against the full-context runs of this "
              "gate; comms check on card runs, counting check traffic only (other traffic on the net is "
              "reported, not failed).", ""]
    lines += ["", "## Runs", "",
              "| Run | Config | Outcome | Turns | Idle | Input tokens | Transmissions | Extra | Comms check | Missed |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for r in result.full + result.card:
        comms = "; ".join(
            f"{c.net} {'ok' if c.passed else 'FAIL'}"
            + ("" if c.complete else f" (no ack: {', '.join(sorted(set(c.owed) - set(c.acknowledged)))})")
            + (f" (repeat: {', '.join(c.repeated)})" if c.repeated else "")
            + (f" (out of order: {', '.join(c.out_of_order)})" if c.out_of_order else "")
            + (f" (early: {', '.join(c.early)})" if c.early else "")
            + (f" (called again: {', '.join(c.recalled)})" if c.recalled else "")
            + (f" (other traffic: #{', #'.join(map(str, c.other_traffic))})" if c.other_traffic else "")
            for c in r.comms) or "none"
        extra = "n/a" if r.extra_transmissions is None else f"{r.extra_transmissions:+d}"
        lines.append(f"| {r.name} | {r.configuration} | {r.outcome} | {r.turns} | {r.idle_turns} | "
                     f"{r.input_tokens:,} | {r.transmissions} | {extra} | {comms} | {len(r.missed)} |")
    return "\n".join(lines) + "\n"


def as_json(result: GateResult) -> dict[str, Any]:
    def run(r: RunMeasures) -> dict:
        data = asdict(r)
        data["comms_passed"] = r.comms_passed
        for net, check in zip(data["comms"], r.comms):
            net["complete"], net["passed"] = check.complete, check.passed
        return data
    return {"passed": result.passed, "baseline_idle": result.baseline_idle,
            "criteria": [asdict(c) for c in result.criteria],
            "full": [run(r) for r in result.full], "card": [run(r) for r in result.card]}


__all__ = ["BASELINE_IDLE_TURNS", "DEFAULT_MIN_RUNS", "GateResult", "NetCheck", "RunMeasures", "RunRecord",
           "as_json", "comms_check", "configuration_of", "evaluate", "idle_turns", "load_run", "measure",
           "missed_required_actions", "render_report", "transmissions"]
