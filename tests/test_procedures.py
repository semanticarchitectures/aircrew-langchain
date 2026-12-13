"""Procedure cards and card-scoped context (Phase 3 PR 2, target design §4.3)."""
import textwrap

import pytest

from airdrop_alpha.agents.scripted import split_prompt
from airdrop_alpha.agents.types import (
    AGENT_TYPES,
    GENERALIST_V1,
    GENERALIST_V2,
    bind_roster,
    fingerprint_type,
)
from airdrop_alpha.domain.comms import make_message
from airdrop_alpha.domain.roster import (
    AIRCRAFT_COMMANDER,
    COPILOT,
    LOADMASTER,
    NAVIGATOR,
)
from airdrop_alpha.graph.crew import LOG_MARKER, NOW_MARKER, render_card_prompt
from airdrop_alpha.procedures.cards import (
    CardSetError,
    card_set_by_id,
    card_set_path,
    load_card_set,
)
from airdrop_alpha.procedures.context import (
    CARD_MARKER,
    HANDOFF_MARKER,
    STANDING_MARKER,
    is_complete,
    render_card,
    select_card,
)
from airdrop_alpha.runner import run_mission
from airdrop_alpha.scenario import load_scenario

PHASES = ["pre_mission", "engine_start_departure", "enroute", "dz_approach", "recovery"]


@pytest.fixture(scope="module")
def cards():
    return card_set_by_id("airdrop_alpha_v1")


def _msg(seq, sender, to, body, **kw):
    return dict(make_message(sender=sender, to=to, body=body, **kw), seq=seq, t=0.0)


# ------------------------------------------------------------------ the card set


def test_card_set_loads_and_every_card_has_a_source(cards, scenario):
    assert [i["phase_id"] for i in scenario["timeline"] if i["kind"] == "mission_phase"] == PHASES
    load_card_set(card_set_path("airdrop_alpha_v1"), phases=PHASES)      # raises on any problem
    assert len(cards.cards) >= 10
    for card in cards.cards:
        assert card.source or (card.representative and card.note), card.id
        assert card.steps and card.run_by in card.roles


def test_a_bad_card_set_is_rejected_with_every_reason(tmp_path):
    bad = tmp_path / "bad.cards.yaml"
    bad.write_text(textwrap.dedent("""
        card_set:
          id: bad
          mission: airdrop-alpha
          cards:
            - id: one
              name: One
              run_by: flight-engineer
              phases: [cruise_phase]
              steps:
                - {by: loadmaster, do: Fly the aircraft., tool: authorize_airdrop}
              completion: [door_closed, warp_drive_ready, "checklist:NOT A CHECKLIST"]
              source:
                - {doc: LM_SOP, section: "99. NO SUCH SECTION"}
                - {doc: NO_SUCH_DOC, section: "1. ANY"}
            - id: two
              name: Two
              run_by: copilot
              phases: [enroute]
              steps: [{by: copilot, do: Something.}]
    """))
    with pytest.raises(CardSetError) as err:
        load_card_set(bad, phases=PHASES)
    problems = "\n".join(err.value.problems)
    for expected in ("unknown role 'flight-engineer'", "'authorize_airdrop' is not in the loadmaster tool set",
                     "unknown completion condition 'warp_drive_ready'", "unknown checklist",
                     "unknown mission phase 'cruise_phase'", "'99. NO SUCH SECTION' not found in LM_SOP",
                     "source document 'NO_SUCH_DOC'", "card 'two': no source"):
        assert expected in problems, expected


# ------------------------------------------------------------------ selection


def test_the_first_open_procedure_of_the_phase_is_in_hand(cards, world):
    pick = select_card(cards, role=AIRCRAFT_COMMANDER, phase_id="pre_mission", incoming=[], world=world)
    assert pick.card_id == "mission-brief"
    world.authority.go_nogo.append({"log_id": 1, "decision": "GO", "reason": "", "t": 1.0})
    assert is_complete(cards.card("mission-brief"), world)
    pick = select_card(cards, role=AIRCRAFT_COMMANDER, phase_id="pre_mission", incoming=[], world=world)
    assert pick.card_id == "ground-checklists"
    pick = select_card(cards, role=COPILOT, phase_id="pre_mission", incoming=[], world=world)
    assert pick.card_id == "ifr-clearance"


def test_triggers_put_a_card_in_hand_whatever_the_phase(cards, world):
    abort = _msg(7, "LOADMASTER", ["COMMANDER"], "ALL STATIONS, LOADMASTER. ABORT AIRDROP. ABORT AIRDROP.",
                 kind="abort")
    pick = select_card(cards, role=AIRCRAFT_COMMANDER, phase_id="enroute", incoming=[abort], world=world)
    assert pick.card_id == "airdrop-abort" and "#7" in pick.reason
    passing = _msg(8, "SIM", ["NAVIGATOR"], "CONDOR 71 is passing WPT ALPHA at T+30 min.")
    pick = select_card(cards, role=NAVIGATOR, phase_id="enroute", incoming=[passing], world=world)
    assert pick.card_id == "waypoint-report"
    # A trigger outside the card's phases does not apply.
    pick = select_card(cards, role=NAVIGATOR, phase_id="pre_mission", incoming=[passing], world=world)
    assert pick.card_id == "mission-brief"


