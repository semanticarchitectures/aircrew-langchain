"""
Wake rules (Phase 3 PR 3; target design §2 item 6, §4.3).

An agent sleeps until traffic reaches it.  A wake rule gives a sleeping agent a
turn when nothing has been sent to it but the plan or the world says it should
act:

- **its card step comes due**: the procedure now in hand for its role, with no
  traffic, is one it runs (``run_by``), is not recurring and is not complete,
  and it is not the procedure the agent last had in hand.  This is the case at
  a phase start, and when the procedure before it completes;
- **a watched condition is lost**: a completion condition of a procedure it
  runs, in the current phase, was met at its last turn and is no longer met
  (a clearance cancelled, the door reopened), so the procedure has to be done
  again.

A condition becoming *met* does not wake anyone.  It means a procedure is done
or progressing, and what comes next is the card-due rule's business.  Measured
on the scripted card crew, waking on every change of a condition a seat takes
part in gave six wakes in a nominal run and every one was an idle turn
(NAVIGATOR woken because the interphone check it had already answered was
complete; ATC because the copilot's Before Takeoff checklist was).

Wake rules apply only to seats flown under the ``card`` context policy, which
are the configurations they belong to; a mission-log seat (GeneralistV1, the
scripted crew) is never woken, so its runs are unchanged.

Each seat's *watch* is the state it last acted on: the procedure in hand and
the values of its watched conditions.  The crew node refreshes it at the end
of every turn the seat takes, so a change the seat made, or was told about in
traffic, never wakes it again.  The scheduler checks for wakes only when the
crew is quiet and the clock is about to move, and never wakes a seat the next
timeline item addresses anyway, because a wake that duplicates traffic about
to arrive is an idle turn, which is what the Phase 3 gate counts.
"""
from __future__ import annotations

from typing import Any

from ..domain.roster import NAVIGATOR
from ..domain.world import World, condition_description
from ..procedures.cards import CardSet, card_set_by_id
from ..procedures.context import is_complete, select_card

CARD_POLICY = "card"


def card_seats(state: dict, world: World) -> list[tuple[str, str, CardSet]]:
    """(callsign, role, card set) of each seat flown under the card policy, in
    roster order, leaving out incapacitated seats."""
    seats = []
    for entry in state.get("roster") or []:
        manifest = entry.get("manifest") or {}
        if manifest.get("context_policy") != CARD_POLICY or not manifest.get("card_set"):
            continue
        seat = world.roster.seat(entry["callsign"])
        if seat is None or seat.callsign in world.incapacitated:
            continue
        seats.append((seat.callsign, seat.role, card_set_by_id(manifest["card_set"])))
    return seats


def watched_conditions(card_set: CardSet, role: str, phase_id: str | None, world: World) -> list[str]:
    """Completion conditions of the procedures ``role`` runs, in this phase."""
    conditions: list[str] = []
    for card in card_set.cards:
        if card.in_phase(phase_id) and card.run_by == role:
            conditions.extend(c for c in card.completion if c not in conditions)
    return conditions


def due_card(card_set: CardSet, role: str, phase_id: str | None, world: World):
    """The procedure this role runs that is in hand with no traffic, or None."""
    card = select_card(card_set, role=role, phase_id=phase_id, incoming=[], world=world).card
    if card is None or card.run_by != role or card.recurring or is_complete(card, world):
        return None
    return card


def snapshot(card_set: CardSet, role: str, phase_id: str | None, world: World) -> dict:
    """The watch for a seat: the procedure in hand and its watched conditions' values."""
    card = select_card(card_set, role=role, phase_id=phase_id, incoming=[], world=world).card
    return {"card": card.id if card else None,
            "conditions": {c: world.check(c) for c in watched_conditions(card_set, role, phase_id, world)}}


def wake_reasons(watch: dict, card_set: CardSet, role: str, phase_id: str | None, world: World) -> list[str]:
    """Why a seat with this watch should wake now; empty if it should sleep on."""
    reasons: list[str] = []
    card = due_card(card_set, role, phase_id, world)
    if card is not None and card.id != watch.get("card"):
        reasons.append(f"your procedure is due: {card.name}")
    before = watch.get("conditions") or {}
    for condition in watched_conditions(card_set, role, phase_id, world):
        if before.get(condition) and not world.check(condition):
            reasons.append(f"no longer met: {condition_description(condition)}")
    return reasons


def addressed_by(item: dict | None, world: World) -> set[str]:
    """Callsigns the timeline item will send traffic to when it fires."""
    if item is None:
        return set()
    kind = item.get("kind")
    if kind == "event":
        target = item.get("inject_to") or []
        return {target} if isinstance(target, str) else set(target)
    if kind == "flight":
        return set(item.get("notify") or [])
    if kind == "waypoint" and not item.get("silent"):
        return set(world.roster.callsigns_for((NAVIGATOR,))[:1])
    return set()


def find_wake(state: dict, world: World, next_item: dict | None) -> tuple[dict, dict | None]:
    """
    The scheduler's wake check.  Returns ``(watch_update, wake)``:

    - ``watch_update`` holds a first watch for any card seat that has none yet
      (a seat is not woken for the state it starts in);
    - ``wake`` is ``{callsign, reasons, watch}`` for the first seat, in roster
      order, that a wake rule fires for, or None.
    """
    watches: dict[str, Any] = state.get("wake_watch") or {}
    phase_id = state["timeline"].get("mission_phase")
    skip = addressed_by(next_item, world)
    update: dict[str, Any] = {}
    for callsign, role, card_set in card_seats(state, world):
        if callsign not in watches:
            update[callsign] = snapshot(card_set, role, phase_id, world)
            continue
        if callsign in skip:
            continue
        reasons = wake_reasons(watches[callsign], card_set, role, phase_id, world)
        if reasons:
            return update, {"callsign": callsign, "reasons": reasons,
                            "watch": snapshot(card_set, role, phase_id, world)}
    return update, None


__all__ = ["addressed_by", "card_seats", "due_card", "find_wake", "snapshot", "wake_reasons",
           "watched_conditions"]
