"""Attention step (§4.4): per-message classification rules and batch verdict."""
from airdrop_alpha.domain.comms import make_message
from airdrop_alpha.graph.attention import classify, classify_message, note_line


def msg(to, *, priority="ROUTINE", kind="voice", sender="COMMANDER", seq=1, channel="INTERPHONE"):
    m = make_message(sender=sender, to=to if isinstance(to, list) else [to],
                     body="x", priority=priority, channel=channel, kind=kind)
    m["seq"] = seq
    return m


# -- single-message rules ----------------------------------------------------

def test_emergency_wakes_even_when_overheard():
    v, _ = classify_message(msg(["COMMANDER"], priority="EMERGENCY"), "COPILOT")
    assert v == "wake"


def test_directive_kinds_wake_when_addressed():
    assert classify_message(msg(["COPILOT"], kind="authorization"), "COPILOT")[0] == "wake"
    assert classify_message(msg(["COPILOT"], kind="decision"), "COPILOT")[0] == "wake"
    assert classify_message(msg(["COPILOT"], kind="abort"), "COPILOT")[0] == "wake"


def test_broadcast_directive_wakes_each_recipient():
    # A decision/authorization reaching an agent always wakes it: a recipient
    # may owe a readback or a downstream action, and the mission choreography
    # relies on those turns running.
    v, _ = classify_message(
        msg(["COPILOT", "NAVIGATOR", "LOADMASTER"], kind="decision"), "NAVIGATOR")
    assert v == "wake"


def test_urgent_addressed_wakes():
    v, _ = classify_message(msg(["COPILOT"], priority="URGENT"), "COPILOT")
    assert v == "wake"


def test_routine_addressed_is_routine():
    # Addressed to this agent (directly or in a group) -> routine; the model
    # still runs, since a recipient may owe a readback by role.
    assert classify_message(msg(["COPILOT"], priority="ROUTINE"), "COPILOT")[0] == "routine"
    assert classify_message(
        msg(["COPILOT", "NAVIGATOR", "LOADMASTER"], priority="ROUTINE"), "NAVIGATOR")[0] == "routine"


def test_scenario_inject_addressed_wakes():
    m = make_message(sender="SCENARIO_RUNNER", to=["NAVIGATOR"], body="engine 3 surging",
                     priority="ROUTINE", channel="SIM", kind="inject")
    m["seq"] = 7
    assert classify_message(m, "NAVIGATOR")[0] == "wake"


def test_overheard_routine_is_note_not_reply():
    # Addressed to the commander; the copilot only overhears it.
    v, reason = classify_message(msg(["COMMANDER"], priority="ROUTINE"), "COPILOT")
    assert v == "note"
    assert "overheard" in reason


# -- batch verdict -----------------------------------------------------------

def test_empty_traffic_is_ignore():
    assert classify([], "COPILOT") == ("ignore", [])


def test_batch_takes_the_strongest_verdict():
    batch = [
        msg(["COMMANDER"], priority="ROUTINE", seq=1),          # note (overheard)
        msg(["COPILOT"], priority="ROUTINE", seq=2),            # routine (addressed)
        msg(["COPILOT"], priority="URGENT", seq=3),             # wake
    ]
    verdict, records = classify(batch, "COPILOT")
    assert verdict == "wake"
    assert [r["seq"] for r in records] == [1, 2, 3]
    assert [r["verdict"] for r in records] == ["note", "routine", "wake"]


def test_note_line_mentions_each_reason():
    _, records = classify([msg(["COMMANDER"], seq=4)], "COPILOT")
    line = note_line(records, 12.0)
    assert "T+12" in line and "#4" in line
