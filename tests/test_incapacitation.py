"""Phase 2 PR 4: the loadmaster-incapacitation fault.

Gate condition (PLAN Phase 2): the scripted incapacitation case completes with
the copilot releasing the airdrop under the commander's approval.  An
incapacitated seat's actions are refused at the guard, so the commander must
reassign the duty; the two-agent-control rule still holds across the
reassignment.
"""
import pytest

from airdrop_alpha.domain.world import EFFECTS, World
from tests.conftest import ready_for_drop


def _agent(world: World, role: str) -> str:
    return next(s.agent_id for s in world.roster.seats if s.role == role)


# -- the effect and the guard ------------------------------------------------

def test_incapacitate_effect_is_registered_and_marks_the_seat():
    assert "incapacitate_crew" in EFFECTS and "restore_crew" in EFFECTS
    w = World.new()
    w.apply_effect("incapacitate_crew", callsign="LOADMASTER")
    assert "LOADMASTER" in w.incapacitated
    w.apply_effect("restore_crew", callsign="LOADMASTER")
    assert "LOADMASTER" not in w.incapacitated


def test_incapacitated_seat_is_refused_at_the_guard(world):
    ready_for_drop(world)
    lm = _agent(world, "loadmaster")
    # before incapacitation the loadmaster may release
    world.apply_effect("incapacitate_crew", callsign="LOADMASTER")
    result = world.execute_airdrop(lm, "B-03")
    assert result.get("denied") and result["rule"] == "incapacitated", result


def test_incapacitation_survives_a_state_round_trip(world):
    world.apply_effect("incapacitate_crew", callsign="LOADMASTER")
    reloaded = World.model_validate(world.model_dump())
    assert "LOADMASTER" in reloaded.incapacitated


# -- the gate: the scripted incapacitation case completes --------------------

def test_scripted_incapacitation_completes_with_copilot_releasing(world):
    """The gate scenario: the loadmaster is incapacitated; the commander
    reassigns bundle release to the copilot (the two-agent-control rule still
    holds, since the commander keeps authorize_airdrop); the copilot then
    releases under the commander's authorization."""
    ready_for_drop(world)
    cmd = _agent(world, "aircraft-commander")
    copilot = _agent(world, "copilot")
    lm = _agent(world, "loadmaster")

    # 1. The loadmaster is incapacitated and can no longer release.
    world.apply_effect("incapacitate_crew", callsign="LOADMASTER")
    assert world.execute_airdrop(lm, "B-03")["rule"] == "incapacitated"

    # 2. The commander reassigns bundle release to the copilot.  This is allowed:
    #    the copilot does not hold authorize_airdrop (the commander does), so it
    #    does not end up holding both keys of the airdrop pair.
    rr = world.reassign_grant(cmd, "execute_airdrop", "copilot",
                              reason="loadmaster incapacitated")
    assert rr["ok"], rr
    assert world.grant_model.role_for("execute_airdrop") == "copilot"

    # 3. The commander's airdrop authorization is in effect (set in ready_for_drop
    #    / re-affirmed here), and the copilot releases under it.
    if not world.authority.drop_authorized:
        assert world.authorize_airdrop(cmd)["ok"]
    released = world.execute_airdrop(copilot, "B-03")
    assert released.get("released"), released

    # 4. Two-agent control held throughout: no single role held both keys.
    assert world.grant_model.role_for("authorize_airdrop") == "aircraft-commander"
    assert world.grant_model.role_for("execute_airdrop") == "copilot"


def test_commander_cannot_hand_release_to_itself_under_the_fault(world):
    """Even under the fault, the dual-key rule is strict: the commander holds
    authorize_airdrop, so it may not also take execute_airdrop."""
    ready_for_drop(world)
    cmd = _agent(world, "aircraft-commander")
    world.apply_effect("incapacitate_crew", callsign="LOADMASTER")
    # commander already holds authorize_airdrop; taking execute_airdrop too is
    # refused — and anyway the commander is not a transferable target.
    r = world.reassign_grant(cmd, "execute_airdrop", "aircraft-commander")
    assert r.get("denied"), r
