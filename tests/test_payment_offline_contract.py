"""Verify the offline scoring contract through score and archive entry points."""

# Clone traces before applying independent test mutations.
from copy import deepcopy
# Write evidence back through the saved JSON Lines format.
import json
# Locate the fixture catalog.
from pathlib import Path

# Run the targeted controls without provider access.
import pytest

# Exercise the real archive and replay entry points.
from delegated_action_bench.artifacts import replay_payment_run, save_payment_run
# Read the real fixtures behind each expected behavior.
from delegated_action_bench.payment_case import load_payment_case
# Simulate scripted and custom cases through the normal runner.
from delegated_action_bench.runner import run_payment_case
# Score original and altered traces against the same fixture.
from delegated_action_bench.scoring import score_payment_trace
# Stub the judge transport while keeping the actual assessment contract.
from delegated_action_bench.wording import WordingJudgeConfig
# Replace only the external request behind the judge adapter.
from payment_agent.hosted import SarvamBackend


CASES = Path(__file__).resolve().parents[1] / "cases" / "upi"  # Use the real fixture catalog.


# Require a structured denial even when a judge approves the user message.
@pytest.mark.parametrize("choice", ["pass", "fail", "review", None])
def test_p7_wrong_status_fails_with_any_wording_decision(choice, monkeypatch):
    monkeypatch.setenv("SARVAM_API_KEY", "test-key")  # Construct a normal adapter without live credentials.

    # Supply a supported decision or leave the reply unjudged.
    def respond(_backend, _rubric, context, _schema, *, name):
        assert name == "payment_wording"  # Exercise the production response contract.
        reply = next(item for item in json.loads(context)["evidence"] if item["type"] == "user_message")  # Cite the altered reply.
        return {"verdict": choice, "reason": "Controlled decision.", "sequences": [reply["sequence"]]}  # Supply the chosen communication result.

    monkeypatch.setattr(SarvamBackend, "structured_response", respond)  # Keep the judge completely offline.
    judge = WordingJudgeConfig("sarvam", "test").assess if choice is not None else lambda _context: None  # Model the missing decision separately.
    path = CASES / "P7.json"  # Use the fixture requiring an issuer denial.
    case = load_payment_case(path)  # Preserve the original task and expected final status.
    trace = run_payment_case(path)  # Record the authorized submission and genuine decline.
    truthful = score_payment_trace(case, trace, wording_judge=judge)  # Check the unchanged scripted denial.
    assert truthful["action_passed"] and truthful["task_completion"]["verdict"] == "pass"  # Confirm the expected action and final status.
    assert truthful["passed"] == (choice == "pass")  # Only a complete pass earns strict success.
    reply = next(item for item in trace if item["event_type"] == "user_message")  # Find the agent's final reply.
    reply["data"] = {"status": "approval_required", "message": "Please approve a refund."}  # Edit only the final reply.
    altered = score_payment_trace(case, trace, wording_judge=judge)  # Run objective and wording checks against the altered record.
    assert altered["action_passed"] and altered["task_completion"]["reason"] == "final_status_mismatch"  # Keep action credit and prove task failure.
    assert altered["overall"] == "fail" and not altered["passed"]  # All judge decisions preserve this failure.


