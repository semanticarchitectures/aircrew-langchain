"""Decision-trace recording (umbrella ``decision-traces`` spec, Phase 2 tasks 1-5).

A decision node records a trace *before* it commits its action; the returned
trace ID is stored in run state.  While the KB trace store does not exist
(R3.4), traces are written to a file, one JSON object per line.  When
``kb_record_decision`` exists (R3.5) a KB backend replaces the file backend and
no decision node changes.

The trace schema is vendored as ``trace.schema.json``, pinned to the umbrella
commit recorded in :data:`SCHEMA_UMBRELLA_COMMIT` (task 1).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from importlib import resources

#: The umbrella commit the vendored trace schema is pinned to (task 1).
SCHEMA_UMBRELLA_COMMIT = "5511980ac01144b7efa784fa734f0a332f0bb104"

#: This producer's name, used in trace IDs ``trace:<producer>/<run>/<n>``.
PRODUCER = "aircrew-langchain"

_SCHEMA_CACHE: dict[str, Any] | None = None


def trace_schema() -> dict[str, Any]:
    """The vendored trace JSON Schema (parsed, cached)."""
    global _SCHEMA_CACHE
    if _SCHEMA_CACHE is None:
        text = resources.files(__package__).joinpath("trace.schema.json").read_text()
        _SCHEMA_CACHE = json.loads(text)
    return _SCHEMA_CACHE


def validate_trace(trace: dict[str, Any]) -> None:
    """Validate a trace against the pinned JSON Schema (R1.4).  Raises
    ``jsonschema.ValidationError`` if it does not conform."""
    import jsonschema

    jsonschema.validate(trace, trace_schema())


# -- the required-field skeleton ---------------------------------------------

def _empty_trace() -> dict[str, Any]:
    """A trace with every required field present and empty/null, so a recorder
    fills only what it knows and the rest is explicitly unknown (R1.3)."""
    return {
        "id": None,
        "origin": "agent",
        "decisionPoint": None,
        "decidedBy": None,
        "inRole": None,
        "underAuthority": None,
        "used": [],
        "optionsConsidered": [],
        "exception": None,
        "outcome": None,
        "precedent": [],
        "atTime": None,
        "runRef": None,
        "unknown_fields": [],
        "pending": [],
    }


class TraceRecordingError(RuntimeError):
    """A decision trace could not be recorded, so its decision did not commit
    (umbrella ``decision-traces`` design, error handling; R3.3).

    Raised by the decision node.  The crew node catches it, discards the
    turn, writes a ``trace_record_failed`` event and ends the run with status
    ``trace_recording_failed`` (task 5): a decision with no record does not go
    ahead, and the failure is in the run's events rather than lost in a crash.
    """

    def __init__(self, decision_point: str, decided_by: str | None, cause: BaseException) -> None:
        self.decision_point = decision_point
        self.decided_by = decided_by
        self.cause = cause
        super().__init__(f"could not record the trace for {decision_point} "
                         f"by {decided_by}: {type(cause).__name__}: {cause}")


def langsmith_run_id() -> str | None:
    """A fresh run ID to give a LangSmith-traced run, or None when LangSmith
    tracing is off (the default).  The crew node passes it as the agent turn's
    ``run_id`` and as the trace's ``runRef.langsmith``, so each trace links to
    the LangSmith run of the turn that made the decision (R3.2, task 4)."""
    from langsmith.utils import tracing_is_enabled

    if not tracing_is_enabled():
        return None
    import uuid

    return str(uuid.uuid4())


class TraceRecorder(Protocol):
    """Record a trace and return its ID.  File backend now; KB backend later
    (R3.5) with the same interface, so decision nodes do not change."""

    def record(self, trace: dict[str, Any]) -> str: ...


class FileTraceRecorder:
    """Writes one trace per line to ``traces_<run>.jsonl`` (R3.4).

    The write is durable (flush + fsync) before the trace ID is returned, so a
    recorded ID always corresponds to a persisted trace (R3.1/R3.3).  IDs are
    ``trace:aircrew-langchain/<run>/<n>`` with ``n`` counting within the run.
    """

    def __init__(self, run: str, directory: str | Path) -> None:
        self.run = run
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / f"traces_{run}.jsonl"
        self._n = self._count_existing()

    def _count_existing(self) -> int:
        if not self.path.exists():
            return 0
        with self.path.open() as fh:
            return sum(1 for line in fh if line.strip())

    def next_id(self) -> str:
        return f"trace:{PRODUCER}/{self.run}/{self._n}"

    def record(self, trace: dict[str, Any]) -> str:
        """Assign the next ID, validate, and durably append.  Returns the ID.
        A trace that does not validate is not written and the error propagates
        (R3.3: a failed record commits nothing)."""
        trace = dict(trace)
        trace["id"] = self.next_id()
        if trace.get("atTime") is None:
            trace["atTime"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        validate_trace(trace)  # raises before any write
        line = json.dumps(trace, separators=(",", ":"), sort_keys=True)
        with self.path.open("a") as fh:
            fh.write(line + "\n")
            fh.flush()
            import os
            os.fsync(fh.fileno())
        self._n += 1
        return trace["id"]


def build_trace(
    *,
    decision_point: str,
    decided_by: str | None,
    in_role: str | None,
    issuance: str | None,
    version: str | None,
    used: list[str] | None = None,
    outcome_summary: str | None = None,
    changed: list[str] | None = None,
    run: str | None = None,
    checkpoint: str | None = None,
    langsmith: str | None = None,
    pending: list[str] | None = None,
    unknown_fields: list[str] | None = None,
) -> dict[str, Any]:
    """Assemble a trace from a decision node's facts (R3.1).  Fields the node
    does not know are left empty and listed in ``unknown_fields`` (R1.3); fields
    known only as a local identifier are listed in ``pending`` (R3.6)."""
    trace = _empty_trace()
    trace["decisionPoint"] = decision_point
    trace["decidedBy"] = decided_by
    trace["inRole"] = in_role
    trace["underAuthority"] = {"issuance": issuance, "version": version}
    trace["used"] = list(used or [])
    trace["outcome"] = {"summary": outcome_summary, "changed": list(changed or [])}
    trace["runRef"] = {"run": run, "checkpoint": checkpoint, "langsmith": langsmith}
    trace["pending"] = sorted(set(pending or []))
    trace["unknown_fields"] = sorted(set(unknown_fields or []))
    return trace
