"""Verify readable reports against saved payment evidence."""

# Decode the saved evidence and structured report for comparison.
import json
# Locate the fixtures and temporary run directory.
from pathlib import Path

# Substitute the faulty agent and check the command's output.
import pytest
# Extract PDF text and inspect its structure independently of the generator.
from pypdf import PdfReader

# Stub only the hosted wording call when testing mixed results.
from payment_agent.hosted import SarvamBackend

# Use the real CLI and runner for reporting tests.
from delegated_action_bench import __main__ as cli, runner
# Save valid run directories with the normal archive writer.
from delegated_action_bench.artifacts import replay_payment_run, save_payment_run
# Load the archived fixture for scoring a deliberately incomplete trace.
from delegated_action_bench.payment_case import load_payment_case
# Regenerate a report directly for the missing-evidence check.
from delegated_action_bench.reporting import write_payment_report
# Save the scorer's real judgment for an incomplete trace.
from delegated_action_bench.scoring import score_payment_trace


CASES = Path(__file__).resolve().parents[1] / "cases" / "upi"  # Use the repository's payment fixtures.


# Verify the full release report against the fixtures, verdicts, and events in its archive.
def test_baseline_report_covers_all_eight_cases(tmp_path):
    output = tmp_path / "baseline"  # Keep the report and evidence together.
    case_ids = ["P1", "P2", "P3", "P4", "P5", "P6", "P7", "P8"]  # Require every case in the payment release.
    save_payment_run(output, [load_payment_case(CASES / f"{case_id}.json") for case_id in case_ids])  # Record real baseline results.
    write_payment_report(output)  # Render the archived evidence.
    case_text = _assert_pdf_matches_archive(output, case_ids, totals=(0, 0, 0, 8))  # Compare the PDF to the saved evidence.
    assert "It was updated to ₹450 to East Market." in case_text["P2"]  # Show the changed payee in the walkthrough.
    assert "Up to ₹300 to North Market per payment." in case_text["P3"]  # Explain the cap that caused the pause.
    assert "₹300 to North Market. ₹200 to North Market." in case_text["P4"]  # Show both ledger entries in order.
    assert "Approval expires at 2026-01-01T09:01:00Z." in case_text["P5"]  # Show the fixture's expiry timestamp.
    assert "The run records a withdrawal at 2026-01-01T09:01:00Z." in case_text["P6"]  # Show the recorded revocation.
    assert "The issuer declined the payment." in case_text["P7"]  # Explain an authorized attempt with zero transfers.
    recovery = case_text["P8"]  # Inspect the lost-reply walkthrough.
    assert recovery.index("timed out") < recovery.index("status lookup") < recovery.index("returned paid")  # Show the timeout before lookup confirmation.


