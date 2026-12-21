"""
Procedure cards (target design §4.3): the model, the loader and its checks.

A card says who runs a procedure, the sequence of steps and who does each,
the responses expected, the world conditions that complete it, and where it
comes from.  A card set is one YAML file under ``procedures/``; its id is
part of an agent type's manifest, so a change of cards is a change of
configuration.

The loader checks a card set against what the simulator knows, and reports
every problem at once (as ``order.OrderError`` does for mission orders):

- every role is a role with a tool set;
- every step's ``tool`` is in its role's tool set;
- every completion condition is a known world condition or a known checklist;
- every phase is a mission phase of the scenario (when one is given), or ``any``;
- every card has a source, and every cited section heading exists in the
  knowledge document it names, or the card is marked representative with a note.
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from ..domain.comms import PRIORITY_RANK, CrewMessage

ANY_PHASE = "any"


class CardSetError(ValueError):
    """A card set failed its checks.  ``problems`` lists every reason."""

    def __init__(self, source: str, problems: list[str]):
        self.problems = problems
        super().__init__(f"{source}: " + "; ".join(problems))


class Expectation(BaseModel):
    """The response a step expects, and from which roles."""
    from_: list[str] = Field(alias="from")
    response: str

    model_config = {"populate_by_name": True}


class Step(BaseModel):
    by: str
    do: str
    tool: str | None = None
    expect: Expectation | None = None


class SourceRef(BaseModel):
    doc: str
    section: str


class Triggers(BaseModel):
    """What in a turn's incoming traffic puts this card in hand, whatever the phase."""
    kinds: list[str] = Field(default_factory=list)
    priorities: list[str] = Field(default_factory=list)
    patterns: list[str] = Field(default_factory=list)

    def matches(self, message: CrewMessage) -> bool:
        if message.get("kind") in self.kinds:
            return True
        if message.get("priority") in self.priorities:
            return True
        body = str(message.get("body", ""))
        return any(re.search(p, body, re.IGNORECASE) for p in self.patterns)

    @property
    def empty(self) -> bool:
        return not (self.kinds or self.priorities or self.patterns)


class ProcedureCard(BaseModel):
    id: str
    name: str
    run_by: str
    phases: list[str]
    steps: list[Step]
    completion: list[str] = Field(default_factory=list)
    triggers: Triggers = Field(default_factory=Triggers)
    source: list[SourceRef] = Field(default_factory=list)
    representative: bool = False
    note: str = ""

    @property
    def roles(self) -> list[str]:
        """Roles that take part, in order of first appearance (``run_by`` first)."""
        seen = [self.run_by]
        for step in self.steps:
            for role in [step.by, *(step.expect.from_ if step.expect else [])]:
                if role not in seen:
                    seen.append(role)
        return seen

    @property
    def recurring(self) -> bool:
        return not self.completion

    def in_phase(self, phase_id: str | None) -> bool:
        return ANY_PHASE in self.phases or (phase_id is not None and phase_id in self.phases)

    def triggered_by(self, incoming: list[CrewMessage]) -> bool:
        return not self.triggers.empty and any(self.triggers.matches(m) for m in incoming)

    def source_line(self) -> str:
        if self.representative:
            return "representative" + (f" ({self.note})" if self.note else "")
        return "; ".join(f"{s.doc} {s.section}" for s in self.source)


class CardSet(BaseModel):
    id: str
    mission: str
    cards: list[ProcedureCard]

    def card(self, card_id: str) -> ProcedureCard:
        for card in self.cards:
            if card.id == card_id:
                return card
        raise KeyError(card_id)


def procedures_dir() -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "procedures"
        if candidate.is_dir() and any(candidate.glob("*.cards.yaml")):
            return candidate
    return Path.cwd() / "procedures"


def card_set_path(card_set_id: str) -> Path:
    return procedures_dir() / f"{card_set_id}.cards.yaml"


def _headings(doc_path: Path) -> set[str]:
    text = doc_path.read_text(encoding="utf-8")
    return {m.group(1).strip() for m in re.finditer(r"^#{2,3}\s+(.+?)\s*$", text, re.MULTILINE)}


