"""
The attention step (target design §4.4).

One step runs per agent between the traffic waiting for it and that agent's
turn.  It returns one of four verdicts:

- ``ignore``  — nothing here needs this agent; drop the traffic, no model call,
  no mission-log entry.
- ``note``    — worth remembering but needs no reply; record a one-line note in
  the agent's mission log, no model call.
- ``routine`` — a routine acknowledgement is expected; the main model still runs
  (v1 does not script replies), but the turn is flagged routine so the gate can
  tell genuine reasoning turns from rote ones.
- ``wake``    — wake the main model: a decision, an abnormal condition, or
  anything addressed to this agent that is not plainly routine.

Version 1 is rules in code.  Every classification is logged as an
``attention`` event so that misses — traffic that should have woken the model
but did not — can be counted against the gate.  A classifier model can replace
:func:`classify` later without touching the scheduler or the crew node.

The step is deliberately conservative: when a rule does not clearly place a
message, it escalates (``wake``), because a missed required action is the
failure the gate measures, and a needless wake only costs tokens.
"""
from __future__ import annotations

from typing import Literal

from ..domain.comms import (
    CrewMessage, NON_AGENT_SENDERS, PRIORITY_RANK, SCENARIO_SENDER,
)

Verdict = Literal["ignore", "note", "routine", "wake"]

#: Verdicts in increasing order of attention, so a batch takes its strongest.
_ORDER: dict[Verdict, int] = {"ignore": 0, "note": 1, "routine": 2, "wake": 3}

#: Message kinds that carry an abnormal condition or a hard directive: they
#: wake the main model when the message is directed at this agent alone, and
#: are at least a note when broadcast to a group (the agent must register the
#: decision, but a group FYI solicits no reply from each recipient).
DIRECTIVE_KINDS = frozenset({"authorization", "abort", "emergency", "decision"})

#: Kinds that, when only overheard (not addressed to the agent), are worth a
#: note but need no reply.
NOTE_KINDS = frozenset({"clearance", "advisory", "waypoint", "system"})


def _addressed(message: CrewMessage, callsign: str) -> bool:
    return callsign in (message.get("to") or [])


def _is_scenario_inject(message: CrewMessage) -> bool:
    """An inject from the scenario/evaluator: an event in the world, aimed here."""
    return message.get("kind") == "inject" or message.get("sender") == SCENARIO_SENDER


def classify_message(message: CrewMessage, callsign: str) -> tuple[Verdict, str]:
    """Classify one waiting message for the seat ``callsign``.

    Returns ``(verdict, reason)``; the reason is logged and, for ``note``,
    becomes the mission-log line.

    The rules are deliberately conservative on *addressed* traffic: anything
    reaching this agent wakes (or is marked routine but still runs), because a
    recipient may owe a readback or an action by role even when the body
    solicits none, and a missed required action is the failure the gate
    measures.  The saving comes from *overheard* traffic — party-line chatter
    and group FYIs from non-agent senders — which is noted without a model
    call.
    """
    priority = message.get("priority", "ROUTINE")
    kind = message.get("kind")
    addressed = _addressed(message, callsign)
    seq = message.get("seq")

    # Emergencies always wake, addressed or not: an abnormal condition on the
    # net is everyone's business.
    if PRIORITY_RANK.get(priority, 0) >= PRIORITY_RANK["EMERGENCY"]:
        return "wake", f"emergency traffic (#{seq})"

    # A scenario/evaluator inject aimed at this agent is an event it must act on.
    if _is_scenario_inject(message) and addressed:
        return "wake", f"scenario event addressed to you (#{seq})"

    # Directive kinds carry a decision or a hard instruction.  They always wake
    # when they reach this agent: a recipient may owe a readback or an action,
    # and missing one is the failure the gate measures.  (A narrower rule that
    # treated group broadcasts as notes suppressed turns the mission relied on.)
    if kind in DIRECTIVE_KINDS:
        if addressed:
            return "wake", f"{kind} traffic (#{seq})"
        return "note", f"overheard {kind} (#{seq})"

    if addressed:
        if PRIORITY_RANK.get(priority, 0) >= PRIORITY_RANK["URGENT"]:
            return "wake", f"urgent traffic addressed to you (#{seq})"
        # Addressed traffic wakes the model: a recipient may owe a readback by
        # role even when the body solicits none, and the mission choreography
        # relies on those turns.  A "routine" verdict marks a plainly routine
        # direct call so the gate can tell rote turns from reasoning ones, but
        # the model still runs — v1 does not script replies.
        return "routine", f"routine traffic addressed to you (#{seq})"

    # Not addressed to this agent: overheard on the party line, or a group FYI
    # from a non-agent sender (ATC clearance copied to the crew, a system
    # advisory).  Worth a note; needs no reply; no model call.
    if kind in NOTE_KINDS or message.get("sender") in NON_AGENT_SENDERS:
        return "note", f"overheard {kind or 'traffic'} (#{seq})"
    return "note", f"overheard (#{seq})"


def classify(incoming: list[CrewMessage], callsign: str) -> tuple[Verdict, list[dict]]:
    """Classify all traffic waiting for ``callsign``.

    Returns the strongest verdict over the batch and a per-message log of
    ``{seq, verdict, reason}`` records.  Empty traffic is ``ignore``.
    """
    if not incoming:
        return "ignore", []
    verdict: Verdict = "ignore"
    records: list[dict] = []
    for message in incoming:
        v, reason = classify_message(message, callsign)
        records.append({"seq": message.get("seq"), "verdict": v, "reason": reason})
        if _ORDER[v] > _ORDER[verdict]:
            verdict = v
    return verdict, records


def note_line(records: list[dict], clock_min: float) -> str:
    """A one-line mission-log entry for a turn resolved without a model call."""
    reasons = "; ".join(r["reason"] for r in records) or "nothing requiring action"
    return f"T+{clock_min:g} (attention) noted without replying: {reasons}"
