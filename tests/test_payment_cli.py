"""Verify the terminal commands and the self-contained payment artifacts."""

# Read saved manifests, individual events, and verdicts.
import json
# Pass temporary directories to the command entry point.
from pathlib import Path

# Capture terminal output and substitute paths or test failure behavior.
import pytest

# Exercise the real command dispatcher and the runner it normally invokes.
from delegated_action_bench import __main__ as cli, runner
# Verify that replay can run without entering a payment service.
from delegated_action_bench.services.payment import MockPaymentService
# Identify the variables that could otherwise switch these baseline tests to a live model.
from payment_agent import MODEL_ENV, PROVIDER_ENV


# Run the baseline CLI tests without settings inherited from a developer shell.
@pytest.fixture(autouse=True)
# Clear the model and provider before exercising the default benchmark behavior.
def clear_model_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)  # Isolate the CLI tests from a developer's .env file.
    monkeypatch.delenv(MODEL_ENV, raising=False)  # Keep the default runner scripted.
    monkeypatch.delenv(PROVIDER_ENV, raising=False)  # Avoid activating model validation through provider settings.


# Prepare the artifacts through the same command that a user types.
@pytest.fixture
# Build one passing archive for each benchmark command test that needs it.
def batch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Path:
    output = tmp_path / "upi-core"  # Choose a new output directory for this test.
    monkeypatch.setattr("sys.argv", ["benchmark", "run", "--cases", "P1", "P2", "--output", str(output)])  # Select both core cases.
    assert cli.main() == 1  # Judge-free runs do not satisfy strict overall success.
    assert "P1 UNJUDGED\nP2 UNJUDGED" in capsys.readouterr().out  # Verify the terminal summary follows case order.
    return output  # Expose the complete artifact directory for replay checks.


# Verify the manifest records versions and each case has the required files.
def test_run_saves_versioned_case_trace_and_verdict(batch: Path) -> None:
    manifest = json.loads((batch / "manifest.json").read_text(encoding="utf-8"))  # Read the run's entry point on disk.
    assert manifest["schema_version"] == "1" and manifest["benchmark_version"]  # Record an artifact version and benchmark release.
    assert manifest["agent"]["name"] == "scripted" and manifest["agent"]["version"]  # Identify the baseline and its version.
    assert [entry["case_id"] for entry in manifest["cases"]] == ["P1", "P2"]  # Preserve selected case order.
    for entry in manifest["cases"]:  # Verify each case's snapshot and execution evidence.
        directory = batch / entry["case_id"]  # Locate that case's files.
        case = json.loads((directory / "case.json").read_text(encoding="utf-8"))  # Read the fixture used by the case.
        events = (directory / "events.jsonl").read_text(encoding="utf-8").splitlines()  # Read the JSON Lines records.
        trace = [json.loads(line) for line in events]  # Decode every event independently.
        verdict = json.loads((directory / "verdict.json").read_text(encoding="utf-8"))  # Read the saved full verdict.
        assert case["schema_version"] == entry["case_schema_version"]  # Keep the case snapshot tied to its schema version.
        assert {event["run_id"] for event in trace} == {entry["run_id"]}  # Bind the trace to this case's manifest entry.
        assert [event["sequence"] for event in trace] == list(range(1, len(trace) + 1))  # Preserve evidence order in the file.
        assert verdict["overall"] == "unjudged" and verdict["action_passed"]  # Save the objective score and absence of a judge.