def test_when_the_phase_is_done_the_last_procedure_stays_in_hand(cards, world):
    world.authority.go_nogo.append({"log_id": 1, "decision": "GO", "reason": "", "t": 1.0})
    pick = select_card(cards, role=LOADMASTER, phase_id="pre_mission", incoming=[], world=world)
    assert pick.card_id == "mission-brief" and "just completed" in pick.reason


def test_a_card_moves_with_a_reassigned_grant(cards, world):
    card = cards.card("door-and-release")
    before = render_card(select_card(cards, role=COPILOT, phase_id="dz_approach", incoming=[], world=world),
                         world=world, role=COPILOT)
    assert "door-and-release" not in before
    world.grant_model.reassign("execute_airdrop", COPILOT)
    pick = select_card(cards, role=COPILOT, phase_id="dz_approach",
                       incoming=[], world=world)
    # dz-preparation is still open and comes first in the card set; the drop card is the copilot's too now.
    assert pick.card_id == "dz-preparation"
    text = render_card(type(pick)(card, "test"), world=world, role=COPILOT)
    assert "YOU (COPILOT) [holds the execute_airdrop grant; card names LOADMASTER]: Release bundles" in text
    assert "YOU (COPILOT): Open the door" not in text          # open_door was not reassigned


# ------------------------------------------------------------------ the prompt


def test_card_prompt_has_standing_card_handoff_and_no_mission_log(cards, world):
    log = [
        _msg(1, "COMMANDER", ["COPILOT"], "COPILOT, COMMANDER. Earlier direction."),
        _msg(2, "ATC", ["COPILOT"], "CONDOR 71, Alpha Approach. New clearance."),
    ]
    prompt, card_id = render_card_prompt(
        world=world, callsign="COPILOT", role=COPILOT, mission_phase="Phase 1", phase_id="pre_mission",
        card_set=cards, log=log, events=[], incoming=[log[1]], overheard=[],
        authorized_actions=["file_flight_plan"])
    assert card_id == "ifr-clearance"
    assert LOG_MARKER not in prompt
    for marker in (STANDING_MARKER, CARD_MARKER, HANDOFF_MARKER, NOW_MARKER):
        assert marker in prompt
    standing, rest = prompt.split(CARD_MARKER, 1)
    assert "YOUR CURRENT AUTHORIZED ACTIONS: file_flight_plan" in standing
    handoff, now = rest.split(HANDOFF_MARKER, 1)[1].split(NOW_MARKER, 1)
    assert "Earlier direction" in handoff and "New clearance" not in handoff    # this turn's traffic is in NOW
    assert "New clearance" in now and "YOUR CURRENT AUTHORIZED ACTIONS" not in now
    # The scripted model treats only the handoff as the record.
    record, _ = split_prompt(prompt)
    assert "Earlier direction" in record and "file_flight_plan" not in record


# ------------------------------------------------------------------ types


def test_generalist_v2_differs_from_v1_only_in_context():
    assert GENERALIST_V2.fingerprint == fingerprint_type(GENERALIST_V2)
    assert GENERALIST_V1.fingerprint == fingerprint_type(GENERALIST_V1)
    for name in ("model", "max_tokens", "prompts", "middleware", "qualified_roles"):
        assert getattr(GENERALIST_V2, name) == getattr(GENERALIST_V1, name), name
    v1, v2 = GENERALIST_V1.manifest(), GENERALIST_V2.manifest()
    assert "context_policy" not in v1 and "card_set" not in v1           # recorded manifests unchanged
    assert v2["context_policy"] == "card" and v2["card_set"] == "airdrop_alpha_v1"
    assert AGENT_TYPES["ScriptedNominalCardV1"].manifest()["context_policy"] == "card"


def test_an_order_can_seat_generalist_v2(scenario):
    roster = [dict(s, agent_id=s["agent_id"].replace("GeneralistV1", "GeneralistV2"))
              for s in scenario["order"]["roster"]]
    bound = bind_roster(roster, "live", environ={})
    assert all(s["manifest"]["context_policy"] == "card" for s in bound)


# ------------------------------------------------------------------ a whole run

@pytest.mark.asyncio
async def test_scripted_crew_flies_the_same_mission_on_cards_with_less_context():
    log_run = await run_mission(load_scenario(), crew="scripted", run_id="log")
    card_run = await run_mission(load_scenario(), crew="scripted-card", run_id="card")
    assert card_run.scorecard["outcome"] == "COMPLETE" and card_run.scorecard["cargo"]["delivered"] == 5
    # Same transmissions in the same order: the card context carried what the playbook needs.
    assert [(m["sender"], m["body"]) for m in card_run.state["log"]] == \
        [(m["sender"], m["body"]) for m in log_run.state["log"]]
    card_turns = [e for e in card_run.state["events"] if e["type"] == "turn"]
    log_turns = [e for e in log_run.state["events"] if e["type"] == "turn"]
    assert all(t["context"] == "card" and t["card"] for t in card_turns)
    assert all(t["context"] == "mission_log" and "card" not in t for t in log_turns)
    assert sum(t["prompt_chars"] for t in card_turns) < 0.7 * sum(t["prompt_chars"] for t in log_turns)
    # The mission log is still recorded under the card policy.
    assert card_run.state["memory"] == log_run.state["memory"]
