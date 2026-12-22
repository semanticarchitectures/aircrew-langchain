"""The Phase 3 gate report (gate.py, ``airdrop gate``).

The gate reads recorded runs; it never runs a model.  These tests measure the
live2 baseline, rehearse the whole gate on scripted runs recorded the way
``airdrop run`` records them, and check that each criterion fails when it
should.
"""
import copy
from pathlib import Path

import pytest

from airdrop_alpha.cli import main
from airdrop_alpha.gate import (
    CARD, FULL, configuration_of, evaluate, idle_turns, load_run, measure, missed_required_actions,
    render_report,
)
from airdrop_alpha.observer import RunRecorder
from airdrop_alpha.runner import run_mission
from airdrop_alpha.scenario import load_scenario

BASELINE = Path(__file__).parent.parent / "baselines" / "GeneralistV1" / "live2"
NETS = load_scenario()["order"]["nets"]


async def _record(tmp_path: Path, crew: str, run_id: str):
    recorder = RunRecorder(tmp_path, run_id)
    result = await run_mission(load_scenario(), crew=crew, run_id=run_id, on_update=recorder.on_update)
    recorder.close(result.scorecard)
    return load_run(tmp_path, run_id)


# ------------------------------------------------------------ the baseline


def test_the_baseline_has_37_idle_turns_of_102():
    record = load_run(BASELINE)
    assert idle_turns(record.events) == (102, 37, 317170)
    assert configuration_of(record) == FULL


def test_the_baseline_predates_the_comms_check():
    measures = measure(load_run(BASELINE), NETS)
    assert [c.net for c in measures.comms] == ["interphone", "approach"]
    assert not measures.comms_passed and not any(c.called for c in measures.comms)
    assert measures.missed == []


# ------------------------------------------------------------ a scripted rehearsal


@pytest.mark.asyncio
async def test_the_gate_passes_on_scripted_runs_of_each_configuration(tmp_path):
    full = [measure(await _record(tmp_path, "scripted", f"f{i}"), NETS, 70) for i in range(3)]
    card = [measure(await _record(tmp_path, "scripted-card", f"c{i}"), NETS, 70) for i in range(3)]
    assert {r.configuration for r in full} == {FULL} and {r.configuration for r in card} == {CARD}
    result = evaluate(full, card)
    # Scripted crews play the same playbook under both policies, so their idle
    # turns tie and "card mean below full-context mean" cannot pass on them;
    # every other criterion does.  Live runs are what the idle criterion is for.
    verdicts = {c.name: c.passed for c in result.criteria}
    assert verdicts.pop("idle turns") is False, render_report(result)
    assert all(verdicts.values()), render_report(result)
    assert {r.idle_turns for r in full} == {r.idle_turns for r in card}
    run = card[0]
    assert run.comms_passed and run.extra_transmissions == 0 and run.missed == [] and not run.stalled
    assert run.idle_turns < 37 and run.prompt_chars < full[0].prompt_chars
    report = render_report(result)
    assert "| outcome | pass |" in report and "| c2 | card | COMPLETE |" in report
    # one idle turn fewer per card run and the gate passes
    for r in card:
        r.idle_turns -= 1
    assert evaluate(full, card).passed


def test_the_gate_command_reads_runs_recorded_by_airdrop_run(tmp_path):
    for crew, run_id in (("scripted", "f1"), ("scripted-card", "c1")):
        assert main(["run", "--crew", crew, "--no-db", "--quiet", "--logs", str(tmp_path), "--run-id", run_id]) == 0
    out = tmp_path / "gate.md"
    code = main(["gate", "--logs", str(tmp_path), "--full", "f1", "--card", "c1", "--min-runs", "1",
                 "--out", str(out)])
    # idle turns tie on scripted runs (see above): the one criterion that fails
    assert code == 1
    report = out.read_text()
    assert report.startswith("# Phase 3 gate: NOT PASSED") and out.with_suffix(".json").is_file()
    assert [line.split(" | ")[0] for line in report.splitlines() if "| FAIL |" in line] == ["| idle turns"]
    # too few runs for the default of three of each
    assert main(["gate", "--logs", str(tmp_path), "--full", "f1", "--card", "c1"]) == 1


