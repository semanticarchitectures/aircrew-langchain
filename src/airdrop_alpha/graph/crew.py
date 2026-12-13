"""
Crew nodes: one agent turn as a transaction on the mission state.

A turn loads the world from graph state, lets the agent act on that private
copy through its tools, and commits world, messages and audit events together
when the agent finishes.  If the model call fails part-way, nothing is
committed and the checkpoint before the turn is still valid.

What an agent remembers is its own mission log: for each earlier turn, what it
heard, what it did and what it said.  Raw tool output from earlier turns is not
replayed into the prompt; the instruments are the source of truth and can be
read again.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from uuid import UUID

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig

from ..domain.comms import INTERPHONE, NON_AGENT_SENDERS, CrewMessage
from ..domain.world import World
from ..tools.context import TurnContext
from ..traces import FileTraceRecorder, TraceRecordingError, langsmith_run_id
from .state import MissionState, post_messages

#: Final text that reads like a radio call.  If a turn ends with this and nothing
#: was sent, the agent probably "spoke" without calling send_message.
_SPEECH = re.compile(
    r"^\W*(COMMANDER|COPILOT|NAVIGATOR|LOADMASTER|ATC|CREW|ALL STATIONS|CONDOR 71|ALPHA APPROACH)\b[,.:]",
    re.IGNORECASE)

NOW_MARKER = "=== NOW:"
LOG_MARKER = "=== YOUR MISSION LOG"
_BODY_LIMIT = 700


def _clip(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _header(message: CrewMessage, viewer: str) -> str:
    to = ", ".join("you" if r == viewer else r for r in message["to"])
    tag = f" ({message['kind']})" if message.get("kind") not in (None, "voice") else ""
    return f"[#{message['seq']} {message['channel']} {message['priority']}{tag}] {message['sender']} -> {to}"


def render_turn_prompt(
    *, callsign: str, clock_min: float, mission_phase: str, flight_phase: str,
    memory: list[str], omitted: int, incoming: list[CrewMessage], overheard: list[CrewMessage],
    authorized_actions: list[str] | None = None,
) -> str:
    """The single human message an agent receives for a turn.

    ``authorized_actions`` are the state-changing actions this agent's role is
    currently granted (Phase 2).  Showing them each turn makes the live grant
    model visible to the agent, so a reassignment is reflected in what it is
    told it may do.
    """
    parts = [f"{LOG_MARKER} (your earlier turns, oldest first) ==="]
    if omitted:
        parts.append(f"({omitted} older entries omitted)")
    parts.append("\n".join(memory) if memory else "(no earlier turns)")
    parts.append("")
    parts.append(f"{NOW_MARKER} T+{clock_min:g} min | {mission_phase} | aircraft: {flight_phase} ===")
    if authorized_actions is not None:
        granted = ", ".join(authorized_actions) if authorized_actions else "(none)"
        parts.append(f"YOUR CURRENT AUTHORIZED ACTIONS: {granted}")
    parts.append("INCOMING TRAFFIC (addressed to you):")
    for message in incoming:
        parts.append(_header(message, callsign))
        parts.append(message["body"])
        parts.append("")
    if overheard:
        parts.append("OVERHEARD ON THE INTERPHONE (not addressed to you; no response required):")
        for message in overheard:
            parts.append(f"{_header(message, callsign)}: {_clip(message['body'], 300)}")
        parts.append("")
    parts.append("Act with your tools. Speak only through send_message. "
                 "If nothing needs saying, end your turn without sending anything.")
    return "\n".join(parts)


def _summarise_result(name: str, content: Any) -> str:
    text = content if isinstance(content, str) else json.dumps(content, default=str)
    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        return _clip(text, 200)
    if not isinstance(payload, dict):
        return _clip(text, 200)
    if payload.get("denied"):
        return f"DENIED ({payload.get('rule')}): {payload.get('reason')}"
    if payload.get("error"):
        return f"ERROR: {_clip(payload['error'], 200)}"
    if name == "read_sop":
        return f"loaded {payload.get('document_name')}"
    if name == "execute_checklist":
        if payload.get("all_complete"):
            return f"{payload.get('checklist_name')} complete"
        opens = ", ".join(i["item"] for i in payload.get("open_items", []))
        return f"{payload.get('checklist_name')} NOT complete; open: {opens}"
    payload.pop("note", None)
    payload.pop("notes", None)
    return _clip(json.dumps(payload, default=str), 220)


def summarise_turn(
    *, clock_min: float, incoming: list[CrewMessage], new_messages: list, sent: list[CrewMessage],
) -> tuple[str, dict[str, int]]:
    """Build the mission-log entry for a finished turn, and count its usage."""
    stats = {"model_calls": 0, "tool_calls": 0, "input_tokens": 0, "output_tokens": 0,
             "cache_read_tokens": 0, "cache_write_tokens": 0}
    calls: dict[str, dict] = {}
    actions: list[str] = []
    note = ""
    for message in new_messages:
        if isinstance(message, AIMessage):
            stats["model_calls"] += 1
            usage = message.usage_metadata or {}
            stats["input_tokens"] += int(usage.get("input_tokens", 0) or 0)
            stats["output_tokens"] += int(usage.get("output_tokens", 0) or 0)
            details = usage.get("input_token_details") or {}
            stats["cache_read_tokens"] += int(details.get("cache_read", 0) or 0)
            # langchain-anthropic reports cache writes per TTL when the API gives the
            # breakdown, and zeroes "cache_creation" in that case.
            stats["cache_write_tokens"] += sum(int(details.get(key, 0) or 0) for key in (
                "cache_creation", "ephemeral_5m_input_tokens", "ephemeral_1h_input_tokens"))
            for call in message.tool_calls:
                calls[call["id"]] = call
            if not message.tool_calls and message.text:
                note = message.text
        elif isinstance(message, ToolMessage):
            stats["tool_calls"] += 1
            call = calls.get(message.tool_call_id, {"name": message.name or "tool", "args": {}})
            if call["name"] == "send_message":
                result = _summarise_result("send_message", message.content)
                if result.startswith("DENIED"):
                    actions.append(f"send_message to {call['args'].get('to')} -> {result}")
                continue
            args = ", ".join(f"{k}={_clip(json.dumps(v, default=str), 60)}" for k, v in call["args"].items())
            actions.append(f"{call['name']}({args}) -> {_summarise_result(call['name'], message.content)}")

    lines = [f"T+{clock_min:g}"]
    for message in incoming:
        lines.append(f"  HEARD #{message['seq']} from {message['sender']}: {_clip(message['body'], _BODY_LIMIT)}")
    for action in actions:
        lines.append(f"  DID {action}")
    for message in sent:
        lines.append(f"  SAID #{message['seq']} to {', '.join(message['to'])}: {_clip(message['body'], _BODY_LIMIT)}")
    if not actions and not sent:
        lines.append("  (took no action and stayed silent)")
    if note:
        lines.append(f"  NOTE {_clip(note, 300)}")
    stats["unsent_speech"] = int(bool(note) and not sent and bool(_SPEECH.match(str(note))))
    return "\n".join(lines), stats


def make_crew_node(callsign: str, agent: Any, knowledge_dir: Path,
                   traces_dir: Path | None = None):
    """
    Build the graph node that gives the seat ``callsign`` one turn.  The agent
    in the seat acts under the agent id the run's roster records for it.

    ``traces_dir`` is where decision traces are written (one
    ``traces_<run>.jsonl`` per run); defaults to ``traces/`` under the cwd.
    """
    traces_dir = Path(traces_dir) if traces_dir is not None else Path("traces")

    async def crew_turn(state: MissionState, config: RunnableConfig) -> dict:
        settings = state["scenario"]["settings"]
        world = World.model_validate(state["world"])
        log = state["log"]
        incoming = [log[seq - 1] for seq in state["inboxes"].get(callsign, [])]
        last_seen = state["last_seen"].get(callsign, 0)

        overheard: list[CrewMessage] = []
        seat = world.roster.seat(callsign)
        agent_id = seat.agent_id if seat else callsign
        if settings.get("party_line") and world.roster.interphone_of(callsign) is not None:
            mine = {m["seq"] for m in incoming}
            overheard = [m for m in log[last_seen:]
                         if m["channel"] == INTERPHONE and m["seq"] not in mine
                         and m["sender"] != callsign and callsign not in m["to"]]

        entries = state["memory"].get(callsign, [])
        keep = int(settings.get("memory_max_entries", 60))
        authorized = world.grant_model.actions_for_role(seat.role) if seat else []
        prompt = render_turn_prompt(
            callsign=callsign, clock_min=world.clock_min,
            mission_phase=state["timeline"]["mission_phase_name"],
            flight_phase=world.effective_phase,
            memory=entries[-keep:], omitted=max(0, len(entries) - keep),
            incoming=incoming, overheard=overheard,
            authorized_actions=authorized,
        )

        # Attach a decision-trace recorder for this turn with the run/checkpoint
        # context (umbrella decision-traces spec, R3.1/R3.2/R3.4).  Authorization
        # decisions made during the turn record a trace before they commit.
        run_id = state.get("run_id") or "run"
        checkpoint_id = (config or {}).get("configurable", {}).get("checkpoint_id")
        # When LangSmith tracing is on, the turn runs under a run ID chosen here
        # so each trace can name it in runRef.langsmith (task 4); None when off.
        ls_run_id = langsmith_run_id()
        recorder = FileTraceRecorder(run=run_id, directory=traces_dir)
        world.attach_recorder(recorder, run_id=run_id, checkpoint_id=checkpoint_id,
                              langsmith_run_id=ls_run_id)

        ctx = TurnContext(world=world, actor=agent_id, knowledge_dir=knowledge_dir)
        turn_number = state["counters"]["turns"] + 1
        turn_config: dict[str, Any] = {
            "recursion_limit": 4 * int(settings.get("max_model_calls_per_turn", 20)) + 10,
            "run_name": f"{callsign} turn {turn_number}",
            "tags": [f"role:{callsign}", f"agent:{agent_id}"],
            "metadata": {"callsign": callsign, "agent_id": agent_id, "sim_time_min": world.clock_min,
                         "run_id": state.get("run_id"), "turn": turn_number},
        }
        if ls_run_id is not None:
            turn_config["run_id"] = UUID(ls_run_id)
        try:
            result = await agent.ainvoke({"messages": [HumanMessage(prompt)]},
                                         context=ctx, config=turn_config)
        except TraceRecordingError as err:
            return _trace_failure_update(err, clock_min=world.clock_min, callsign=callsign,
                                         agent_id=agent_id, turn=turn_number)

        stamped, inboxes = post_messages(ctx.outbox, log_length=len(log),
                                         inboxes={**state["inboxes"], callsign: []},
                                         clock_min=world.clock_min)
        entry, stats = summarise_turn(clock_min=world.clock_min, incoming=incoming,
                                      new_messages=result["messages"][1:], sent=stamped)

        counters = dict(state["counters"])
        counters["turns"] = turn_number
        counters["burst_turns"] = counters.get("burst_turns", 0) + 1
        for key in ("model_calls", "tool_calls", "input_tokens", "output_tokens",
                    "cache_read_tokens", "cache_write_tokens"):
            counters[key] = counters.get(key, 0) + stats[key]
        by_agent = dict(counters.get("turns_by_agent", {}))
        by_agent[callsign] = by_agent.get(callsign, 0) + 1
        counters["turns_by_agent"] = by_agent

        attention = state.get("attention") or {}
        verdict = attention.get("verdict") if attention.get("callsign") == callsign else None

        events = world.drain_journal() + ctx.comms_events
        events.append({
            "type": "turn", "t": round(world.clock_min, 2), "actor": callsign, "agent_id": agent_id,
            "turn": turn_number,
            "heard": [m["seq"] for m in incoming], "sent": [m["seq"] for m in stamped],
            "silent": not stamped, "from_sim_only": all(m["sender"] in NON_AGENT_SENDERS for m in incoming),
            "attention": verdict,
            **stats,
        })

        return {
            "world": world.model_dump(),
            "log": stamped,
            "events": events,
            "traces": world.recorded_trace_ids(),
            "inboxes": inboxes,
            "memory": {**state["memory"], callsign: entries + [entry]},
            "last_seen": {**state["last_seen"], callsign: len(log)},
            "counters": counters,
        }

    crew_turn.__name__ = f"{callsign.lower()}_turn"
    return crew_turn


#: The run status set when a decision trace cannot be recorded.
TRACE_RECORDING_FAILED = "trace_recording_failed"


def _trace_failure_update(err: TraceRecordingError, *, clock_min: float, callsign: str,
                          agent_id: str, turn: int) -> dict:
    """
    The state update for a turn in which a decision trace could not be
    recorded (umbrella decision-traces task 5; design, error handling).

    Nothing from the turn commits: no world change, no messages, no memory
    entry.  The failure is written to the run's events and the run ends with
    status ``trace_recording_failed``; the scheduler routes a run that is not
    ``running`` to END.  Traces the turn wrote before the failure stay in the
    traces file and, absent from the run's committed state, are imported as
    uncommitted (design, replay).
    """
    t = round(clock_min, 2)
    return {
        "events": [
            {"type": "trace_record_failed", "t": t, "actor": callsign, "agent_id": agent_id,
             "turn": turn, "decision_point": err.decision_point, "decided_by": err.decided_by,
             "error": f"{type(err.cause).__name__}: {err.cause}"},
            {"type": "run_end", "t": t, "status": TRACE_RECORDING_FAILED,
             "detail": f"{callsign} turn {turn} discarded: {err}"},
        ],
        "status": TRACE_RECORDING_FAILED,
    }