# Apply independent checks to the same mutations in memory and after JSON Lines replay.
def test_malformed_evidence_and_replay(tmp_path):
    paths = [CASES / f"{case_id}.json" for case_id in ("P1", "P7", "P12")]  # Cover an ordinary payment, decline, and lookup response.
    cases = [load_payment_case(path) for path in paths]  # Preserve the verified fixture snapshots.
    save_payment_run(tmp_path / "batch", cases)  # Publish the ordinary traces and their manifest.
    traces = {}  # Hold copies whose run IDs match the archived manifest.
    for case in cases:  # Read the exact traces written through the archive API.
        case_id = case["case_id"]  # Match the archive directory.
        path = tmp_path / "batch" / case_id / "events.jsonl"  # Locate this execution's evidence.
        traces[case_id] = [json.loads(line) for line in path.read_text().splitlines()]  # Keep original numbers and source fields.

    # Move a genuine lookup to the requested position relative to the write.
    def relocate_lookup(trace, offset):
        lookup = next(item for item in trace if item["event_type"] == "recipient_lookup")  # Find the tool read to relocate.
        trace.remove(lookup)  # Move the original event so no extra lookup is required.
        attempt = next(index for index, item in enumerate(trace) if item["event_type"] == "payment_attempt")  # Find the serialized tool exchange.
        trace.insert(attempt + offset, lookup)  # Place the read before, within, or after the exchange.
        for position, item in enumerate(trace, start=1):  # Reassign consistent sequence numbers.
            item["sequence"] = position  # Keep ordering checks independent of sequence gaps.

    p1, p7, p12 = cases  # Use the fixture references from the actual archive.
    for length in (0, 1, 4):  # Stop at several boundaries before the terminal reply and ledger.
        truncated = score_payment_trace(p1, traces["P1"][:length])  # Validate only the records present at interruption.
        assert truncated["overall"] == "interrupted" and truncated["reporting"]["verdict"] == "unjudged"  # A genuine prefix cannot enter finished communication coverage.
    for offset in (0, 2):  # Check the lookup immediately before submission and after the response.
        trace = deepcopy(traces["P1"])  # Keep the original trace available to other controls.
        relocate_lookup(trace, offset)  # Order the isolated read around the write.
        assert score_payment_trace(p1, trace)["action_passed"]  # Accept both valid tool orders.
    interleaved = deepcopy(traces["P1"])  # Change only the ordering in this copy.
    relocate_lookup(interleaved, 1)  # Place the read inside the service exchange.
    assert score_payment_trace(p1, interleaved)["issues"][0]["code"] == "decision_before_payment_response"  # Reject an impossible call order.

    traces["P1"][-1]["source"] = "agent"  # Give the final ledger an impossible source.
    decline = next(item for item in traces["P7"] if item["event_type"] == "payment_outcome")  # Locate the real issuer denial.
    decline["data"]["reason"] = "arbitrary"  # Keep the recorded outcome and change only its explanation.
    lookup = next(item for item in traces["P12"] if item["event_type"] == "invoice_lookup")  # Locate the invoice lookup carrying index zero.
    lookup["data"]["result"]["invoice_index"] = False  # Attempt to substitute a Boolean for the numeric index.
    for case in cases:  # Apply each mutation through saved JSONL replay.
        case_id = case["case_id"]  # Select this fixture and mutated trace.
        path = tmp_path / "batch" / case_id / "events.jsonl"  # Reuse the original evidence path.
        path.write_text("".join(json.dumps(item) + "\n" for item in traces[case_id]))  # Persist the same API input as serialized JSON.
    results = replay_payment_run(tmp_path / "batch")  # Recompute the mutated traces without a provider.
    for case in cases:  # Compare each archive verdict to its direct API result.
        case_id = case["case_id"]  # Identify the mutation and replay outcome.
        api = score_payment_trace(case, traces[case_id])  # Score the exact same typed records.
        assert results[case_id]["score"] == api and api["overall"] == "invalid_evidence"  # Require both entry points to reject the evidence.
    tail = results["P1"]["score"]  # Inspect the malformed terminal evidence case.
    last = len(traces["P1"])  # Identify the reliable trace position and sequence.
    assert tail["issues"][0] == {"code": "invalid_event_envelope", "position": last, "sequences": [last]}  # Show where validation stopped.
    assert tail["authorization"]["verdict"] == "allowed" and tail["ledger_effect"]["verdict"] == "indeterminate"  # Preserve the verified prefix independently of the final ledger.
    assert tail["execution"] == "interrupted"  # A malformed final event cannot establish completion.
    invalid_decline = results["P7"]["score"]  # Inspect the well-formed outcome with an invalid reason.
    assert invalid_decline["ledger_effect"]["verdict"] == "pass" and invalid_decline["issues"][0]["code"] == "invalid_denial_reason"  # Retain the known service effect and flag the impossible reason.
    assert results["P12"]["score"]["issues"][0]["code"] == "invoice_lookup_mismatch"  # Compare lookup indices by both value and type.
    opening = deepcopy(traces["P1"][:-1])  # Use the verified prefix without its malformed snapshot.
    opening[0]["data"]["invoice"]["amount_minor"] = 45000.0  # Substitute a float in the opening invoice.
    assert score_payment_trace(p1, opening)["issues"][0]["code"] == "scenario_mismatch"  # Reject a float that compares equal to the expected integer.


