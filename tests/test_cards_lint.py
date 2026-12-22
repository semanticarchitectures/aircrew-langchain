"""Card steps carry the tool their text asks for (card set v3).

Found in a live GeneralistV3 gate run (2026-12-21): card set v2's ATC step
"Approve the flight plan and issue the IFR clearance" carried only
issue_clearance, so ATC never called approve_flight_plan, no squawk was
assigned, and PREFLIGHT held until the run stalled.
"""
from airdrop_alpha.agents.types import AGENT_TYPES, CREW_TYPES, GENERALIST_V3, GENERALIST_V4, fingerprint_type
from airdrop_alpha.procedures.cards import card_set_by_id, tool_mismatches, validate_card_set
from airdrop_alpha.runner import run_mission
from airdrop_alpha.scenario import load_scenario


def test_card_set_v3_has_no_step_whose_text_outruns_its_tool():
    assert tool_mismatches(card_set_by_id("airdrop_alpha_v3")) == []
    assert validate_card_set(card_set_by_id("airdrop_alpha_v3")) == []


def test_the_lint_finds_the_v2_defects_v3_fixes():
    # v1 and v2 stay as flown (their fingerprints are pinned); this records
    # what is wrong with them so the lint itself is tested.
    found = tool_mismatches(card_set_by_id("airdrop_alpha_v2"))
    assert any("ifr-clearance" in f and "approve_flight_plan" in f for f in found)
    assert {f.split(" step ")[0] for f in found} == {"ifr-clearance", "dz-preparation",
                                                      "door-and-release", "airdrop-abort"}


def test_v3_atc_approves_the_flight_plan_before_the_ifr_clearance():
    card = next(c for c in card_set_by_id("airdrop_alpha_v3").cards if c.id == "ifr-clearance")
    tools = [s.tool for s in card.steps if s.by == "air-traffic-controller"]
    assert tools == ["approve_flight_plan", "issue_clearance"]


def test_generalist_v4_is_v3_flying_card_set_v3():
    assert GENERALIST_V4.fingerprint == fingerprint_type(GENERALIST_V4)
    assert GENERALIST_V4.fingerprint != GENERALIST_V3.fingerprint
    for name in ("model", "max_tokens", "prompts", "middleware", "protocol", "context_policy", "qualified_roles"):
        assert getattr(GENERALIST_V4, name) == getattr(GENERALIST_V3, name), name
    assert GENERALIST_V4.card_set == "airdrop_alpha_v3"
    assert AGENT_TYPES["ScriptedNominalCardV3"].card_set == "airdrop_alpha_v3"
    assert AGENT_TYPES[CREW_TYPES["scripted-card"]].card_set == "airdrop_alpha_v3"


def test_the_v4_order_seats_generalist_v4():
    from pathlib import Path
    order = Path(__file__).resolve().parents[1] / "scenarios" / "airdrop_alpha_v4.order.yaml"
    from airdrop_alpha.agents.types import bind_roster

    seats = bind_roster(load_scenario(order=order)["order"]["roster"], crew="live", environ={})
    assert len(seats) == 5
    assert {s["type"] for s in seats} == {"GeneralistV4"}
    assert {s["manifest"]["card_set"] for s in seats} == {"airdrop_alpha_v3"}


async def test_the_scripted_card_crew_flies_card_set_v3_to_completion():
    result = await run_mission(load_scenario(), crew="scripted-card", run_id="lint-v3")
    assert result.scorecard["outcome"] == "COMPLETE"
    turns = [e for e in result.state["events"] if e["type"] == "turn"]
    assert any(t["actor"] == "ATC" and t.get("card") == "ifr-clearance" for t in turns)
