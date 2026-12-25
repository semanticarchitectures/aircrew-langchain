"""A run that cannot continue because the model provider refuses it.

Running out of API credit, or a bad or revoked key, is not a mission failure
and not a bug: no later turn can succeed until a person fixes the account.  The
run stops cleanly, says why, keeps its checkpoints so ``--resume`` carries on
from the last step, and is recorded as halted so ``airdrop gate`` never counts
it as a flown mission.

Transient errors (rate limits, overloads, timeouts) are not halts; the model
client retries them.
"""
from __future__ import annotations

import json
from pathlib import Path

#: Exit code of ``airdrop run`` and ``airdrop fork`` for a halted run.
HALT_EXIT_CODE = 3


class RunHalted(RuntimeError):
    """A fatal provider error stopped the run.  ``kind`` is ``credits`` or ``auth``."""

    def __init__(self, run_id: str | None, kind: str, reason: str) -> None:
        super().__init__(reason)
        self.run_id, self.kind, self.reason = run_id, kind, reason

    def advice(self, *, resumable: bool) -> str:
        fix = ("Add credits (Plans & Billing in the Anthropic Console)" if self.kind == "credits"
               else "Fix ANTHROPIC_API_KEY (missing, invalid or revoked)")
        again = (f"then continue with: airdrop run --resume {self.run_id}" if resumable
                 else "then fly the run again (it ran without a checkpoint database)")
        return f"Run {self.run_id} halted: {self.reason}\n{fix}, {again}"


def _chain(exc: BaseException):
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        yield exc
        exc = exc.__cause__ or exc.__context__


def classify(exc: BaseException) -> tuple[str, str] | None:
    """``(kind, reason)`` when ``exc`` is a fatal provider error, else None."""
    for item in _chain(exc):
        text = str(getattr(item, "message", None) or item)
        low = text.lower()
        status = getattr(item, "status_code", None)
        if "credit balance is too low" in low:
            return "credits", "the API credit balance is too low"
        if status in (401, 403) or "invalid x-api-key" in low or "authentication_error" in low:
            return "auth", "the API key was rejected"
    return None


def halt_marker_path(log_dir: str | Path, run_id: str) -> Path:
    return Path(log_dir) / f"halted_{run_id}.json"


def write_halt_marker(log_dir: str | Path, halted: RunHalted) -> Path:
    path = halt_marker_path(log_dir, str(halted.run_id))
    path.write_text(json.dumps({"run_id": halted.run_id, "kind": halted.kind, "reason": halted.reason}, indent=2),
                    encoding="utf-8")
    return path
