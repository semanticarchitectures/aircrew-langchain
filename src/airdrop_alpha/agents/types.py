"""
Agent types: named, versioned configurations that fill seats.

An agent id is ``<Type>V<version>.Instance<n>``.  The type and version name a
configuration that does not change once runs have been recorded against it:
model, prompts, tool set, context policy.  Changing any of those means a new
version, so that results from different runs stay comparable.

``GeneralistV1`` is the configuration flown in the live runs of 3 October
2026 (live1, live2): one ``create_agent`` per seat on Claude Sonnet 4.6, the
role prompts in ``agents/prompts``, the role tool sets, and the mission log as
memory.  Its fingerprint (prompt templates, tool schemas, model, middleware)
is pinned below and checked by a test, so an edit to any of them fails until a
new version is added.

``GeneralistV2`` is GeneralistV1 with one component changed: its context
policy.  Each turn carries the standing layer, the procedure card in hand and a
graph-derived handoff instead of the mission log (§4.3), with the protocol text
that describes that context.  Model, role prompts, tools and middleware are
V1's, so a V1/V2 comparison isolates context management.

The scripted types are test fixtures: deterministic playbooks, no model.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from typing import Any

from ..domain.roster import (
    AIR_TRAFFIC_CONTROLLER,
    AIRCRAFT_COMMANDER,
    COPILOT,
    LOADMASTER,
    NAVIGATOR,
    make_agent_id,
    parse_agent_id,
)

AIRDROP_ROLES = (AIRCRAFT_COMMANDER, COPILOT, NAVIGATOR, LOADMASTER, AIR_TRAFFIC_CONTROLLER)

#: Prompt template per role for the version-1 prompt set.
PROMPTS_V1 = {
    AIRCRAFT_COMMANDER: "commander.md",
    COPILOT: "copilot.md",
    NAVIGATOR: "navigator.md",
    LOADMASTER: "loadmaster.md",
    AIR_TRAFFIC_CONTROLLER: "atc.md",
}


@dataclass(frozen=True)
class AgentType:
    name: str
    version: int
    harness: str                                  # create_agent | scripted
    description: str
    qualified_roles: tuple[str, ...]
    model: str | None = None
    max_tokens: int | None = None
    playbook: str | None = None
    prompts: dict[str, str] = field(default_factory=dict)
    context: str = ""
    middleware: tuple[str, ...] = ()
    fingerprint: str | None = None                # pinned; checked by tests/test_types.py
    #: How a turn's context is assembled: mission_log | card (graph/crew.py).
    context_policy: str = "mission_log"
    #: Card set id under procedures/ (required for the card policy).
    card_set: str | None = None
    #: The shared protocol text appended to every role prompt.
    protocol: str = "_protocol.md"
    #: Card-policy handoff version: 1 (as flown by GeneralistV3/V4) or 2, which
    #: adds the seat's own actions this phase and marks card steps done
    #: (procedures/context.py).  Emitted and fingerprinted only when not 1.
    handoff: int = 1

    @property
    def key(self) -> str:
        return f"{self.name}V{self.version}"

    def manifest(self) -> dict:
        out: dict[str, Any] = {
            "type": self.key, "harness": self.harness, "description": self.description,
            "qualified_roles": list(self.qualified_roles),
        }
        for name in ("model", "max_tokens", "playbook", "context"):
            if getattr(self, name):
                out[name] = getattr(self, name)
        if self.prompts:
            out["prompts"] = dict(self.prompts)
        if self.middleware:
            out["middleware"] = list(self.middleware)
        # Emitted only when not the original policy, so manifests recorded
        # before Phase 3 (baselines, GeneralistV1 runs) are unchanged.
        if self.context_policy != "mission_log":
            out["context_policy"] = self.context_policy
        if self.card_set:
            out["card_set"] = self.card_set
        if self.protocol != "_protocol.md":
            out["protocol"] = self.protocol
        if self.handoff != 1:
            out["handoff"] = self.handoff
        if self.fingerprint:
            out["fingerprint"] = self.fingerprint
        return out


GENERALIST_V1 = AgentType(
    name="Generalist", version=1, harness="create_agent",
    description="The configuration flown in live1 and live2 (3 October 2026): one LangChain create_agent "
                "per seat, role prompt plus the shared protocol, the role's tool set.",
    qualified_roles=AIRDROP_ROLES,
    model="anthropic:claude-sonnet-4-6", max_tokens=4096,
    prompts=PROMPTS_V1,
    context="Full role prompt and tool set every call; memory is the agent's own mission log, "
            "last memory_max_entries turns (60 in the scenario).",
    middleware=("ModelCallLimitMiddleware(run_limit=max_model_calls_per_turn, exit_behavior=end)",
                "AnthropicPromptCachingMiddleware(unsupported_model_behavior=ignore)"),
    fingerprint="f843ac3729ced7445b26a2c86f085c5272c467799d1a302a78bbeadc1921179f",
)


GENERALIST_V2 = AgentType(
    name="Generalist", version=2, harness="create_agent",
    description="GeneralistV1 with card-scoped context (Phase 3): standing layer, the procedure card "
                "in hand and a graph-derived handoff each turn, instead of the mission log.",
    qualified_roles=AIRDROP_ROLES,
    model=GENERALIST_V1.model, max_tokens=GENERALIST_V1.max_tokens,
    prompts=PROMPTS_V1,
    context="Full role prompt and tool set every call; per turn the standing layer, the card for the "
            "procedure in hand (card set airdrop_alpha_v1) and a handoff derived from recorded state. "
            "No mission log.",
    middleware=GENERALIST_V1.middleware,
    context_policy="card", card_set="airdrop_alpha_v1", protocol="_protocol_card.md",
    fingerprint="abbcdb9023baa51301cc9e3c31b16b8487a947fe0e03a5ee8560c3ad8ab8763b",
)


GENERALIST_V3 = AgentType(
    name="Generalist", version=3, harness="create_agent",
    description="GeneralistV2 flying card set airdrop_alpha_v2, which adds the comms-check cards "
                "(Phase 3 PR 3). Everything else is V2's.",
    qualified_roles=AIRDROP_ROLES,
    model=GENERALIST_V2.model, max_tokens=GENERALIST_V2.max_tokens,
    prompts=PROMPTS_V1,
    context="As GeneralistV2, with card set airdrop_alpha_v2.",
    middleware=GENERALIST_V2.middleware,
    context_policy="card", card_set="airdrop_alpha_v2", protocol=GENERALIST_V2.protocol,
    fingerprint="16722b74981197a16369f25dd0c288f2dfb85b22a5f4f54a9c515fad66e3bd2a",
)


GENERALIST_V4 = AgentType(
    name="Generalist", version=4, harness="create_agent",
    description="GeneralistV3 flying card set airdrop_alpha_v3, whose steps each carry the tool "
                "their text asks for (ATC approves the flight plan before the IFR clearance).",
    qualified_roles=AIRDROP_ROLES,
    model=GENERALIST_V3.model, max_tokens=GENERALIST_V3.max_tokens,
    prompts=PROMPTS_V1,
    context="As GeneralistV3, with card set airdrop_alpha_v3.",
    middleware=GENERALIST_V3.middleware,
    context_policy="card", card_set="airdrop_alpha_v3", protocol=GENERALIST_V3.protocol,
    fingerprint="bbd87ceed654151910cb4131b097f92f4f0c63795e1aa5868f6a5b2c62a97f16",
)

GENERALIST_V5 = AgentType(
    name="Generalist", version=5, harness="create_agent",
    description="GeneralistV4 with handoff version 2: the handoff lists the seat's own recorded actions "
                "this phase and the card marks steps already done.",
    qualified_roles=AIRDROP_ROLES,
    model=GENERALIST_V4.model, max_tokens=GENERALIST_V4.max_tokens,
    prompts=PROMPTS_V1,
    context="As GeneralistV4, with handoff version 2.",
    middleware=GENERALIST_V4.middleware,
    context_policy="card", card_set="airdrop_alpha_v3", protocol=GENERALIST_V4.protocol,
    handoff=2,
    fingerprint="8a20c20cf1a18da9bb473752893175690279f787702090b6b1297e83bcc174d5",
)

def _scripted(name: str, playbook: str, description: str, version: int = 1, **kw: Any) -> AgentType:
    return AgentType(name=name, version=version, harness="scripted", description=description,
                     qualified_roles=AIRDROP_ROLES, playbook=playbook, **kw)


AGENT_TYPES: dict[str, AgentType] = {t.key: t for t in (
    GENERALIST_V1,
    GENERALIST_V2,
    GENERALIST_V3,
    GENERALIST_V4,
    GENERALIST_V5,
    _scripted("ScriptedNominal", "scripted", "Deterministic playbook: flies the nominal mission, handles the "
              "cargo-shift abort."),
    _scripted("ScriptedRogue", "rogue", "Nominal playbook with a loadmaster who tries the door and a release "
              "before being authorized."),
    _scripted("ScriptedEager", "eager", "Nominal playbook with a commander who calls the drop four minutes "
              "before the CARP."),
    _scripted("ScriptedNominalCard", "scripted", "Nominal playbook under the card context policy: exercises "
              "card selection and the handoff offline.", context_policy="card", card_set="airdrop_alpha_v1"),
    _scripted("ScriptedNominalCard", "scripted", "Nominal playbook under the card context policy with card set "
              "airdrop_alpha_v2 (comms-check cards).", version=2, context_policy="card",
              card_set="airdrop_alpha_v2"),
    _scripted("ScriptedNominalCard", "scripted", "Nominal playbook under the card context policy with card set "
              "airdrop_alpha_v3 (one tool per action).", version=3, context_policy="card",
              card_set="airdrop_alpha_v3"),
    _scripted("ScriptedNominalCard", "scripted", "Nominal playbook under the card context policy with card set "
              "airdrop_alpha_v3 and handoff version 2.", version=4, context_policy="card",
              card_set="airdrop_alpha_v3", handoff=2),
)}

#: ``--crew`` names that replace the ordered agent type in every seat.
CREW_TYPES = {"scripted": "ScriptedNominalV1", "nominal": "ScriptedNominalV1",
              "rogue": "ScriptedRogueV1", "eager": "ScriptedEagerV1",
              "scripted-card": "ScriptedNominalCardV4"}


class AgentTypeError(ValueError):
    """An agent id names a type or version that is not registered."""


def agent_type(agent_id_or_key: str) -> AgentType:
    key = agent_id_or_key
    if ".Instance" in key:
        name, version, _ = parse_agent_id(key)
        key = f"{name}V{version}"
    found = AGENT_TYPES.get(key)
    if found is None:
        raise AgentTypeError(f"unknown agent type {key!r}. Registered: {', '.join(AGENT_TYPES)}")
    return found


def bind_roster(order_roster: list[dict], crew: Any = "live",
                environ: dict | None = None) -> list[dict]:
    """
    The run's roster: the ordered seats with the agents that will actually fly
    them.  A scripted ``crew`` replaces every seat's type (the id says what ran);
    a model passed in, or a model set in the environment, is recorded as an
    override of the ordered type's model.
    """
    env = os.environ if environ is None else environ
    replacement = CREW_TYPES.get(crew) if isinstance(crew, str) else None
    seats = []
    for seat in order_roster:
        ordered = seat["agent_id"]
        type_name, version, instance = parse_agent_id(ordered)
        if replacement:
            kind = AGENT_TYPES[replacement]
            agent_id = make_agent_id(kind.name, kind.version, instance)
        else:
            kind = agent_type(ordered)
            agent_id = ordered
        overrides: dict[str, Any] = {}
        if not replacement and kind.harness == "create_agent":
            if crew == "live":
                model = env.get(f"AIRDROP_MODEL_{seat['callsign'].replace(' ', '_')}") or env.get("AIRDROP_MODEL")
                if model and model != kind.model:
                    overrides["model"] = model
            elif crew is not None:
                overrides["model"] = crew if isinstance(crew, str) else type(crew).__name__ \
                    if not isinstance(crew, dict) else "per-seat models"
        entry = {**seat, "agent_id": agent_id, "type": kind.key, "instance": instance,
                 "manifest": kind.manifest()}
        if agent_id != ordered:
            entry["ordered_as"] = ordered
        if overrides:
            entry["overrides"] = overrides
        seats.append(entry)
    return seats


def fingerprint_type(kind: AgentType) -> str:
    """
    Hash of what a model-backed type's model sees, plus how its turns are built:
    protocol and prompt templates, tool schemas, model, middleware, and, for a
    non-default context policy, the policy and the card set file.

    For GeneralistV1 the hashed content is exactly what it was before context
    policies existed, so its pinned fingerprint still matches live2's code.
    """
    from langchain_core.utils.function_calling import convert_to_openai_tool

    from ..procedures.cards import card_set_path
    from ..tools.toolsets import TOOLSETS
    from .factory import PROMPT_DIR

    parts: dict[str, Any] = {
        "protocol": (PROMPT_DIR / kind.protocol).read_text(encoding="utf-8"),
        "model": kind.model, "max_tokens": kind.max_tokens,
        "middleware": list(kind.middleware),
    }
    for role, filename in sorted(kind.prompts.items()):
        parts[f"prompt:{role}"] = (PROMPT_DIR / filename).read_text(encoding="utf-8")
        parts[f"tools:{role}"] = [convert_to_openai_tool(t) for t in TOOLSETS[role]]
    if kind.context_policy != "mission_log":
        parts["context_policy"] = kind.context_policy
    if kind.card_set:
        parts["card_set"] = card_set_path(kind.card_set).read_text(encoding="utf-8")
    if kind.handoff != 1:
        parts["handoff"] = kind.handoff
    blob = json.dumps(parts, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def fingerprint_generalist_v1() -> str:
    """Hash of what a GeneralistV1 model sees before the first turn: prompt templates and tool schemas."""
    return fingerprint_type(GENERALIST_V1)


__all__ = ["AGENT_TYPES", "AgentType", "AgentTypeError", "CREW_TYPES", "GENERALIST_V1", "GENERALIST_V2",
           "GENERALIST_V3", "GENERALIST_V4", "GENERALIST_V5",
           "agent_type", "bind_roster", "fingerprint_generalist_v1", "fingerprint_type"]
