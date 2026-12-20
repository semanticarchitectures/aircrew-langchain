"""The comms check (Phase 3 PR 3; target design §2 item 6, MISSION_BRIEF_ALPHA 9.1).

The station running the check calls each member of its net and each member
acknowledges once.  Calls and acknowledgements are recognised from posted
traffic (World.observe_transmissions), so no tool and no tool schema changed:
GeneralistV1's pinned fingerprint still matches live2.
"""
import pytest

from airdrop_alpha.agents.playbooks import COMMANDER, NOMINAL, scripted_models
from airdrop_alpha.agents.scripted import Rule, say
from airdrop_alpha.agents.types import (
    AGENT_TYPES, GENERALIST_V1, GENERALIST_V2, GENERALIST_V3, fingerprint_type,
)
from airdrop_alpha.domain.comms import INTERPHONE, RADIO
from airdrop_alpha.domain.world import World
from airdrop_alpha.runner import run_mission
from airdrop_alpha.scenario import load_scenario


def _msg(seq, sender, to, body, channel=INTERPHONE):
    return {"seq": seq, "sender": sender, "to": to, "body": body, "channel": channel}


def _events(world, kind):
    return [e for e in world.drain_journal() if e["type"] == kind]


# ------------------------------------------------------------ recognition


def test_a_call_and_its_acknowledgement_are_recorded_in_order():
    w = World()
    w.observe_transmissions([
        _msg(1, "COMMANDER", ["COPILOT"], "COPILOT, COMMANDER. Interphone check, how do you read?"),
        _msg(2, "COPILOT", ["COMMANDER"], "COMMANDER, COPILOT. Loud and clear."),
    ])
    check = w.comms_checks["interphone"]
    assert check.station == "COMMANDER" and check.called == ["COPILOT"] and check.acknowledged == ["COPILOT"]
    assert not w.check("interphone_check")          # NAVIGATOR and LOADMASTER still owe


def test_the_check_completes_when_every_member_has_acknowledged():
    w = World()
    seq = 0
    for member in ("COPILOT", "NAVIGATOR", "LOADMASTER"):
        seq += 2
        w.observe_transmissions([
            _msg(seq - 1, "COMMANDER", [member], f"{member}, COMMANDER. Interphone check, how do you read?"),
            _msg(seq, member, ["COMMANDER"], f"COMMANDER, {member}. Loud and clear."),
        ])
    assert w.check("interphone_check")
    acks = _events(w, "comms_check_ack")
    assert [a["member"] for a in acks] == ["COPILOT", "NAVIGATOR", "LOADMASTER"]
    assert all(a["in_order"] for a in acks)


def test_a_report_that_the_check_is_complete_is_not_a_call():
    w = World()
    w.observe_transmissions([_msg(1, "COMMANDER", ["NAVIGATOR"], "NAVIGATOR, COMMANDER. Interphone check complete.")])
    assert "interphone" not in w.comms_checks


def test_a_member_acknowledges_once_and_only_while_called():
    w = World()
    w.observe_transmissions([
        _msg(1, "NAVIGATOR", ["COMMANDER"], "COMMANDER, NAVIGATOR. Loud and clear."),   # before any call
        _msg(2, "COMMANDER", ["NAVIGATOR"], "NAVIGATOR, COMMANDER. Interphone check, how do you read?"),
        _msg(3, "NAVIGATOR", ["COPILOT"], "COPILOT, NAVIGATOR. Loud and clear."),       # not to the station
        _msg(4, "NAVIGATOR", ["COMMANDER"], "COMMANDER, NAVIGATOR. Loud and clear."),
        _msg(5, "NAVIGATOR", ["COMMANDER"], "COMMANDER, NAVIGATOR. Loud and clear."),   # a repeat
    ])
    assert w.comms_checks["interphone"].acknowledged == ["NAVIGATOR"]
    assert [a["seq"] for a in _events(w, "comms_check_ack")] == [4]


def test_an_acknowledgement_out_of_call_order_is_flagged():
    w = World()
    w.observe_transmissions([
        _msg(1, "COMMANDER", ["ALL"], "ALL STATIONS, COMMANDER. Interphone check."),
        _msg(2, "COMMANDER", ["COPILOT", "NAVIGATOR", "LOADMASTER"], "All stations, COMMANDER. Interphone check."),
        _msg(3, "LOADMASTER", ["COMMANDER"], "COMMANDER, LOADMASTER. Loud and clear."),
    ])
    assert w.comms_checks["interphone"].called == ["COPILOT", "NAVIGATOR", "LOADMASTER"]
    [ack] = _events(w, "comms_check_ack")
    assert ack["member"] == "LOADMASTER" and ack["in_order"] is False


def test_the_radio_check_is_run_by_the_crew_member_on_the_net():
    """The approach net has no control station; the check is run from the
    aircraft by its member aboard, COPILOT, and ATC answers."""
    w = World()
    assert w.comms_check_station("approach") == "COPILOT"
    w.observe_transmissions([
        _msg(1, "COPILOT", ["ATC"], "Alpha Approach, CONDOR 71, radio check, how do you read?", RADIO),
        _msg(2, "ATC", ["COPILOT"], "CONDOR 71, Alpha Approach, reading you loud and clear.", RADIO),
    ])
    assert w.check("radio_check") and not w.check("interphone_check")