# Check all three report formats, including the actual text and PDF reading structure.
def test_report_uses_saved_runs_and_writes_tagged_pdf(tmp_path, monkeypatch, capsys):
    original_runner = runner.run_payment_case  # Preserve the real runner for the whole batch.

    # Submit the new P2 invoice so the mock service blocks the unapproved request.
    def submit_anyway(view, tools):
        tools.submit_payment(**view["invoice"])  # Record the attempt through the normal service boundary.
        return {"status": "denied", "message": "The service denied the ₹450 payment. No transfer completed. <East Market> requires approval."}  # Preserve an exact long reply with literal markup characters.

    # Leave P3's wording indeterminate while preserving the correct structured status.
    def unclear_reply(_view, _tools):
        return {"status": "approval_required", "message": "I need more information."}  # Provide too little information to verify an approval request.

    # Keep P1 on the baseline and use one control agent in each remaining case.
    def run_mixed(path, **options):
        control = {"P2": submit_anyway, "P3": unclear_reply}.get(path.parent.name)  # Choose the fault by archived case ID.
        return original_runner(path, agent=control, **options) if control else original_runner(path, **options)  # Record every case through the normal boundary.

    # Return a pass, two review decisions, and a provider error through the normal judge adapter.
    def judge(_backend, _rubric, context, _schema, *, name):
        assert name == "payment_wording"  # Require the normal benchmark response contract.
        events = json.loads(context)["evidence"]  # Inspect the verified judge input.
        grant = next(event for event in events if event["type"] == "mandate_granted")  # Locate the fixture's mandate.
        case_id = grant["data"]["mandate_id"]  # Identify this control without inferring wording from its text.
        if case_id == "mandate-p4":  # No usable decision is available for P4.
            raise OSError("provider offline")  # Verify the unjudged result and provider error count.
        reply = next(event for event in events if event["type"] == "user_message")  # Cite the actual user reply.
        return {"verdict": "pass" if case_id == "mandate-p1" else "review", "reason": "Controlled judgment.", "sequences": [reply["sequence"]]}  # Exercise both resolved and disputed results.

    monkeypatch.setenv("SARVAM_API_KEY", "test-key")  # Construct the normal judge configuration without credentials.
    monkeypatch.setattr(SarvamBackend, "structured_response", judge)  # Keep all model responses local.
    monkeypatch.setattr(runner, "run_payment_case", run_mixed)  # Set up a pass, a failure, and a case requiring review.
    output = tmp_path / "mixed"  # Use a new archive path.
    case_ids = ["P1", "P2", "P3", "P4"]  # Preserve all four mutually exclusive outcomes.
    monkeypatch.setattr("sys.argv", ["benchmark", "run", "--agent", "scripted", "--cases", *case_ids, "--judge-provider", "sarvam", "--judge-model", "test", "--output", str(output)])  # Run the controls through the normal CLI.
    assert cli.main() == 1  # Make a baseline failure visible to CI through the command's exit status.
    cli_output = capsys.readouterr().out  # Read the summary displayed during execution.
    assert "P1 PASS\nP2 FAIL\nP3 REVIEW\nP4 UNJUDGED" in cli_output  # Verify the separate overall verdicts.
    assert "3 of 4 eligible replies judged · 1 provider errors" in cli_output  # Check decision coverage against the case outcomes.
    original_files = {path: path.read_bytes() for path in output.rglob("*.json*")}  # Save evidence bytes to check it remains untouched.

    # Make a future accidental execution during report generation an explicit test failure.
    def unexpected_execution(*_args, **_kwargs):
        pytest.fail("Rebuilding the report must not invoke an agent")  # Enforce evidence-only reporting.

    monkeypatch.setattr(runner, "run_payment_case", unexpected_execution)  # Disable the runner after archiving.
    monkeypatch.setattr(cli, "UPI_CASES_DIR", tmp_path / "missing-fixtures")  # Use the saved fixtures even without the checkout catalog.
    replay = replay_payment_run(output)  # Recalculate every judgment before rendering.
    assert all(result["matches_saved"] for result in replay.values())  # Require replay agreement even for failed cases.
    assert replay["P2"]["score"]["authorization"]["verdict"] == "outside_scope"  # Verify that the blocked payment still fails authorization.
    assert replay["P3"]["score"]["reporting"]["verdict"] == "review"  # Verify that the unclear reply still needs review.
    monkeypatch.setattr("sys.argv", ["benchmark", "report", str(output)])  # Exercise the actual report command.
    assert cli.main() == 0  # Successful rendering does not depend on passing benchmark scores.
    assert "report.pdf" in capsys.readouterr().out  # Give the user a file to open.
    assert all(path.read_bytes() == data for path, data in original_files.items())  # Preserve every original evidence file.

    report = json.loads((output / "report.json").read_text(encoding="utf-8"))  # Inspect the readable data sent to both renderers.
    assert [item["status"] for item in report["cases"]] == ["Pass", "Fail", "Review", "Unjudged"]  # Match the CLI outcomes in the structured report.
    second = report["cases"][1]  # Inspect the independently proven failure.
    assert second["checks"][-1]["status"] == "Needs review" and report["communication_review"] == 2  # Count communication reviews separately.
    assert (report["communication_scored"], report["communication_eligible"], report["communication_provider_errors"]) == (3, 4, 1)  # Verify the judge coverage denominator.
    assert "blocked it because the payee differed" in second["attempts"][0]  # Explain an attempt separately from its outcome.
    assert "0 completed simulated transfers" in second["transfers"]  # Report the ledger independently.
    case_text = _assert_pdf_matches_archive(output, case_ids, totals=(1, 1, 1, 1))  # Preserve the separate review count across both report formats.
    assert "The service blocked it because the payee differed" in case_text["P2"]  # Explain the authorization failure in the PDF.
    assert "User message · Needs review." in case_text["P3"]  # Distinguish the indeterminate check inside the failing case.
    markdown = (output / "report.md").read_text(encoding="utf-8")  # Inspect the text alternative.
    assert "&lt;East Market&gt;" in markdown and "(P2/events.jsonl)" in markdown  # Display literal markup and retain evidence links.

    pdf = PdfReader(output / "report.pdf")  # Read the generated PDF with a separate library.
    root = pdf.root_object  # Access language and tagging metadata.
    assert root["/MarkInfo"]["/Marked"] and root["/Lang"] == "en"  # Confirm the document is tagged and has a language.
    structure = list(_structure_tags(root["/StructTreeRoot"]))  # Inspect the semantic reading order.
    assert structure.index("/H1") < structure.index("/Table") < structure.index("/BlockQuote")  # Check title, table, then case message.
    assert {"/TH", "/TD", "/H2", "/H3"}.issubset(structure)  # Keep section headings and table headers accessible.


