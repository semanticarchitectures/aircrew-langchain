"""Handoff version 2 (GeneralistV5) and refiling a flight plan.

gate-v4-1 (2026-12-21) stalled in PREFLIGHT: ATC approved the flight plan and
issued the IFR clearance, then COPILOT, flying card-only context, filed the
same plan again.  Refiling replaced the plan, silently cancelling the approval
and the assigned squawk.  Two fixes: refiling the plan already on file changes
nothing, and handoff version 2 shows a seat its own actions this phase and
marks the card steps already done.
"""
from airdrop_alpha.agents.types import (
    AGENT_TYPES, CREW_TYPES, GENERALIST_V4, GENERALIST_V5, fingerprint_type,
)
from airdrop_alpha.domain.roster import COPILOT
from airdrop_alpha.procedures.cards import card_set_by_id
from airdrop_alpha.procedures.context import (
    Selection, phase_actions, render_card, render_handoff,
)
from airdrop_alpha.runner import run_mission
from airdrop_alpha.scenario import load_scenario

PLAN = dict(route="KIRO WPT-ALPHA WPT-BRAVO DZ-ALPHA WPT-CHARLIE KIRO", alternate="KSAW")


def _cleared(world):
    """gate-v4-1's first minute: file, approve, IFR clearance, set the squawk."""
    world.file_flight_plan("COPILOT", **PLAN)
    world.approve_flight_plan("ATC")
    world.issue_clearance("ATC", "IFR", "Cleared to Iron Mountain as filed", 180)
    world.set_transponder("COPILOT", world.atc.flight_plan["squawk"])
    return world


def test_refiling_the_plan_on_file_keeps_the_approval_and_squawk(world):
    _cleared(world)
    squawk = world.atc.flight_plan["squawk"]
    result = world.file_flight_plan("COPILOT", **PLAN)
    assert result["unchanged"] and result["approved"] and squawk in result["status"]
    assert world.atc.flight_plan["approved"] and world.atc.flight_plan["squawk"] == squawk
    assert world.check("squawk_set")


def test_an_amended_plan_says_it_cancels_the_approval(world):
    _cleared(world)
    result = world.file_flight_plan("COPILOT", route="KIRO WPT-ALPHA DZ-ALPHA KIRO", alternate="KSAW")
    assert result["superseded_approved_plan"] and "cancelled" in result["status"]
    assert not world.atc.flight_plan["approved"] and world.atc.flight_plan["squawk"] is None


def test_handoff_v2_lists_own_actions_and_marks_card_steps_done(world):
    _cleared(world)
    world.execute_checklist("COPILOT", "PREFLIGHT")
    cards = card_set_by_id("airdrop_alpha_v3")
    events = list(world.journal)
    card = render_card(Selection(cards.card("ifr-clearance"), "test"), world=world, role=COPILOT,
                       actions=phase_actions(events))
    file_step = next(line for line in card.splitlines() if "[tool: file_flight_plan]" in line)
    approve_step = next(line for line in card.splitlines() if "[tool: approve_flight_plan]" in line)
    assert "\u2713 done T+0" in file_step and "\u2713 done T+0" in approve_step
    handoff = render_handoff(world=world, callsign="COPILOT", phase_id="pre_mission", card_set=cards,
                             role=COPILOT, log=[], events=events, exclude_seqs=set(), show_actions=True)
    assert "Your actions this phase (oldest first):" in handoff
    assert "file_flight_plan" in handoff and "set_transponder" in handoff
    assert "execute_checklist (checklist=PREFLIGHT, complete=" in handoff


def test_a_checklist_left_open_is_marked_tried_not_done(world):
    world.execute_checklist("COPILOT", "PREFLIGHT")       # flight plan not filed: items open
    cards = card_set_by_id("airdrop_alpha_v3")
    card = next(c for c in cards.cards if any(s.tool == "execute_checklist" and s.by == COPILOT for s in c.steps))
    text = render_card(Selection(card, "test"), world=world, role=COPILOT, actions=phase_actions(world.journal))
    line = next(l for l in text.splitlines() if "[tool: execute_checklist]" in l)
    assert "(tried T+0: not complete)" in line and "\u2713" not in line


def test_handoff_v1_is_unchanged(world):
    _cleared(world)
    cards = card_set_by_id("airdrop_alpha_v3")
    events = list(world.journal)
    v1 = render_handoff(world=world, callsign="COPILOT", phase_id="pre_mission", card_set=cards,
                        role=COPILOT, log=[], events=events, exclude_seqs=set())
    assert "Your actions this phase" not in v1
    card = render_card(Selection(cards.card("ifr-clearance"), "test"), world=world, role=COPILOT)
    assert "\u2713" not in card


def test_generalist_v5_is_v4_with_handoff_version_2():
    assert GENERALIST_V5.fingerprint == fingerprint_type(GENERALIST_V5)
    assert GENERALIST_V5.fingerprint != GENERALIST_V4.fingerprint
    for name in ("model", "max_tokens", "prompts", "middleware", "protocol", "context_policy",
                 "qualified_roles", "card_set"):
        assert getattr(GENERALIST_V5, name) == getattr(GENERALIST_V4, name), name
    assert (GENERALIST_V4.handoff, GENERALIST_V5.handoff) == (1, 2)
    assert "handoff" not in GENERALIST_V4.manifest() and GENERALIST_V5.manifest()["handoff"] == 2
    assert CREW_TYPES["scripted-card"] == "ScriptedNominalCardV4"
    assert AGENT_TYPES["ScriptedNominalCardV4"].handoff == 2


def test_the_v5_order_seats_generalist_v5():
    from pathlib import Path

    from airdrop_alpha.agents.types import bind_roster

    order = Path(__file__).resolve().parents[1] / "scenarios" / "airdrop_alpha_v5.order.yaml"
    seats = bind_roster(load_scenario(order=order)["order"]["roster"], crew="live", environ={})
    assert len(seats) == 5 and {s["type"] for s in seats} == {"GeneralistV5"}
    assert {s["manifest"]["handoff"] for s in seats} == {2}


async def test_the_scripted_card_crew_flies_handoff_v2_to_completion():
    result = await run_mission(load_scenario(), crew="scripted-card", run_id="handoff-v2")
    assert result.scorecard["outcome"] == "COMPLETE"