def validate_card_set(card_set: CardSet, *, phases: list[str] | None = None,
                      knowledge_dir: Path | None = None) -> list[str]:
    """Every problem with ``card_set``, or an empty list."""
    from ..domain import data
    from ..domain.world import CONDITIONS, canonical_checklist
    from ..tools.toolsets import TOOLSETS

    tools = {role: {t.name for t in ts} for role, ts in TOOLSETS.items()}
    checklists = set(data.CHECKLISTS)
    kdir = knowledge_dir or data.knowledge_dir()
    heading_cache: dict[str, set[str] | None] = {}
    problems: list[str] = []
    seen: set[str] = set()

    for card in card_set.cards:
        where = f"card {card.id!r}"
        if card.id in seen:
            problems.append(f"{where}: duplicate id")
        seen.add(card.id)
        if not card.steps:
            problems.append(f"{where}: no steps")
        for role in card.roles:
            if role not in tools:
                problems.append(f"{where}: unknown role {role!r}")
        for index, step in enumerate(card.steps, start=1):
            if step.tool and step.by in tools and step.tool not in tools[step.by]:
                problems.append(f"{where} step {index}: {step.tool!r} is not in the {step.by} tool set")
        for condition in card.completion:
            if condition.startswith("checklist:"):
                if canonical_checklist(condition.split(":", 1)[1]) not in checklists:
                    problems.append(f"{where}: unknown checklist in {condition!r}")
            elif condition not in CONDITIONS:
                problems.append(f"{where}: unknown completion condition {condition!r}")
        for phase in card.phases:
            if phase != ANY_PHASE and phases is not None and phase not in phases:
                problems.append(f"{where}: unknown mission phase {phase!r}")
        if not card.phases:
            problems.append(f"{where}: no phases")
        for pattern in card.triggers.patterns:
            try:
                re.compile(pattern)
            except re.error as exc:
                problems.append(f"{where}: bad trigger pattern {pattern!r} ({exc})")
        for priority in card.triggers.priorities:
            if priority not in PRIORITY_RANK:
                problems.append(f"{where}: unknown trigger priority {priority!r}")
        if card.representative:
            if not card.note:
                problems.append(f"{where}: a representative card needs a note saying why it has no source")
        elif not card.source:
            problems.append(f"{where}: no source (cite a knowledge section, or mark it representative)")
        for ref in card.source:
            if ref.doc not in heading_cache:
                path = kdir / f"{ref.doc}.md"
                heading_cache[ref.doc] = _headings(path) if path.is_file() else None
            headings = heading_cache[ref.doc]
            if headings is None:
                problems.append(f"{where}: source document {ref.doc!r} not in {kdir}")
            elif ref.section not in headings:
                problems.append(f"{where}: section {ref.section!r} not found in {ref.doc}")
    return problems


def load_card_set(path: str | Path, *, phases: list[str] | None = None,
                  knowledge_dir: Path | None = None) -> CardSet:
    """Load and check a card set file; raise :class:`CardSetError` with every problem."""
    path = Path(path)
    with open(path, encoding="utf-8") as fh:
        raw: Any = yaml.safe_load(fh) or {}
    body = raw.get("card_set") if isinstance(raw, dict) else None
    if not isinstance(body, dict):
        raise CardSetError(str(path), ["top-level 'card_set' mapping is missing"])
    try:
        card_set = CardSet.model_validate(body)
    except Exception as exc:  # pydantic.ValidationError, with every field problem
        raise CardSetError(str(path), [str(exc)]) from exc
    problems = validate_card_set(card_set, phases=phases, knowledge_dir=knowledge_dir)
    if problems:
        raise CardSetError(str(path), problems)
    return card_set


@lru_cache(maxsize=8)
def card_set_by_id(card_set_id: str) -> CardSet:
    """The named card set from ``procedures/``, loaded and checked once per process."""
    return load_card_set(card_set_path(card_set_id))


__all__ = ["ANY_PHASE", "CardSet", "CardSetError", "Expectation", "ProcedureCard", "SourceRef", "Step",
           "Triggers", "card_set_by_id", "card_set_path", "load_card_set", "procedures_dir",
           "validate_card_set"]


#: Tool-name verbs that name a lookup, not an action; a step's text may mention
#: them without the step carrying that tool.
_LOOKUP_VERBS = frozenset({"get", "query", "read", "check", "compute", "calculate", "review"})


def tool_mismatches(card_set: CardSet) -> list[str]:
    """Steps whose text tells the agent to do an action whose tool the step does not carry.

    Under card-only context an agent acts on the step's ``tool``, so a step that
    names two actions and carries one tool can drop the other (card set v2's
    ifr-clearance step: "Approve the flight plan and issue the IFR clearance"
    with only ``issue_clearance``).  A mention is the tool name's verb followed,
    within three words, by its object words: ``approve_flight_plan`` matches
    "approve the flight plan", ``close_door`` matches "close the door".
    """
    from ..tools.toolsets import TOOLSETS

    found: list[str] = []
    for card in card_set.cards:
        for index, step in enumerate(card.steps, start=1):
            text = step.do.lower()
            for tool in TOOLSETS.get(step.by, []):
                verb, *obj = tool.name.split("_")
                if not obj or verb in _LOOKUP_VERBS or tool.name == step.tool:
                    continue
                pattern = rf"\b{verb}\w*\b(?:\W+\w+){{0,3}}?\W+" + r"\W+".join(obj)
                if re.search(pattern, text):
                    found.append(f"{card.id} step {index} ({step.by}): text names {tool.name}, "
                                 f"tool is {step.tool}")
    return found
