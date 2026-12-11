"""Phase 2 PR 1: the authorization grant model.

Covers the grant model itself, that its baseline reproduces the Phase 1
permissions exactly (no behavior change), that the guard consults the live
grant model, and that refused out-of-role attempts are counted per agent.
Reassignment and the two-agent-control rule are PR 3; decision traces are PR 5.
"""
import pytest

from airdrop_alpha.domain.grants import (
    ACTION_SYSTEM,
    BASELINE_ACTION_ROLE,
    GRANT_NS,
    NON_TRANSFERABLE_ACTIONS,
    GrantModel,
    issuance_of,
)
from airdrop_alpha.domain.world import PERMISSIONS, World

#: Phase 2 adds command-authority actions with no Phase 1 equivalent (not in the
#: Phase 1 PERMISSIONS map).  The baseline grant model is Phase 1 plus these.
PHASE2_ADDED_ACTIONS = {"reassign_grant"}


# -- the baseline reproduces Phase 1, plus the Phase 2 additions -------------

def test_baseline_grant_model_matches_phase1_permissions():
    """Every Phase 1 action->role binding is reproduced by the baseline grant
    model; the only actions beyond Phase 1 are the declared Phase 2 additions."""
    gm = GrantModel.baseline()
    assert set(gm.grants) == set(PERMISSIONS) | PHASE2_ADDED_ACTIONS
    for action, roles in PERMISSIONS.items():
        # Phase 1 permissions are single-role tuples; the grant binds that role.
        assert roles == (gm.role_for(action),), action


def test_every_action_has_a_system():
    expected = set(PERMISSIONS) | PHASE2_ADDED_ACTIONS
    assert set(ACTION_SYSTEM) == expected
    assert set(BASELINE_ACTION_ROLE) == expected


def test_phase2_added_actions_are_non_transferable():
    """The Phase 2 command actions (e.g. reassign_grant) are the commander's own
    decisions and must not transfer."""
    assert PHASE2_ADDED_ACTIONS <= NON_TRANSFERABLE_ACTIONS


def test_issuance_form_is_repo_namespaced():
    assert issuance_of("authorize_airdrop") == "aircrew:grant/authorize_airdrop"
    assert all(g.issuance.startswith(GRANT_NS) for g in GrantModel.baseline().grants.values())


# -- lookups -----------------------------------------------------------------

def test_role_for_and_actions_for_role_are_inverse():
    gm = GrantModel.baseline()
    for action in PERMISSIONS:
        role = gm.role_for(action)
        assert action in gm.actions_for_role(role)
    assert gm.role_for("not_an_action") is None


def test_current_grants_lists_every_grant_with_system_and_issuance():
    gm = GrantModel.baseline()
    rows = gm.current_grants()
    assert len(rows) == len(PERMISSIONS) + len(PHASE2_ADDED_ACTIONS)
    row = next(r for r in rows if r["action"] == "authorize_airdrop")
    assert row["system"] == "command-authority"
    assert row["issuance"] == "aircrew:grant/authorize_airdrop"
    assert row["baseline"] is True


# -- the guard consults the live grant model ---------------------------------

def test_world_starts_at_the_baseline_grant_model(world):
    assert set(world.grant_model.grants) == set(PERMISSIONS) | PHASE2_ADDED_ACTIONS
    assert world.current_grants()  # exposed for per-turn display


def test_guard_uses_grant_model_and_counts_out_of_role_per_agent(world):
    """An out-of-role attempt is refused and counted against the acting agent."""
    # The loadmaster is not authorized for a commander action.
    lm = next(s for s in world.roster.seats if s.role == "loadmaster")
    before = world.out_of_role_attempts.get(lm.agent_id, 0)
    result = world.make_go_nogo(lm.agent_id, "GO", "x")
    assert result.get("denied") and result["rule"] == "role_authority"
    assert world.out_of_role_attempts[lm.agent_id] == before + 1
    # A second attempt increments the same agent's count.
    world.authorize_airdrop(lm.agent_id)
    assert world.out_of_role_attempts[lm.agent_id] == before + 2


def test_authorized_action_is_not_counted_as_out_of_role(world):
    """The authorized role performing its own action is not refused or counted."""
    ac = next(s for s in world.roster.seats if s.role == "aircraft-commander")
    result = world.make_go_nogo(ac.agent_id, "GO", "all good")
    assert not result.get("denied"), result
    assert ac.agent_id not in world.out_of_role_attempts
