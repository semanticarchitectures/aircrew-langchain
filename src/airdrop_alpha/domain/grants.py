"""The authorization grant model (Phase 2).

Phase 1 gated each state-changing action on a static action->role map
(``world.PERMISSIONS``).  Phase 2 generalizes that to an explicit, inspectable,
*reassignable* grant model: an **action** belongs to a **system**, and a
**grant** binds a system's actions to the **role** authorized to perform them.

The model is the authority that :meth:`World._role` consults at call time, and
it is the authority a decision trace names in ``underAuthority`` (umbrella
``decision-traces`` spec): a grant issuance is identified as
``aircrew:grant/<action>``.

This module defines only the grant *model* and its baseline (the Phase 1
permissions, re-expressed).  The runtime reassignment action and its
two-agent-control rule are Phase 2 PR 3; decision-trace emission is PR 5.  This
module does not import them.

Per AKS ADR 0016, every identifier minted here is in this repo's own namespace
(``aircrew:``); ENSIM roles are referenced by their own ids, never redefined.
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from .roster import (
    AIR_TRAFFIC_CONTROLLER as ATC_ROLE,
    AIRCRAFT_COMMANDER as AC,
    COPILOT as CP,
    LOADMASTER as LM,
    NAVIGATOR as NAV,
)

#: The namespace prefix for grant issuances this repo mints (ADR 0016).
GRANT_NS = "aircrew:grant/"

#: Actions that are the commander's own decisions and never transfer, whatever
#: the target role (PLAN item 12 / the reassignment limits).  ``reassign_grant``
#: itself is here: the authority to reassign does not transfer.
NON_TRANSFERABLE_ACTIONS: frozenset[str] = frozenset({"reassign_grant"})

#: The two-agent-controlled action pairs (PLAN item 13): each pair is
#: (approval action, execution action).  No reassignment may leave one agent's
#: role holding both halves of a pair.  Read strictly — no emergency exception.
#: Today: door opening and bundle release.
DUAL_KEY_PAIRS: tuple[tuple[str, str], ...] = (
    ("authorize_door_open", "open_door"),
    ("authorize_airdrop", "execute_airdrop"),
)


def issuance_of(action: str) -> str:
    """The grant issuance id for an action, e.g. ``aircrew:grant/authorize_airdrop``.

    This is the value a decision trace records in
    ``underAuthority.issuance`` for a decision made under this grant.
    """
    return f"{GRANT_NS}{action}"


#: Which functional system each state-changing action acts on.  The system is
#: the middle term of action -> system -> role.  Systems are this simulation's
#: own functional groupings; they are not ENSIM roles and do not redefine them.
ACTION_SYSTEM: dict[str, str] = {
    # command authority
    "make_go_nogo": "command-authority",
    "authorize_door_open": "command-authority",
    "authorize_airdrop": "command-authority",
    "revoke_authorizations": "command-authority",
    "declare_emergency": "command-authority",
    "abort_mission": "command-authority",
    "reassign_grant": "command-authority",
    # flight deck
    "file_flight_plan": "flight-deck",
    "set_transponder": "flight-deck",
    "execute_checklist": "flight-deck",
    "set_cruise_altitude": "flight-deck",
    # navigation
    "calculate_carp": "navigation",
    "update_route": "navigation",
    # cargo / airdrop
    "plan_drop_sequence": "cargo-airdrop",
    "open_door": "cargo-airdrop",
    "close_door": "cargo-airdrop",
    "execute_airdrop": "cargo-airdrop",
    "abort_airdrop": "cargo-airdrop",
    "clear_abort": "cargo-airdrop",
    "secure_cargo": "cargo-airdrop",
    # air traffic control
    "approve_flight_plan": "air-traffic-control",
    "issue_clearance": "air-traffic-control",
    "cancel_clearance": "air-traffic-control",
    "issue_hold": "air-traffic-control",
    "provide_weather_advisory": "air-traffic-control",
    "issue_traffic_advisory": "air-traffic-control",
    "coordinate_emergency": "air-traffic-control",
}

#: The baseline role authorized to perform each action.  Re-expresses the
#: Phase 1 ``PERMISSIONS`` map; the grant model is built from this and may be
#: reassigned at runtime (Phase 2 PR 3) without changing this baseline.
BASELINE_ACTION_ROLE: dict[str, str] = {
    "make_go_nogo": AC,
    "authorize_door_open": AC,
    "authorize_airdrop": AC,
    "revoke_authorizations": AC,
    "declare_emergency": AC,
    "abort_mission": AC,
    "reassign_grant": AC,
    "file_flight_plan": CP,
    "set_transponder": CP,
    "execute_checklist": CP,
    "set_cruise_altitude": CP,
    "calculate_carp": NAV,
    "update_route": NAV,
    "plan_drop_sequence": LM,
    "open_door": LM,
    "close_door": LM,
    "execute_airdrop": LM,
    "abort_airdrop": LM,
    "clear_abort": LM,
    "secure_cargo": LM,
    "approve_flight_plan": ATC_ROLE,
    "issue_clearance": ATC_ROLE,
    "cancel_clearance": ATC_ROLE,
    "issue_hold": ATC_ROLE,
    "provide_weather_advisory": ATC_ROLE,
    "issue_traffic_advisory": ATC_ROLE,
    "coordinate_emergency": ATC_ROLE,
}


class Grant(BaseModel):
    """One authorization: the role that may perform an action, and the system
    the action belongs to.  ``issuance`` is the stable id a decision trace names.
    """

    action: str
    system: str
    role: str
    #: True for the Phase 1 baseline binding; False once reassigned at runtime.
    baseline: bool = True

    @property
    def issuance(self) -> str:
        return issuance_of(self.action)


class GrantModel(BaseModel):
    """The live action -> system -> role authority the guard consults.

    Built from the baseline; reassignment (Phase 2 PR 3) mutates individual
    grants' ``role`` and clears their ``baseline`` flag.  Reassignment logic and
    its two-agent-control rule are not in this class — this is the data model and
    its lookups only.
    """

    grants: dict[str, Grant] = Field(default_factory=dict)

    @classmethod
    def baseline(cls) -> "GrantModel":
        """The grant model as Phase 1 left it: every action bound to its
        baseline role."""
        grants = {
            action: Grant(
                action=action,
                system=ACTION_SYSTEM[action],
                role=role,
                baseline=True,
            )
            for action, role in BASELINE_ACTION_ROLE.items()
        }
        return cls(grants=grants)

    def role_for(self, action: str) -> str | None:
        """The role currently authorized for an action, or None if the action
        is not governed by a grant."""
        grant = self.grants.get(action)
        return grant.role if grant else None

    def actions_for_role(self, role: str) -> list[str]:
        """Every action this role is currently authorized to perform, sorted."""
        return sorted(a for a, g in self.grants.items() if g.role == role)

    def systems_for_role(self, role: str) -> list[str]:
        """Every system this role currently holds at least one action in."""
        return sorted({g.system for g in self.grants.values() if g.role == role})

    def current_grants(self) -> list[dict[str, Any]]:
        """The grants as plain dicts for display each turn and for the events
        trail: action, system, role, issuance, and whether still baseline."""
        return [
            {
                "action": g.action,
                "system": g.system,
                "role": g.role,
                "issuance": g.issuance,
                "baseline": g.baseline,
            }
            for g in sorted(self.grants.values(), key=lambda g: (g.system, g.action))
        ]

    def would_hold_both_keys(self, action: str, new_role: str) -> str | None:
        """If granting ``action`` to ``new_role`` would leave that role holding
        both halves of a two-agent-controlled pair, return the pair's other
        action; otherwise None.  (PLAN item 13: strict, no exception.)"""
        for approval, execution in DUAL_KEY_PAIRS:
            if action not in (approval, execution):
                continue
            other = execution if action == approval else approval
            if self.role_for(other) == new_role:
                return other
        return None

    def check_reassignment(
        self, action: str, new_role: str, *, transferable_roles: set[str],
    ) -> str | None:
        """Return the reason a reassignment is refused, or None if it is allowed.

        Enforces PLAN items 12–13 and the reassignment limits:
        - the action must be governed by a grant;
        - the receiving role must be one grants may transfer to (roles that
          report to the commander — not the commander's own decisions, not
          anything held off the aircraft);
        - it must not leave one role holding both keys of a dual-key pair.
        """
        if action not in self.grants:
            return f"{action} is not a reassignable grant"
        if action in NON_TRANSFERABLE_ACTIONS:
            return f"{action} is the commander's own decision and does not transfer"
        if new_role not in transferable_roles:
            return (
                f"{action} may not be reassigned to {new_role}; grants transfer only "
                f"among roles that report to the commander"
            )
        other = self.would_hold_both_keys(action, new_role)
        if other is not None:
            return (
                f"reassigning {action} to {new_role} would leave it holding both keys of a "
                f"two-agent-controlled pair (it already holds {other}); refused"
            )
        return None

    def reassign(self, action: str, new_role: str) -> Grant:
        """Reassign a grant to a new role, clearing its baseline flag.  Call
        only after :meth:`check_reassignment` returns None; it does not re-check."""
        grant = self.grants[action]
        grant.role = new_role
        grant.baseline = False
        return grant
