"""Phase 2 PR 5: decision-trace recording (umbrella decision-traces tasks 1-5).

Covers the vendored schema and its pin (task 1), the file backend and ID form
(task 2), record-then-commit at the authorization decision nodes with
underAuthority/inRole as pending local identifiers (task 3), runRef population
(task 4), and that a failed record commits nothing (task 5 / R3.3).
"""
import json

import pytest

from airdrop_alpha.domain.world import World
from airdrop_alpha.traces import (
    PRODUCER,
    SCHEMA_UMBRELLA_COMMIT,
    FileTraceRecorder,
    build_trace,
    trace_schema,
    validate_trace,
)
from tests.conftest import ready_for_drop


def _agent(world: World, role: str) -> str:
    return next(s.agent_id for s in world.roster.seats if s.role == role)


# -- task 1: the schema is vendored and pinned -------------------------------

def test_schema_is_vendored_and_pinned():
    schema = trace_schema()
    assert schema["$id"].endswith("trace.schema.json")
    assert len(SCHEMA_UMBRELLA_COMMIT) == 40  # a full umbrella commit SHA
    # the required fields match the spec's contract
    assert set(schema["required"]) >= {
        "id", "decisionPoint", "decidedBy", "inRole", "underAuthority", "used",
        "outcome", "atTime", "runRef", "unknown_fields", "pending",
    }


def test_build_trace_is_schema_valid_after_an_id_is_assigned(tmp_path):
    trace = build_trace(
        decision_point="aircrew:decision/authorize_airdrop",
        decided_by="agent:GeneralistV1.Instance1",
        in_role="role/aircraft-commander",
        issuance="aircrew:grant/authorize_airdrop", version=None,
        used=["state:nav.carp"], outcome_summary="x", changed=["state:authority.drop_authorized"],
        run="r1", checkpoint="c1",
        pending=["inRole", "underAuthority.issuance", "underAuthority.version"],
    )
    rec = FileTraceRecorder(run="r1", directory=tmp_path)
    tid = rec.record(trace)
    assert tid == f"trace:{PRODUCER}/r1/0"


# -- task 2: file backend, ID form, durability -------------------------------

def test_file_backend_writes_one_trace_per_line_with_counting_ids(tmp_path):
    rec = FileTraceRecorder(run="live1", directory=tmp_path)
    ids = [rec.record(build_trace(
        decision_point="aircrew:decision/x", decided_by="agent:GeneralistV1.Instance1",
        in_role=None, issuance=None, version=None, run="live1",
    )) for _ in range(3)]
    assert ids == [f"trace:{PRODUCER}/live1/{n}" for n in range(3)]
    lines = (tmp_path / "traces_live1.jsonl").read_text().splitlines()
    assert len(lines) == 3
    for line, tid in zip(lines, ids):
        rec_obj = json.loads(line)
        validate_trace(rec_obj)              # each line is schema-valid
        assert rec_obj["id"] == tid


def test_ids_continue_counting_across_recorder_restart(tmp_path):
    FileTraceRecorder(run="r", directory=tmp_path).record(build_trace(
        decision_point="d", decided_by="agent:GeneralistV1.Instance1",
        in_role=None, issuance=None, version=None, run="r"))
    # a fresh recorder for the same run picks up where the file left off
    rec2 = FileTraceRecorder(run="r", directory=tmp_path)
    assert rec2.next_id() == f"trace:{PRODUCER}/r/1"


# -- task 3 + 4: record-then-commit at decision nodes, with runRef -----------

def test_authorization_decision_records_a_trace_before_commit(world, tmp_path):
    ready_for_drop(world)
    rec = FileTraceRecorder(run="live2", directory=tmp_path)
    world.attach_recorder(rec, run_id="live2", checkpoint_id="ckpt-1")
    cmd = _agent(world, "aircraft-commander")

    result = world.authorize_airdrop(cmd)
    assert result["ok"]
    ids = world.recorded_trace_ids()
    assert ids == [f"trace:{PRODUCER}/live2/0"]

    trace = json.loads((tmp_path / "traces_live2.jsonl").read_text().splitlines()[0])
    validate_trace(trace)
    assert trace["decisionPoint"] == "aircrew:decision/authorize_airdrop"
    assert trace["decidedBy"] == f"agent:{cmd}"
    # underAuthority issuance is set; inRole + underAuthority are pending KB resolution
    assert trace["underAuthority"]["issuance"] == "aircrew:grant/authorize_airdrop"
    assert set(trace["pending"]) == {"inRole", "underAuthority.issuance", "underAuthority.version"}
    # runRef links run + checkpoint (task 4)
    assert trace["runRef"] == {"run": "live2", "checkpoint": "ckpt-1", "langsmith": None}
    assert "state:authority.drop_authorized" in trace["outcome"]["changed"]


def test_reassignment_and_go_nogo_are_also_traced(world, tmp_path):
    rec = FileTraceRecorder(run="r3", directory=tmp_path)
    world.attach_recorder(rec, run_id="r3")
    cmd = _agent(world, "aircraft-commander")
    world.make_go_nogo(cmd, "GO", "all good")
    world.reassign_grant(cmd, "update_route", "copilot")
    points = [json.loads(l)["decisionPoint"]
              for l in (tmp_path / "traces_r3.jsonl").read_text().splitlines()]
    assert "aircrew:decision/make_go_nogo" in points
    assert "aircrew:decision/reassign_grant" in points


def test_no_recorder_means_no_trace_and_no_error(world):
    """Domain use with no recorder attached (unit tests, scripted-only) simply
    does not trace."""
    cmd = _agent(world, "aircraft-commander")
    assert world.make_go_nogo(cmd, "GO", "x")["ok"]
    assert world.recorded_trace_ids() == []


# -- task 5 / R3.3: a failed record commits nothing --------------------------

class _FailingRecorder:
    def record(self, trace):
        raise RuntimeError("trace store unavailable")


def test_a_failed_record_prevents_the_commit(world):
    """If recording the trace fails, the authorization does not commit (R3.3)."""
    ready_for_drop(world)
    world.attach_recorder(_FailingRecorder(), run_id="rX")
    cmd = _agent(world, "aircraft-commander")
    before = world.authority.drop_authorized
    with pytest.raises(RuntimeError):
        world.authorize_airdrop(cmd)
    # the authorization did not commit
    assert world.authority.drop_authorized == before
