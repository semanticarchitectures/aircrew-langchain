"""The attention step in a running scripted mission (§4.4).

The scripted crew is choreographed so that every addressed turn produces the
traffic the next step needs; it has no genuinely idle turns to cut.  So the
property to hold here is **safety**: with the attention step on, the mission
outcome and every transmission are unchanged, and a classification is logged
for every dispatched turn.  The idle-turn and token savings are a property of
the *live* (model) crew and are measured against the recorded ``live2``
baseline by the Phase 3 gate harness, not here.

What the step does resolve without a model call, even for the scripted crew, is
traffic that is *not addressed* to the acting seat — party-line overhears and
group FYIs — which never carried a required action.
"""
import pytest

from airdrop_alpha.runner import run_mission
from airdrop_alpha.scenario import load_scenario

pytestmark = pytest.mark.asyncio


async def _run(**overrides):
    scenario = load_scenario(party_line=True, **overrides)
    return await run_mission(scenario, crew="scripted", run_id="att")


async def test_attention_step_is_safe_outcome_and_transmissions_unchanged():
    on = await _run(attention_step=True)
    off = await _run(attention_step=False)
    assert on.scorecard["outcome"] == off.scorecard["outcome"] == "COMPLETE"
    # Every transmission, in order, is identical with the step on or off.
    assert [m["body"] for m in on.state["log"]] == [m["body"] for m in off.state["log"]]


async def test_attention_log_is_produced_for_every_dispatched_turn():
    on = await _run(attention_step=True)
    attn = [e for e in on.state["events"] if e["type"] == "attention"]
    assert attn, "the attention step should log a classification for every seat it considers"
    turns = [e for e in on.state["events"] if e["type"] == "turn"]
    # A turn runs the model only on a routine/wake verdict.
    assert all(t.get("attention") in ("routine", "wake") for t in turns)


async def test_resolved_turns_dropped_only_non_actionable_traffic():
    """Any turn the step resolved without a model call (note/ignore) contained
    only traffic classified note/ignore — never a wake/routine message swept
    away.  This is the audit the gate needs: no required action is missed."""
    on = await _run(attention_step=True)
    resolved = [e for e in on.state["events"]
                if e["type"] == "attention" and e["verdict"] in ("ignore", "note")]
    for ev in resolved:
        for rec in ev["records"]:
            assert rec["verdict"] in ("ignore", "note"), rec


async def test_with_the_step_off_no_attention_bookkeeping_is_written():
    off = await _run(attention_step=False)
    assert not [e for e in off.state["events"] if e["type"] == "attention"]
    assert "attention_resolved" not in off.state["counters"]
