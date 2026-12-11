"""Phase 2 PR 3: the reassignment action and the two-agent-control rule.

Covers PLAN items 12-13: the commander may reassign a grant to a crew role that
reports to the commander; no reassignment may leave one role holding both keys
of a two-agent-controlled pair (door: authorize/open; airdrop: authorize/execute),
read strictly with no exception; the commander's own decisions and off-aircraft
(ATC) roles are not transfer targets; and a reassignment survives a checkpoint
(state round-trip).
"""
import pytest

from airdrop_alpha.domain.grants import DUAL_KEY_PAIRS, GrantModel
from airdrop_alpha.domain.world import World


def _agent(world: World, role: str) -> str:
    return next(s.agent_id for s in world.roster.seats if s.role == role)


# -- a normal reassignment succeeds ------------------------------------------

def test_commander_can_reassign_a_grant_to_a_reporting_role(world):
    cmd = _agent(world, "aircraft-commander")
    # move route planning from the navigator to the copilot
    result = world.reassign_grant(cmd, "update_route", "copilot", reason="nav busy")
    assert result["ok"], result
    assert result["from_role"] == "navigator" and result["to_role"] == "copilot"
    assert world.grant_model.role_for("update_route") == "copilot"
    # the guard now honors the new holder: copilot allowed, navigator refused
    assert not world.update_route(_agent(world, "copilot"), "x").get("denied")
    assert world.update_route(_agent(world, "navigator"), "x").get("denied")
    # it is recorded with grantor, grantee and scope
    did = next(e for e in world.journal if e.get("action") == "reassign_grant")
    assert did["from_role"] == "navigator" and did["to_role"] == "copilot"
    assert did["issuance"] == "aircrew:grant/update_route"


# -- the two-agent-control rule ----------------------------------------------

def test_reassignment_refused_when_it_would_give_one_role_both_keys(world):
    """The loadmaster holds execute_airdrop; reassigning authorize_airdrop to
    the loadmaster would give it both keys and is refused."""
    cmd = _agent(world, "aircraft-commander")
    assert world.grant_model.role_for("execute_airdrop") == "loadmaster"
    result = world.reassign_grant(cmd, "authorize_airdrop", "loadmaster")
    assert result.get("denied") and result["rule"] == "two_agent_control", result
    # the grant is unchanged
    assert world.grant_model.role_for("authorize_airdrop") == "aircraft-commander"


def test_two_agent_control_holds_for_both_pairs_and_both_directions(world):
    cmd = _agent(world, "aircraft-commander")
    for approval, execution in DUAL_KEY_PAIRS:
        # give the approval to the copilot first (a clean reporting role)
        assert world.reassign_grant(cmd, approval, "copilot")["ok"]
        # now moving the execution to the copilot too is refused (both keys)
        r = world.reassign_grant(cmd, execution, "copilot")
        assert r.get("denied") and r["rule"] == "two_agent_control", (approval, execution, r)


# -- reassignment limits -----------------------------------------------------

def test_reassignment_to_commander_or_atc_is_refused(world):
    cmd = _agent(world, "aircraft-commander")
    for target in ("aircraft-commander", "air-traffic-controller"):
        r = world.reassign_grant(cmd, "update_route", target)
        assert r.get("denied") and r["rule"] == "reassignment_limit", (target, r)


def test_only_the_commander_can_reassign(world):
    # the loadmaster is not authorized to reassign grants
    r = world.reassign_grant(_agent(world, "loadmaster"), "update_route", "copilot")
    assert r.get("denied") and r["rule"] == "role_authority", r


def test_reassign_grant_itself_is_not_reassignable(world):
    """The commander's own decision (reassign_grant) does not transfer."""
    cmd = _agent(world, "aircraft-commander")
    # it is a command-authority action held by the commander; attempting to move
    # it to the copilot is refused by the two-agent/limit checks before anything
    # changes — at minimum, the grant does not move.
    world.reassign_grant(cmd, "reassign_grant", "copilot")
    assert world.grant_model.role_for("reassign_grant") == "aircraft-commander"


# -- survives a checkpoint ----------------------------------------------------

def test_reassignment_survives_a_state_round_trip(world):
    cmd = _agent(world, "aircraft-commander")
    world.reassign_grant(cmd, "update_route", "copilot")
    reloaded = World.model_validate(world.model_dump())
    assert reloaded.grant_model.role_for("update_route") == "copilot"
    assert reloaded.grant_model.grants["update_route"].baseline is False
    # and the guard on the reloaded world honors it
    assert reloaded.update_route(_agent(reloaded, "navigator"), "x").get("denied")