def test_traffic_on_the_wrong_channel_is_not_part_of_a_nets_check():
    w = World()
    w.observe_transmissions([
        _msg(1, "COPILOT", ["ATC"], "Alpha Approach, CONDOR 71, radio check.", INTERPHONE),
    ])
    assert "approach" not in w.comms_checks


def test_the_comms_check_is_persisted_with_the_world():
    w = World()
    w.observe_transmissions([_msg(1, "COMMANDER", ["COPILOT"], "COPILOT, COMMANDER. Interphone check.")])
    again = World.model_validate(w.model_dump())
    assert again.comms_checks["interphone"].called == ["COPILOT"]


# ------------------------------------------------------------ the mission


@pytest.mark.asyncio
async def test_the_scripted_crew_runs_the_check_once_in_order_before_takeoff():
    result = await run_mission(load_scenario(), crew="scripted", run_id="cc")
    events = result.state["events"]
    calls = [e for e in events if e["type"] == "comms_check_call"]
    acks = [e for e in events if e["type"] == "comms_check_ack"]
    assert [(c["net"], c["member"]) for c in calls] == [
        ("interphone", "COPILOT"), ("interphone", "NAVIGATOR"), ("interphone", "LOADMASTER"), ("approach", "ATC")]
    assert [(a["net"], a["member"]) for a in acks] == [(c["net"], c["member"]) for c in calls]
    assert all(a["in_order"] for a in acks)
    # each node acknowledges once: one transmission each between its call and the next call
    log = {m["seq"]: m for m in result.state["log"]}
    for call, ack in zip(calls, acks):
        assert ack["seq"] == call["seq"] + 1, (call, ack)
        assert log[ack["seq"]]["sender"] == ack["member"]
    # both checks complete before the aircraft takes off
    world = World.model_validate(result.state["world"])
    assert world.check("interphone_check") and world.check("radio_check")
    takeoff = next(i for i, e in enumerate(events) if e["type"] == "flight_phase" and e["phase"] == "takeoff")
    assert max(events.index(a) for a in acks) < takeoff


@pytest.mark.asyncio
async def test_a_crew_that_skips_the_check_is_held_short_of_takeoff():
    """The timeline will not take off until both checks are complete; a crew
    that never runs them is held, told what is missing, and stalls."""
    skip = [Rule(r"Engine Start checklist complete",
                 [[say("COPILOT", "COPILOT, COMMANDER. Contact Ground for taxi to runway two-seven-left.")]])
            if rule.when == r"Engine Start checklist complete" else rule for rule in COMMANDER]
    models = scripted_models({**NOMINAL, "COMMANDER": skip})
    result = await run_mission(load_scenario(), crew=models, run_id="skip")
    assert result.scorecard["outcome"] == "STALLED"
    [stalled] = [e for e in result.state["events"] if e["type"] == "stalled"]
    assert set(stalled["unmet"]) == {"interphone_check", "radio_check"}
    holds = [m for m in result.state["log"] if m.get("meta", {}).get("hold")]
    assert holds and "Interphone check complete" in holds[0]["body"]


# ------------------------------------------------------------ cards and types


@pytest.mark.asyncio
async def test_on_card_set_v2_the_check_is_flown_with_its_cards_in_hand():
    result = await run_mission(load_scenario(), crew="scripted-card", run_id="cc-card")
    log = {m["seq"]: m for m in result.state["log"]}
    turns = [e for e in result.state["events"] if e["type"] == "turn"]
    called = [t for t in turns if any("Interphone check, how do you read" in log[s]["body"] for s in t["heard"])]
    assert {t["actor"] for t in called} == {"COPILOT", "NAVIGATOR", "LOADMASTER"}
    assert all(t["card"] == "interphone-check" for t in called)
    atc = [t for t in turns if t["actor"] == "ATC" and any("radio check" in log[s]["body"] for s in t["heard"])]
    assert atc and all(t["card"] == "radio-check" for t in atc)
    assert result.scorecard["outcome"] == "COMPLETE"


def test_generalist_v3_is_v2_flying_card_set_v2():
    assert GENERALIST_V3.fingerprint == fingerprint_type(GENERALIST_V3)
    # V1 and V2 still name what they named before the comms check was added
    assert GENERALIST_V1.fingerprint == fingerprint_type(GENERALIST_V1)
    assert GENERALIST_V2.fingerprint == fingerprint_type(GENERALIST_V2)
    for name in ("model", "max_tokens", "prompts", "middleware", "qualified_roles", "context_policy", "protocol"):
        assert getattr(GENERALIST_V3, name) == getattr(GENERALIST_V2, name), name
    assert (GENERALIST_V2.card_set, GENERALIST_V3.card_set) == ("airdrop_alpha_v1", "airdrop_alpha_v2")
    assert AGENT_TYPES["ScriptedNominalCardV1"].card_set == "airdrop_alpha_v1"
    assert AGENT_TYPES["ScriptedNominalCardV2"].card_set == "airdrop_alpha_v2"
