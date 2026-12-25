"""A run stopped by the model provider halts cleanly and can be resumed.

Out of API credit, or a rejected key, is neither a mission failure nor a bug.
The run stops with a short message and a non-zero exit, keeps its checkpoints,
is marked halted so the gate never counts it, and ``--resume`` finishes it.
"""
import json

import pytest

from airdrop_alpha import halt
from airdrop_alpha.agents.scripted import ScriptedChatModel
from airdrop_alpha.cli import main
from airdrop_alpha.halt import HALT_EXIT_CODE, RunHalted


class FakeApiError(Exception):
    """Shaped like anthropic.BadRequestError for the credit-balance refusal."""
    status_code = 400

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        if status_code is not None:
            self.status_code = status_code


CREDITS = ("Your credit balance is too low to access the Anthropic API. Please go to "
           "Plans & Billing to upgrade or purchase credits.")


# -- classification -----------------------------------------------------------

def test_the_credit_balance_error_is_a_halt():
    assert halt.classify(FakeApiError(CREDITS)) == ("credits", "the API credit balance is too low")


def test_it_is_found_through_wrapping_exceptions():
    try:
        try:
            raise FakeApiError(CREDITS)
        except FakeApiError as inner:
            raise RuntimeError("model node failed") from inner
    except RuntimeError as outer:
        assert halt.classify(outer)[0] == "credits"


@pytest.mark.parametrize("status", [401, 403])
def test_a_rejected_key_is_a_halt(status):
    assert halt.classify(FakeApiError("invalid x-api-key", status))[0] == "auth"


@pytest.mark.parametrize("exc", [
    FakeApiError("Overloaded", 529), FakeApiError("rate limit exceeded", 429),
    TimeoutError("timed out"), ValueError("a bug"),
])
def test_transient_and_ordinary_errors_are_not_halts(exc):
    assert halt.classify(exc) is None


# -- a halted run, end to end (no model, no network) --------------------------

def _fly(tmp_path, run_id, *extra):
    return main(["run", "--crew", "scripted", "--quiet", "--logs", str(tmp_path),
                 "--db", str(tmp_path / "runs.sqlite"), "--run-id", run_id, *extra])


@pytest.fixture
def out_of_credit(monkeypatch):
    """The provider refuses from the 40th model call on."""
    real, calls = ScriptedChatModel._generate, {"n": 0}

    def refuse(self, *args, **kwargs):
        calls["n"] += 1
        if calls["n"] > 40:
            raise FakeApiError(CREDITS)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(ScriptedChatModel, "_generate", refuse)
    return lambda: monkeypatch.setattr(ScriptedChatModel, "_generate", real)


def test_a_run_out_of_credit_halts_cleanly_and_resumes(tmp_path, out_of_credit, capsys):
    assert _fly(tmp_path, "r1") == HALT_EXIT_CODE
    out = capsys.readouterr().out
    assert "Traceback" not in out
    assert "credit balance is too low" in out and "airdrop run --resume r1" in out
    marker = json.loads((tmp_path / "halted_r1.json").read_text())
    assert marker == {"run_id": "r1", "kind": "credits", "reason": "the API credit balance is too low"}
    assert "RUN HALTED" in (tmp_path / "transcript_r1.txt").read_text()
    assert not (tmp_path / "scorecard_r1.json").exists()      # no mission was scored

    out_of_credit()                                           # credit added: calls succeed again
    assert _fly(tmp_path, "r1", "--resume", "r1") == 0
    assert not (tmp_path / "halted_r1.json").exists()         # resuming clears the halt
    assert json.loads((tmp_path / "scorecard_r1.json").read_text())["outcome"] == "COMPLETE"


def test_without_a_checkpoint_database_the_advice_says_to_fly_again(tmp_path, out_of_credit, capsys):
    code = main(["run", "--crew", "scripted", "--quiet", "--no-db", "--logs", str(tmp_path), "--run-id", "r2"])
    assert code == HALT_EXIT_CODE
    assert "fly the run again" in capsys.readouterr().out


def test_the_gate_refuses_to_count_a_halted_run(tmp_path, out_of_credit, capsys):
    assert _fly(tmp_path, "h1") == HALT_EXIT_CODE
    capsys.readouterr()
    code = main(["gate", "--logs", str(tmp_path), "--full", "h1", "--card", "h1", "--min-runs", "1"])
    assert code == 2
    assert "Halted by a provider error" in capsys.readouterr().out


def test_other_errors_still_propagate(tmp_path, monkeypatch):
    def broken(self, *args, **kwargs):
        raise ValueError("a real bug")
    monkeypatch.setattr(ScriptedChatModel, "_generate", broken)
    with pytest.raises(Exception, match="a real bug"):
        _fly(tmp_path, "b1")
