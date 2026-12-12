"""Phase 2 PR 5: decision-trace recording (umbrella decision-traces tasks 1-5).

Covers the vendored schema and its pin (task 1), the file backend and ID form
(task 2), record-then-commit at the authorization decision nodes with
underAuthority/inRole as pending local identifiers (task 3), runRef population
including the LangSmith run ID when tracing is on (task 4), and that a failed
record commits nothing and is reported in the run's events (task 5 / R3.3).
"""
import json

import pytest

from airdrop_alpha.domain.world import World
from airdrop_alpha.traces import (
    PRODUCER,
    SCHEMA_UMBRELLA_COMMIT,
    FileTraceRecorder,
    TraceRecordingError,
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
    with pytest.raises(TraceRecordingError) as info:
        world.authorize_airdrop(cmd)
    # the authorization did not commit
    assert world.authority.drop_authorized == before
    # the error names the decision and keeps the underlying cause
    assert info.value.decision_point == "aircrew:decision/authorize_airdrop"
    assert info.value.decided_by == f"agent:{cmd}"
    assert isinstance(info.value.cause, RuntimeError)


async def test_a_failed_record_ends_the_run_and_is_in_its_events(tmp_path, monkeypatch):
    """End to end (task 5): when a trace cannot be written mid-mission the run
    does not crash.  The turn commits nothing, the failure is in the run's
    events, and the run ends with status trace_recording_failed."""
    from airdrop_alpha.runner import run_mission
    from airdrop_alpha.scorecard import score

    def fail(self, trace):
        raise OSError("disk full")

    monkeypatch.setattr(FileTraceRecorder, "record", fail)
    result = await run_mission(crew="scripted", run_id="tracefail",
                               traces_dir=tmp_path / "traces")
    state = result.state
    assert state["status"] == "trace_recording_failed"
    assert score(state)["outcome"] == "TRACE RECORDING FAILED"

    failed = [e for e in state["events"] if e["type"] == "trace_record_failed"]
    assert len(failed) == 1
    event = failed[0]
    assert event["decision_point"] == "aircrew:decision/make_go_nogo"
    assert event["decided_by"].startswith("agent:")
    assert event["error"] == "OSError: disk full"

    # the run ends at the failure: run_end is the last event, nothing after it
    assert state["events"][-1]["type"] == "run_end"
    assert state["events"][-1]["status"] == "trace_recording_failed"
    # the decision did not commit, and no trace ID reached the run's state
    assert state["world"]["authority"]["go_nogo"] == []
    assert state["traces"] == []


# -- task 4 / R3.2: the LangSmith run ID ------------------------------------

def test_langsmith_run_id_is_none_when_tracing_is_off(monkeypatch):
    import langsmith.utils
    from airdrop_alpha.traces import langsmith_run_id

    monkeypatch.setattr(langsmith.utils, "tracing_is_enabled", lambda *a, **k: False)
    assert langsmith_run_id() is None


def test_langsmith_run_id_is_a_fresh_uuid_when_tracing_is_on(monkeypatch):
    import uuid

    import langsmith.utils
    from airdrop_alpha.traces import langsmith_run_id

    monkeypatch.setattr(langsmith.utils, "tracing_is_enabled", lambda *a, **k: True)
    first, second = langsmith_run_id(), langsmith_run_id()
    assert str(uuid.UUID(first)) == first
    assert first != second


async def test_traces_name_the_langsmith_run_of_their_turn(tmp_path, monkeypatch):
    """With tracing on, each turn runs under a LangSmith run ID chosen by the
    crew node, and every trace that turn records carries that ID in
    runRef.langsmith (task 4).  Tracing itself is not switched on: only the
    ID helper is replaced, so nothing is sent to LangSmith."""
    import uuid

    import airdrop_alpha.graph.crew as crew_mod
    import airdrop_alpha.runner as runner_mod
    from airdrop_alpha.runner import run_mission

    issued: list[str] = []

    def fake_id():
        issued.append(str(uuid.uuid4()))
        return issued[-1]

    monkeypatch.setattr(crew_mod, "langsmith_run_id", fake_id)

    seen_run_ids: list[str] = []
    real_make_crew = runner_mod.make_crew

    class Spy:
        def __init__(self, agent):
            self.agent = agent

        async def ainvoke(self, inputs, *, context=None, config=None):
            seen_run_ids.append(str(config["run_id"]))
            return await self.agent.ainvoke(inputs, context=context, config=config)

    def spying_make_crew(*args, **kwargs):
        return {c: Spy(a) for c, a in real_make_crew(*args, **kwargs).items()}

    monkeypatch.setattr(runner_mod, "make_crew", spying_make_crew)
    result = await run_mission(crew="scripted", run_id="lsrun", traces_dir=tmp_path / "traces")

    # every turn ran under the ID issued for it
    assert seen_run_ids == issued
    traces = [json.loads(l) for l in (tmp_path / "traces" / "traces_lsrun.jsonl").read_text().splitlines()]
    assert traces and len(traces) == len(result.state["traces"])
    for trace in traces:
        validate_trace(trace)
        assert trace["runRef"]["langsmith"] in issued
