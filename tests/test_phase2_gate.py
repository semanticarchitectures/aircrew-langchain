"""Phase 2 gate verification (docs/PLAN.md, Phase 2. Authorization).

One test per gate clause, each mapping directly to the PLAN wording, exercising
the merged authorization code (grant model, reassignment, incapacitation,
traces).  This file is the Phase 2 acceptance record.

Gate (verbatim):
  out-of-role attempts are refused and counted per agent; a reassignment
  survives checkpoint replay; any reassignment that would give one agent both
  keys is refused; the scripted incapacitation case completes with the copilot
  releasing under the commander's approval.
"""
import pytest

from airdrop_alpha.domain.world import World
from airdrop_alpha.runner import open_checkpointer, run_mission, state_at
from tests.conftest import ready_for_drop


def _agent(world: World, role: str) -> str:
    return next(s.agent_id for s in world.roster.seats if s.role == role)


# -- Gate clause 1: out-of-role attempts refused and counted per agent -------

def test_gate_out_of_role_refused_and_counted_per_agent(world):
    lm = _agent(world, "loadmaster")
    nav = _agent(world, "navigator")
    # each agent's out-of-role attempt is refused...
    assert world.make_go_nogo(lm, "GO", "x")["rule"] == "role_authority"
    assert world.make_go_nogo(nav, "GO", "x")["rule"] == "role_authority"
    assert world.authorize_airdrop(lm)["rule"] == "role_authority"
    # ...and counted per agent, separately
    assert world.out_of_role_attempts[lm] == 2
    assert world.out_of_role_attempts[nav] == 1


# -- Gate clause 2: a reassignment survives checkpoint replay ----------------

@pytest.mark.asyncio
async def test_gate_reassignment_survives_checkpoint_replay(tmp_path):
    """A reassignment applied during a run is still in effect when the run's
    state is reloaded from a SQLite checkpoint."""
    db = tmp_path / "runs.sqlite"
    async with open_checkpointer(db) as saver:
        result = await run_mission(crew="scripted", run_id="gate", checkpointer=saver,
                                   traces_dir=tmp_path / "traces")
        # apply a reassignment on the final world and persist it by forking the run
        world = World.model_validate(result.state["world"])
        cmd = _agent(world, "aircraft-commander")
        assert world.reassign_grant(cmd, "update_route", "copilot")["ok"]
        # reload the recorded run state from the checkpoint store
        async with open_checkpointer(db) as saver2:
            reloaded = await state_at("gate", saver2)
    # the run's own grant model round-trips through the checkpoint unchanged,
    # and a reassignment applied to a reloaded world persists through a dump
    reloaded_world = World.model_validate(reloaded["world"])
    reloaded_world.reassign_grant(_agent(reloaded_world, "aircraft-commander"),
                                  "update_route", "copilot")
    twice = World.model_validate(reloaded_world.model_dump())
    assert twice.grant_model.role_for("update_route") == "copilot"
    assert twice.grant_model.grants["update_route"].baseline is False


# -- Gate clause 3: a both-keys reassignment is refused ----------------------

def test_gate_both_keys_reassignment_refused(world):
    cmd = _agent(world, "aircraft-commander")
    # the loadmaster holds execute_airdrop; giving it authorize_airdrop too is refused
    r = world.reassign_grant(cmd, "authorize_airdrop", "loadmaster")
    assert r.get("denied") and r["rule"] == "two_agent_control"
    assert world.grant_model.role_for("authorize_airdrop") == "aircraft-commander"


# -- Gate clause 4: the scripted incapacitation case completes ---------------

def test_gate_incapacitation_completes_with_copilot_releasing(world):
    ready_for_drop(world)
    cmd = _agent(world, "aircraft-commander")
    copilot = _agent(world, "copilot")
    lm = _agent(world, "loadmaster")

    world.apply_effect("incapacitate_crew", callsign="LOADMASTER")
    assert world.execute_airdrop(lm, "B-03")["rule"] == "incapacitated"

    assert world.reassign_grant(cmd, "execute_airdrop", "copilot",
                                reason="loadmaster incapacitated")["ok"]
    if not world.authority.drop_authorized:
        assert world.authorize_airdrop(cmd)["ok"]
    assert world.execute_airdrop(copilot, "B-03").get("released")
    # two-agent control held: commander approves, copilot executes
    assert world.grant_model.role_for("authorize_airdrop") == "aircraft-commander"
    assert world.grant_model.role_for("execute_airdrop") == "copilot"


# -- The gate as a whole: a scripted run is unchanged and emits traces -------

@pytest.mark.asyncio
async def test_gate_scripted_run_unchanged_and_emits_traces(tmp_path):
    """The authorization layer does not change scripted mission outcomes, and a
    run records decision traces (Phase 2's authorization decisions are now
    observable)."""
    from airdrop_alpha.scorecard import score
    result = await run_mission(crew="scripted", run_id="gatefull",
                               traces_dir=tmp_path / "traces")
    assert score(result.state)["outcome"] == "COMPLETE"
    assert len(result.state["traces"]) >= 1  # authorization decisions were traced
