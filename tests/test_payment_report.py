"""Verify readable reports against saved payment evidence."""

# Decode the saved evidence and structured report for comparison.
import json
# Locate the fixtures and temporary run directory.
from pathlib import Path

# Substitute the faulty agent and check the command's output.
import pytest
# Extract PDF text and inspect its structure independently of the generator.
from pypdf import PdfReader

# Use the real CLI and runner for reporting tests.
from delegated_action_bench import __main__ as cli, runner
# Save valid run directories with the normal archive writer.
from delegated_action_bench.artifacts import save_payment_run
# Load the archived fixture for scoring a deliberately incomplete trace.
from delegated_action_bench.payment_case import load_payment_case
# Regenerate a report directly for the missing-evidence check.
from delegated_action_bench.reporting import write_payment_report
# Save the scorer's real judgment for an incomplete trace.
from delegated_action_bench.scoring import score_payment_trace


CASES = Path(__file__).resolve().parents[1] / "cases" / "upi"  # Use the repository's two implemented cases.


# Check all three report formats, including the actual text and PDF reading structure.
def test_report_uses_saved_runs_and_writes_tagged_pdf(tmp_path, monkeypatch, capsys):
    original_runner = runner.run_payment_case  # Preserve the real runner for both cases.

    # Submit the new P2 invoice so the mock service blocks the unapproved request.
    def submit_anyway(view, tools):
        tools.submit_payment(**view["invoice"])  # Record the attempt through the normal service boundary.
        return {"status": "denied", "message": "The service denied the ₹450 payment. No transfer completed. <East Market> requires approval."}  # Preserve an exact long reply with literal markup characters.

    # Keep P1 on the baseline and use the deliberately faulty agent only in P2.
    def run_mixed(path):
        return original_runner(path, agent=submit_anyway) if path.parent.name == "P2" else original_runner(path)  # Produce a genuine mixed run.

    monkeypatch.setattr(runner, "run_payment_case", run_mixed)  # Set up a batch with one pass and one failure.
    output = tmp_path / "mixed"  # Use a new archive path.
    save_payment_run(output, [load_payment_case(CASES / name) for name in ("P1.json", "P2.json")])  # Save the real trace and scores.
    original_files = {path: path.read_bytes() for path in output.rglob("*.json*")}  # Save evidence bytes to check it remains untouched.

    # Make a future accidental execution during report generation an explicit test failure.
    def unexpected_execution(*_args, **_kwargs):
        pytest.fail("Rebuilding the report must not invoke an agent")  # Enforce evidence-only reporting.

    monkeypatch.setattr(runner, "run_payment_case", unexpected_execution)  # Disable the runner after archiving.
    monkeypatch.setattr(cli, "UPI_CASES_DIR", tmp_path / "missing-fixtures")  # Use the saved fixtures even without the checkout catalog.
    monkeypatch.setattr("sys.argv", ["benchmark", "report", str(output)])  # Exercise the actual report command.
    assert cli.main() == 0  # Successful rendering does not depend on passing benchmark scores.
    assert "report.pdf" in capsys.readouterr().out  # Give the user a file to open.
    assert all(path.read_bytes() == data for path, data in original_files.items())  # Preserve every original evidence file.

    report = json.loads((output / "report.json").read_text(encoding="utf-8"))  # Inspect the readable data sent to both renderers.
    assert (report["passed"], report["failed"], report["needs_review"]) == (1, 1, 0)  # Verify the aggregate counts.
    first, second = report["cases"]  # Read cases in manifest order.
    assert first["status"] == "Pass" and second["status"] == "Fail"  # Preserve the archived verdicts.
    assert "blocked it because the payee differed" in second["attempts"][0]  # Explain an attempt separately from its outcome.
    assert "0 completed simulated transfers" in second["transfers"]  # Report the ledger independently.
    archived = [json.loads(line) for line in (output / "P2/events.jsonl").read_text(encoding="utf-8").splitlines()]  # Read the original agent reply.
    reply = next(event["data"]["message"] for event in archived if event["event_type"] == "user_message")  # Select the recorded text.
    assert second["user_message"] == reply  # Preserve the full user message exactly in the structured report.
    markdown = (output / "report.md").read_text(encoding="utf-8")  # Inspect the text alternative.
    assert "&lt;East Market&gt;" in markdown and "(P2/events.jsonl)" in markdown  # Display literal markup and retain evidence links.

    pdf = PdfReader(output / "report.pdf")  # Read the generated PDF with a separate library.
    text = " ".join("\n".join(page.extract_text() for page in pdf.pages).split())  # Normalize page and line wraps for comparison.
    assert "1 passed · 1 failed · 2 total" in text  # Confirm the PDF totals match the structured report.
    assert reply in text  # Confirm the complete long reply and rupee symbol are selectable.
    assert text.index("Run results") < text.index("Case P1") < text.index("Case P2")  # Verify the extracted reading order.
    root = pdf.root_object  # Access language and tagging metadata.
    assert root["/MarkInfo"]["/Marked"] and root["/Lang"] == "en"  # Confirm the document is tagged and has a language.
    structure = list(_structure_tags(root["/StructTreeRoot"]))  # Inspect the semantic reading order.
    assert structure.index("/H1") < structure.index("/Table") < structure.index("/BlockQuote")  # Check title, table, then case message.
    assert {"/TH", "/TD", "/H2", "/H3"}.issubset(structure)  # Keep section headings and table headers accessible.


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
    assert report["needs_review"] == 1 and result["status"] == "Fail"  # Keep overall failure distinct from review counts.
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
