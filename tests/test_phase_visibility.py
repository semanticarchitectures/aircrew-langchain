"""The crew can see the planned flight profile (descent-gap fix, gate-v5-2).

The aircraft follows a scripted profile and no tool commands a descent, so the
instruments say when the next phase change is planned.
"""
from airdrop_alpha.domain.world import World


def _world(offset=0.0, clock=0.0, phase="cruise"):
    w = World.new(phase_schedule=[[0, "ground"], [21, "cruise"], [54, "descent"], [60, "dz_approach"]])
    w.aircraft.flight_phase = phase
    w.clock_min = clock
    w.nav.timeline_offset_min = offset
    return w


def test_next_phase_change_names_the_descent_and_when():
    w = _world(clock=51.0)
    assert w.next_phase_change() == {"phase": "descent", "planned_at_min": 54.0, "in_min": 3.0}


def test_aircraft_state_carries_it_and_says_nothing_commands_it():
    state = _world(clock=51.0).aircraft_state()
    assert state["next_phase_change"]["phase"] == "descent"
    assert "no control commands a descent" in state["profile_note"]


def test_holds_slip_the_planned_time():
    assert _world(offset=4.0, clock=51.0).next_phase_change()["planned_at_min"] == 58.0


def test_after_the_last_change_there_is_nothing_to_report():
    w = _world(clock=61.0, phase="dz_approach")
    assert w.next_phase_change() is None
    assert "next_phase_change" not in w.aircraft_state()


def test_a_world_without_a_schedule_reports_nothing():
    assert World.new().next_phase_change() is None


def _commander(world):
    return next(seat.agent_id for seat in world.roster.seats if seat.role == "aircraft-commander")


def test_authorizing_the_drop_early_shows_where_the_aircraft_is(world):
    world.nav.drop_window = [64.0, 65.0]
    world.clock_min = 60.0
    result = world.authorize_airdrop(_commander(world))
    assert result["ok"] and result["drop_authorized"]          # information, not a denial
    assert result["release_timing"]["minutes_to_carp"] == 4.0
    assert not result["release_timing"]["in_release_window"]
    assert "will not land on DZ-ALPHA" in result["warning"]


def test_authorizing_inside_the_window_carries_no_warning(world):
    world.nav.drop_window = [64.0, 65.0]
    world.clock_min = 64.0
    result = world.authorize_airdrop(_commander(world))
    assert result["release_timing"]["in_release_window"]
    assert "warning" not in result