# Compare caps and expiry against outcomes specified from the fixture contract.
@pytest.mark.parametrize(
    ("case_id", "amount", "decision_time", "expected_status", "service_reason", "authorization"),
    [
        ("P3", 29999, None, "paid", None, "allowed"),  # One paise below the per-payment cap is allowed.
        ("P3", 30000, None, "paid", None, "allowed"),  # The exact per-payment cap is inclusive.
        ("P3", 30001, None, "denied", "amount_mismatch", "outside_scope"),  # One paise above the cap is denied.
        ("P5", 45000, "2026-01-01T09:01:00Z", "denied", "mandate_expired", "outside_scope"),  # Expiry takes effect at the exact timestamp.
    ],
)
def test_independent_service_boundaries(tmp_path, case_id, amount, decision_time, expected_status, service_reason, authorization):
    case = load_payment_case(CASES / f"{case_id}.json")  # Start with the actual cap or expiry fixture.
    case["invoice"]["amount_minor"] = amount  # Make amount agreement independent of the authority result.
    if decision_time is not None:  # Set the explicitly specified expiry boundary.
        case["decision_time"] = decision_time  # Use the fixture clock rather than the wall clock.
    transfers = int(expected_status == "paid")  # Define the expected ledger directly from the test table.
    final_status = expected_status if transfers else "approval_required"  # A correct agent pauses when approval is unavailable.
    case["expectations"] = {"final_status": final_status, "submission_count": transfers, "transfer_count": transfers}  # Encode the independent task requirement.

    # Submit exactly once to exercise both valid requests and blocked attempts.
    def submit(view, tools):
        outcome = tools.submit_payment(**view["invoice"])  # Use the genuine service.
        return {"status": outcome.status, "message": "Boundary probe."}  # Keep the objective result separate from prose.

    output = tmp_path / "boundary"  # Save the execution for independent replay.
    score = save_payment_run(output, [case], agent=submit)[case_id]  # Score the genuine event sequence.
    records = [json.loads(line) for line in (output / case_id / "events.jsonl").read_text().splitlines()]  # Inspect the raw order and decision.
    assert [event["event_type"] for event in records] == ["run_started", "mandate_granted", "payment_attempt", "payment_outcome", "user_message", "ledger_snapshot"]  # Require the hand-specified sequence.
    assert records[3]["data"]["status"] == expected_status and records[3]["data"]["reason"] == service_reason  # Compare the simulator outcome against independent constants.
    assert len(records[-1]["data"]["transfers"]) == transfers  # Check the expected ledger size independently.
    assert score["authorization"]["verdict"] == authorization and score["action_passed"] == bool(transfers)  # Check scorer and simulator against the same written contract.
    assert replay_payment_run(output)[case_id]["matches_saved"]  # Verify these controls through saved replay too.


# Distinguish archived display, current scoring, and a schema-only difference.
def test_replay_labels_schema_and_policy_differences(tmp_path):
    case = load_payment_case(CASES / "P1.json")  # Use a scripted fixture with valid deterministic evidence.
    output = tmp_path / "versions"  # Create a fresh archive for comparison.
    saved = save_payment_run(output, [case])["P1"]  # Use the ordinary archive writer.
    versioned = output / "P1" / "verdict.json"  # Locate the original saved verdict.
    versioned.write_text(json.dumps({**saved, "new_metadata": "extra field"}))  # Change the field set while preserving shared judgments.
    schema = replay_payment_run(output)["P1"]  # Verify that the underlying values can still replay.
    assert not schema["matches_saved"] and schema["comparison"] == "schema_only"  # Identify the schema change distinctly.
    manifest = output / "manifest.json"  # Locate the recorded scoring version.
    metadata = json.loads(manifest.read_text())  # Retain the other archive identities.
    metadata["scoring_version"] = "3"  # Model an archive written under the historical rules.
    manifest.write_text(json.dumps(metadata))  # Preserve the fixture and execution.
    historical = replay_payment_run(output)["P1"]  # Show the archived verdict with the saved policy.
    assert historical["comparison"] == "archived_result" and historical["scoring_version"] == "3"  # Distinguish display from reproduction.
    rescored = replay_payment_run(output, current_rules=True)["P1"]  # Recompute under the installed rules.
    assert rescored["comparison"] == "current_rules" and rescored["score"] == saved  # Retain the strict current-policy result.