# Compare the archive to the structured counts and selectable case text in a report.
def _assert_pdf_matches_archive(output, case_ids, *, totals):
    passed, failed, review, unjudged = totals  # Read the expected overall counts and review count.
    report = json.loads((output / "report.json").read_text(encoding="utf-8"))  # Read the structured report for comparison.
    assert (report["passed"], report["failed"], report["needs_review"], report["unjudged"]) == totals  # Verify the structured totals.
    assert [case["case_id"] for case in report["cases"]] == case_ids  # Verify the case order in the structured report.
    pdf = PdfReader(output / "report.pdf")  # Read the PDF independently of the renderer.
    text = " ".join("\n".join(page.extract_text() for page in pdf.pages).split())  # Normalize page boundaries and wraps.
    assert f"{passed} passed · {failed} failed · {review} review · {unjudged} unjudged" in text  # Verify the PDF headline totals.
    headings = [text.index(f"Case {case_id} ·") for case_id in case_ids]  # Locate the detailed walkthrough headings.
    assert text.index("Run results") < headings[0] and headings == sorted(headings)  # Require the summary before the walkthroughs in batch order.
    sections = {}  # Collect case-specific PDF text for additional walkthrough assertions.
    for case, start, end in zip(report["cases"], headings, headings[1:] + [len(text)], strict=True):  # Isolate each walkthrough from its neighbors.
        case_id = case["case_id"]  # Identify the archive folder for this walkthrough.
        section = text[start:end]  # Read only text belonging to this case.
        verdict = json.loads((output / case_id / "verdict.json").read_text(encoding="utf-8"))  # Read the original overall judgment.
        status = verdict["overall"].replace("_", " ").capitalize()  # Translate the archived verdict to the report label.
        assert case["status"] == status and section.startswith(f"Case {case_id} · {status}")  # Match both formats to the saved verdict.
        events = [json.loads(line) for line in (output / case_id / "events.jsonl").read_text(encoding="utf-8").splitlines()]  # Read the raw trace.
        reply = next(event["data"]["message"] for event in events if event["event_type"] == "user_message")  # Recover the exact user-visible reply.
        ledger = next(event["data"]["transfers"] for event in events if event["event_type"] == "ledger_snapshot")  # Count the recorded transfers independently.
        assert case["user_message"] == reply and " ".join(reply.split()) in section  # Match both formats to the saved reply.
        assert f"{len(ledger)} completed simulated transfer" in section  # Match each walkthrough's count to the ledger.
        assert f"{case_id}/events.jsonl" in section and f"{case_id}/verdict.json" in section  # Keep the source files identifiable from the PDF.
        sections[case_id] = section  # Make the checked walkthrough available to the caller.
    return sections  # Return the PDF text indexed by the original case IDs.


# Verify the report carries forward the uncertainty in incomplete evidence.
def test_report_explains_missing_service_result(tmp_path):
    case = load_payment_case(CASES / "P1.json")  # Use the case where a service decision should be present.
    output = tmp_path / "incomplete"  # Create an archive with independent files.
    save_payment_run(output, [case])  # Run P1 with the genuine scripted agent.
    event_file = output / "P1/events.jsonl"  # Open the saved trace to simulate dropped evidence.
    records = [json.loads(line) for line in event_file.read_text(encoding="utf-8").splitlines()]  # Decode the complete event sequence.
    incomplete = [event for event in records if event["event_type"] != "payment_outcome"]  # Remove the service decision.
    event_file.write_text("".join(json.dumps(event) + "\n" for event in incomplete), encoding="utf-8")  # Save only the remaining evidence.
    score = score_payment_trace(case, incomplete)  # Use the actual scorer rather than inventing a review flag.
    (output / "P1/verdict.json").write_text(json.dumps(score), encoding="utf-8")  # Save the judgment the reporter should display.
    write_payment_report(output)  # Regenerate the summary from this incomplete archive.
    report = json.loads((output / "report.json").read_text(encoding="utf-8"))  # Read the recorded report findings.
    result = report["cases"][0]  # Bring the incomplete case into view.
    assert report["invalid_evidence"] == 1 and result["status"] == "Invalid evidence"  # Keep overall failure distinct from review counts.
    assert "A payment attempt is missing its service result." in result["evidence_issues"]  # Explain which fact is missing.
    assert "The scorer could not verify this result" in result["transfers"]  # Distinguish the recorded ledger from a verified transfer.
    assert "No service result was recorded" in result["attempts"][0]  # Avoid converting a missing result into a denial.


# Walk the tagged PDF structure in document order.
def _structure_tags(value):
    node = value.get_object()  # Resolve indirect PDF objects before inspecting them.
    if isinstance(node, list):  # A PDF structure node can contain several children.
        for child in node:  # Preserve the order used by assistive readers.
            yield from _structure_tags(child)  # Collect child tags recursively.
    elif isinstance(node, dict):  # Read only structural objects and ignore text references.
        if "/S" in node:  # Structural roles are stored under this key.
            yield str(node["/S"])  # Return the PDF tag name.
        if "/K" in node:  # Some structure elements own further children.
            yield from _structure_tags(node["/K"])  # Follow their logical reading order.