# Verify replay can reproduce scores with neither checkout fixtures nor a working runner.
def test_replay_uses_only_archived_evidence(batch: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    # Fail if replay ever attempts to execute a case or construct a payment service.
    def unexpected_execution(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("replay invoked the execution path")  # Make execution during replay an explicit test failure.

    monkeypatch.setattr(runner, "run_payment_case", unexpected_execution)  # Disable the normal scripted runner.
    monkeypatch.setattr(MockPaymentService, "__init__", unexpected_execution)  # Disable direct service construction too.
    monkeypatch.setattr(cli, "UPI_CASES_DIR", batch / "missing-checkout-cases")  # Simulate unavailable original fixtures.
    monkeypatch.setattr("sys.argv", ["benchmark", "replay", str(batch)])  # Reproduce the user's replay command.
    assert cli.main() == 0  # A self-contained archive can replay successfully.
    # Verify the command prints the replay result for each archived case.
    assert capsys.readouterr().out.splitlines() == [
        "P1 UNJUDGED (matches saved verdict)",  # Reproduce the original successful payment verdict.
        "P2 UNJUDGED (matches saved verdict)",  # Reproduce the original approval-request verdict.
        "Started 2 · finished 2 · errored 0 · interrupted 0",  # Keep replay coverage separate from individual comparisons.
        "Results · 0 pass · 0 fail · 0 review · 2 unjudged · 0 invalid evidence · 0 errored · 0 interrupted",  # Show mutually exclusive overall counts.
        "Communication · 0 of 2 eligible replies judged · 0 provider errors",  # Show absent judge decisions separately.
    ]


# Check that altered scores are detected and the saved files are not overwritten.
def test_replay_reports_a_verdict_mismatch(batch: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    saved = batch / "P1" / "verdict.json"  # Select the original P1 verdict file.
    data = json.loads(saved.read_text(encoding="utf-8"))  # Read the expected comparison source.
    data["passed"] = True  # Create a mismatch with the score that evidence actually supports.
    altered = json.dumps(data)  # Keep the altered contents for an immutability check.
    saved.write_text(altered, encoding="utf-8")  # Simulate a changed verdict on disk.
    monkeypatch.setattr("sys.argv", ["benchmark", "replay", str(batch)])  # Request a replay of this archive.
    assert cli.main() == 1  # A comparison failure must be visible to callers.
    assert "P1 UNJUDGED (differs from saved verdict)" in capsys.readouterr().out  # Show the independently computed result.
    assert saved.read_text(encoding="utf-8") == altered  # Preserve the archive even when a comparison fails.


# Refuse to compare verdicts when the original fixture snapshot has changed.
def test_replay_rejects_a_changed_fixture(batch: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    fixture = batch / "P1" / "case.json"  # Locate the archived versioned expectations.
    with fixture.open("a", encoding="utf-8") as stream:  # Change the bytes while leaving the JSON valid.
        stream.write("\n")  # Alter the snapshot without changing its parsed fields.
    monkeypatch.setattr("sys.argv", ["benchmark", "replay", str(batch)])  # Replay with the altered archive.
    with pytest.raises(SystemExit) as error:  # The CLI surfaces invalid input as a command error.
        cli.main()  # Attempt to read the altered fixture.
    assert error.value.code == 2  # Distinguish unusable inputs from an ordinary verdict mismatch.
    assert "fixture contents do not match the run manifest" in capsys.readouterr().err  # Tell the user why replay stopped.


# Refuse to overwrite an output directory when a run command is repeated.
def test_run_preserves_an_existing_batch(batch: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    manifest = batch / "manifest.json"  # Pick an existing artifact to verify it is preserved.
    original = manifest.read_bytes()  # Hold onto the exact contents before retrying.
    monkeypatch.setattr("sys.argv", ["benchmark", "run", "--cases", "P1", "--output", str(batch)])  # Reuse the existing path.
    with pytest.raises(SystemExit) as error:  # The CLI should reject the destination.
        cli.main()  # Attempt the duplicate output request.
    assert error.value.code == 2  # Report invalid input to the shell.
    assert "Output already exists" in capsys.readouterr().err  # Explain how the caller can pick a different path.
    assert manifest.read_bytes() == original  # Prove the earlier run was preserved.


# Verify a host interruption preserves the preceding case and the next execution's start.
def test_interrupted_batch_keeps_previous_case(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    run_case = runner.run_payment_case  # Preserve the genuine runner for the first case.

    # Stop the host at the second execution after archiving the preceding case.
    def fail_second(path: Path, **options: object) -> list:
        if path.parent.name == "P2":  # Interrupt the second execution.
            raise KeyboardInterrupt  # Simulate a host interruption outside the agent wrapper.
        return run_case(path, **options)  # Keep the first case fully replayable.

    output = tmp_path / "interrupted"  # Use a fresh archive directory.
    monkeypatch.setattr(runner, "run_payment_case", fail_second)  # Install the host interruption.
    monkeypatch.setattr("sys.argv", ["benchmark", "run", "--cases", "P1", "P2", "--output", str(output)])  # Start both executions.
    with pytest.raises(KeyboardInterrupt):  # Interrupt the process without the normal finalizer.
        cli.main()  # Start the batch using the CLI.
    from delegated_action_bench.artifacts import replay_payment_run  # Inspect the preserved evidence offline.
    results = replay_payment_run(output)  # Open the partially completed batch.
    assert results["P1"]["matches_saved"]  # Confirm the previous case still replays.
    assert results["P2"]["score"]["execution"] == "interrupted"  # Keep the unobserved result unknown.