# ------------------------------------------------------------ each criterion fails when it should


@pytest.fixture(scope="module")
def scripted(tmp_path_factory):
    import asyncio
    path = tmp_path_factory.mktemp("runs")
    return asyncio.run(_record(path, "scripted", "base"))


def _with(record, *, messages=None, events=None):
    other = copy.deepcopy(record)
    if messages is not None:
        other.messages = messages
    if events is not None:
        other.events = events
    return other


def _insert(record, after_seq, message):
    """The record with ``message`` transmitted right after ``after_seq``."""
    other = copy.deepcopy(record)
    shift = lambda seq: seq + 1 if seq > after_seq else seq  # noqa: E731
    other.messages = [{**m, "seq": shift(m["seq"])} for m in other.messages]
    other.messages.insert(after_seq, {**message, "seq": after_seq + 1})
    other.events = [{**e, "seq": shift(e["seq"])} if "seq" in e and e["type"].startswith("comms_check") else e
                    for e in other.events]
    return other


def _ack(record, member):
    return next(e for e in record.events if e["type"] == "comms_check_ack" and e["member"] == member)


def test_a_repeated_acknowledgement_fails_the_comms_check(scripted):
    ack = _ack(scripted, "NAVIGATOR")
    repeat = next(m for m in scripted.messages if m["seq"] == ack["seq"])
    check = measure(_insert(scripted, ack["seq"], repeat), NETS).comms[0]
    assert check.repeated == ["NAVIGATOR"] and check.extra_traffic == [ack["seq"] + 1] and not check.passed


def test_a_repeat_from_the_last_station_called_is_still_caught(scripted):
    ack = _ack(scripted, "LOADMASTER")
    repeat = next(m for m in scripted.messages if m["seq"] == ack["seq"])
    check = measure(_insert(scripted, ack["seq"], repeat), NETS).comms[0]
    assert check.repeated == ["LOADMASTER"] and not check.passed


def test_extra_traffic_on_the_net_fails_the_comms_check(scripted):
    ack = _ack(scripted, "COPILOT")
    chatter = {"sender": "NAVIGATOR", "to": ["LOADMASTER"], "channel": "INTERPHONE",
               "body": "LOADMASTER, NAVIGATOR. Cargo looks good."}
    check = measure(_insert(scripted, ack["seq"], chatter), NETS).comms[0]
    assert check.extra_traffic == [ack["seq"] + 1] and not check.passed


def test_an_acknowledgement_out_of_order_or_missing_fails_the_comms_check(scripted):
    events = [{**e, "in_order": False} if e["type"] == "comms_check_ack" and e["member"] == "LOADMASTER" else e
              for e in scripted.events]
    assert measure(_with(scripted, events=events), NETS).comms[0].out_of_order == ["LOADMASTER"]
    events = [e for e in scripted.events if not (e["type"] == "comms_check_ack" and e["member"] == "ATC")]
    approach = measure(_with(scripted, events=events), NETS).comms[1]
    assert not approach.complete and not approach.passed


def test_a_hold_after_traffic_was_set_aside_is_a_missed_required_action(scripted):
    turn = next(i for i, e in enumerate(scripted.events) if e["type"] == "turn" and e["actor"] == "COPILOT")
    events = scripted.events[:turn + 1] + [
        {"type": "attention", "t": 3.0, "actor": "COPILOT", "verdict": "note", "seqs": [7], "records": []},
        {"type": "gate_hold", "t": 4.0, "item": "Takeoff", "item_id": "flight:takeoff",
         "unmet": ["takeoff_clearance"], "hold_number": 1, "slip_min": 2.0},
    ]
    [missed] = missed_required_actions(_with(scripted, events=events))
    assert missed["actor"] == "COPILOT" and missed["condition"] == "takeoff_clearance" and missed["set_aside"] == [7]
    # a turn in between means the model saw it: not missed
    events.insert(-1, {"type": "turn", "t": 3.5, "actor": "COPILOT", "silent": True})
    assert missed_required_actions(_with(scripted, events=events)) == []


