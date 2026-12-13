"""Wake rules (Phase 3 PR 3, graph/wake.py).

A card-policy seat with no traffic is woken when a procedure it runs comes due
or a condition it had met is lost.  Mission-log seats are never woken.  The
nominal scripted mission has no wakes at all: its traffic always reaches a seat
before a rule would, so the rules add no idle turns.
"""
import pytest

from airdrop_alpha.domain.world import World
from airdrop_alpha.graph.wake import addressed_by, due_card, find_wake, snapshot, wake_reasons
from airdrop_alpha.procedures.cards import card_set_by_id
from airdrop_alpha.runner import run_mission
from airdrop_alpha.scenario import load_scenario

V2 = "airdrop_alpha_v2"


def _without_carp_call(**settings):
    """The mission without the timeline's call to NAVIGATOR to compute the CARP,
    so nothing tells NAVIGATOR that its DZ preparation is due."""
    scenario = load_scenario(**settings)
    scenario["timeline"] = [item for item in scenario["timeline"]
                            if not (item["kind"] == "event" and item.get("inject_to") == ["NAVIGATOR"]
                                    and "Compute the CARP" in (item.get("message") or ""))]
    return scenario


def _wakes(result):
    return [e for e in result.state["events"] if e["type"] == "wake"]


# ------------------------------------------------------------ the rules


def test_a_procedure_the_role_runs_is_due_when_it_is_in_hand():
    card_set = card_set_by_id(V2)
    world = World()
    card = due_card(card_set, "navigator", "dz_approach", world)
    assert card is not None and card.id == "dz-preparation"
    watch = {"card": "waypoint-report", "conditions": {}}
    assert wake_reasons(watch, card_set, "navigator", "dz_approach", world) == \
        [f"your procedure is due: {card.name}"]
    # not again once the seat has had it in hand
    assert wake_reasons(snapshot(card_set, "navigator", "dz_approach", world), card_set, "navigator",
                        "dz_approach", world) == []


def test_a_procedure_someone_else_runs_or_a_recurring_one_is_never_due():
    card_set = card_set_by_id(V2)
    world = World()
    assert due_card(card_set, "loadmaster", "dz_approach", world) is None      # NAVIGATOR runs dz-preparation
    assert due_card(card_set, "navigator", "enroute", world) is None           # waypoint-report is recurring


def test_a_lost_condition_wakes_the_seat_that_runs_its_procedure():
    card_set = card_set_by_id(V2)
    world = World()                                    # no taxi clearance
    watch = {"card": "ground-checklists", "conditions": {"taxi_clearance": True}}
    assert wake_reasons(watch, card_set, "copilot", "engine_start_departure", world) == \
        ["no longer met: Taxi clearance received from ATC"]


def test_a_condition_becoming_met_wakes_nobody():
    card_set = card_set_by_id(V2)
    world = World()
    world.observe_transmissions([
        {"seq": 1, "sender": "COPILOT", "to": ["ATC"], "body": "Alpha Approach, CONDOR 71, radio check.",
         "channel": "RADIO"},
        {"seq": 2, "sender": "ATC", "to": ["COPILOT"], "body": "CONDOR 71, loud and clear.", "channel": "RADIO"},
    ])
    watch = snapshot(card_set, "copilot", "pre_mission", world)
    watch["conditions"]["radio_check"] = False                 # it was not met at the seat's last turn
    assert world.check("radio_check")
    assert wake_reasons(watch, card_set, "copilot", "pre_mission", world) == []


def test_a_seat_the_next_timeline_item_addresses_is_not_woken():
    world = World()
    state = {"roster": [{"callsign": "NAVIGATOR", "manifest": {"context_policy": "card", "card_set": V2}}],
             "timeline": {"mission_phase": "dz_approach"},
             "wake_watch": {"NAVIGATOR": {"card": "waypoint-report", "conditions": {}}}}
    _, wake = find_wake(state, world, None)
    assert wake and wake["callsign"] == "NAVIGATOR"
    call = {"kind": "event", "inject_to": ["NAVIGATOR"]}
    assert addressed_by(call, world) == {"NAVIGATOR"}
    assert find_wake(state, world, call) == ({}, None)


def test_a_seat_is_not_woken_for_the_state_it_starts_in():
    world = World()
    state = {"roster": [{"callsign": "NAVIGATOR", "manifest": {"context_policy": "card", "card_set": V2}}],
             "timeline": {"mission_phase": "dz_approach"}, "wake_watch": {}}
    first, wake = find_wake(state, world, None)
    assert wake is None and first["NAVIGATOR"]["card"] == "dz-preparation"


def test_mission_log_and_incapacitated_seats_are_never_woken():
    world = World()
    world.incapacitated = ["LOADMASTER"]
    state = {"roster": [{"callsign": "NAVIGATOR", "manifest": {}},
                        {"callsign": "LOADMASTER", "manifest": {"context_policy": "card", "card_set": V2}}],
             "timeline": {"mission_phase": "dz_approach"},
             "wake_watch": {"NAVIGATOR": {"card": None, "conditions": {}},
                            "LOADMASTER": {"card": None, "conditions": {}}}}
    assert find_wake(state, world, None) == ({}, None)


# ------------------------------------------------------------ in a run


@pytest.mark.asyncio
async def test_the_nominal_mission_on_cards_has_no_wakes():
    result = await run_mission(load_scenario(), crew="scripted-card", run_id="wk0")
    assert _wakes(result) == []
    assert result.scorecard["outcome"] == "COMPLETE"


@pytest.mark.asyncio
async def test_with_no_call_a_card_seat_is_woken_when_its_procedure_comes_due():
    result = await run_mission(_without_carp_call(), crew="scripted-card", run_id="wk1")
    wakes = _wakes(result)
    assert wakes and wakes[0]["actor"] == "NAVIGATOR"
    assert wakes[0]["reasons"] == ["your procedure is due: CARP, drop preparation and Romeo-4 transit"]
    assert wakes[0]["t"] == 49                                   # the DZ approach phase starts
    # the woken turn is recorded as such, with the procedure in hand and the reason in its prompt
    turn = next(e for e in result.state["events"] if e["type"] == "turn" and e.get("wake"))
    assert turn["actor"] == "NAVIGATOR" and turn["attention"] == "wake" and turn["heard"] == []
    assert turn["card"] == "dz-preparation" and turn["wake"] == wakes[0]["reasons"]
    # woken once for it, not again on every quiet moment
    assert sum(1 for w in wakes if w["actor"] == "NAVIGATOR" and "due" in w["reasons"][0]) == 1


@pytest.mark.asyncio
async def test_mission_log_crews_and_runs_with_wake_rules_off_are_not_woken():
    assert _wakes(await run_mission(_without_carp_call(), crew="scripted", run_id="wk2")) == []
    off = await run_mission(_without_carp_call(wake_rules=False), crew="scripted-card", run_id="wk3")
    assert _wakes(off) == []


def test_a_woken_seat_is_told_why_in_its_prompt():
    from airdrop_alpha.graph.crew import render_card_prompt

    prompt, card_id = render_card_prompt(
        world=World(), callsign="NAVIGATOR", role="navigator", mission_phase="Phase 4 - DZ Approach & Airdrop",
        phase_id="dz_approach", card_set=card_set_by_id(V2), log=[], events=[], incoming=[], overheard=[],
        authorized_actions=[], wake=["your procedure is due: CARP, drop preparation and Romeo-4 transit"])
    assert card_id == "dz-preparation"
    assert "WOKEN WITHOUT TRAFFIC: your procedure is due: CARP, drop preparation and Romeo-4 transit" in prompt