def test_idle_turns_not_below_full_context_and_too_few_runs_fail_the_gate(scripted):
    run = measure(scripted, NETS)
    card = copy.deepcopy(run)
    card.configuration, card.idle_turns = CARD, run.idle_turns
    result = evaluate([run] * 3, [card] * 3)
    assert {c.name: c.passed for c in result.criteria}["idle turns"] is False   # equal is not below
    card.idle_turns = run.idle_turns - 1
    assert {c.name: c.passed for c in evaluate([run] * 3, [card] * 3).criteria}["idle turns"] is True
    assert not evaluate([run], [card]).criteria[0].passed


def test_runs_in_the_wrong_group_fail_the_gate(scripted):
    run = measure(scripted, NETS)
    result = evaluate([run] * 3, [run] * 3)
    assert {c.name: c.passed for c in result.criteria}["configurations"] is False


def test_a_run_whose_seats_mix_context_policies_is_refused(scripted):
    mixed = copy.deepcopy(scripted)
    mixed.roster[0]["type"] = "ScriptedNominalCardV2"
    with pytest.raises(ValueError, match="mixed context policies"):
        configuration_of(mixed)


def test_the_v3_order_seats_generalist_v3_for_live_gate_runs():
    """`airdrop run --order scenarios/airdrop_alpha_v3.order.yaml` flies the
    card configuration live; the standard order flies GeneralistV1."""
    from airdrop_alpha.agents.types import bind_roster

    scenarios = Path(__file__).parent.parent / "scenarios"
    v3 = load_scenario(order=scenarios / "airdrop_alpha_v3.order.yaml")
    standard = load_scenario()
    seats = bind_roster(v3["order"]["roster"], crew="live", environ={})
    assert {s["type"] for s in seats} == {"GeneralistV3"}
    assert {s["manifest"]["context_policy"] for s in seats} == {"card"}
    assert {s["manifest"]["card_set"] for s in seats} == {"airdrop_alpha_v2"}
    # the same mission otherwise: callsigns, roles, nets, route and timeline
    strip = lambda order: {k: v for k, v in order.items() if k not in ("roster", "source")}  # noqa: E731
    assert strip(v3["order"]) == strip(standard["order"])
    assert [(s["callsign"], s["role"]) for s in v3["order"]["roster"]] == \
        [(s["callsign"], s["role"]) for s in standard["order"]["roster"]]


def test_a_stalled_card_run_fails_the_outcome_criterion(scripted):
    """gate-v4-1 stalled on the ground and passed every original criterion."""
    run = measure(scripted, NETS)
    card = [copy.deepcopy(run) for _ in range(3)]
    for r in card:
        r.configuration = CARD
    card[0].outcome, card[0].landed = "STALLED", False
    outcome = next(c for c in evaluate([run] * 3, card).criteria if c.name == "outcome")
    assert not outcome.passed and "stalled or not landed: base" in outcome.detail
    # fewer COMPLETE card runs than full-context runs also fails
    card[0].outcome, card[0].landed = "PARTIAL", True
    assert not next(c for c in evaluate([run] * 3, card).criteria if c.name == "outcome").passed
    full = [copy.deepcopy(run) for _ in range(3)]
    full[0].outcome = "PARTIAL"
    assert next(c for c in evaluate(full, card).criteria if c.name == "outcome").passed


def test_the_comms_check_is_judged_on_card_runs_full_context_is_reference(scripted):
    run = measure(scripted, NETS)
    card = copy.deepcopy(run)
    card.configuration = CARD
    full = copy.deepcopy(run)
    full.comms[0].extra_traffic = [99]                      # a full-context failure
    crit = next(c for c in evaluate([full] * 3, [card] * 3).criteria if c.name == "comms check")
    assert crit.passed and "for reference: base/interphone" in crit.detail
    card.comms[0].extra_traffic = [99]
    assert not next(c for c in evaluate([full] * 3, [card] * 3).criteria if c.name == "comms check").passed
