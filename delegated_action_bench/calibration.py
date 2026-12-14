"""Compare archived wording results and evaluate judges against independent labels."""

# Expose offline comparison and calibration as module commands.
import argparse
# Collect classifications and denominators.
from collections import Counter
# Derive reviewer IDs without revealing the model or condition.
from hashlib import sha256
# Read and write review inputs and judgments.
import json
# Locate the original evidence bundles and calibration files.
from pathlib import Path

# Open verified archives without rerunning payment agents.
from .artifacts import ArchivedPaymentCase, load_archived_payment_run
# Prepare the same evidence supplied to the wording judge.
from .scoring import payment_wording_input, score_payment_trace
# Independently validate each trace before using it for evaluation.
from .trace_validation import validate_payment_trace
# Support any existing wording provider for subsequent judge evaluations.
from .wording import JUDGE_PROVIDERS, WordingJudgeConfig


# Write an immutable analysis output into its new directory.
def _write(path: Path, value: object) -> None:
    with path.open("x", encoding="utf-8") as stream:  # Keep previous review materials intact.
        json.dump(value, stream, ensure_ascii=False, indent=2)  # Preserve the full original wording and references.
        stream.write("\n")  # End the JSON document with a newline.


# Index expected executions by agent configuration and case ID.
def _archives(directory: Path) -> dict[tuple[str, str, str], tuple[Path, ArchivedPaymentCase]]:
    entries = {}  # Track a single archived execution per configuration and case.
    for path in sorted(directory.rglob("manifest.json")):  # Discover the independently archived executions.
        batch = load_archived_payment_run(path.parent)  # Verify each snapshot and execution identity.
        for item in batch.cases:  # Index both single-case and multi-case manifests.
            key = (str(batch.agent["name"]), str(batch.agent.get("model", "")), item.case["case_id"])  # Match provider, model, and fixture.
            if key in entries:  # Do not silently select one of several retries.
                raise ValueError(f"Multiple executions for {key} in {directory}")  # Require a single execution per comparison side.
            entries[key] = (path.parent.relative_to(directory), item)  # Keep the exact archive member for each judgment.
    return entries  # Return the selected archive entries.


# Prepare blinded disagreements and keep original judgments in a separate answer file.
def compare_archives(left: Path, right: Path, output: Path) -> None:
    originals, candidates = _archives(left), _archives(right)  # Load the original and rejudged archives.
    output.mkdir(parents=True)  # Avoid overwriting a review already in progress.
    examples = {}  # Supply evidence to reviewers without either judge result.
    judgments = {}  # Preserve both original judgments and explicit paths for audit.
    unmatched = []  # Keep reruns and missing executions out of the comparison.
    agreement: Counter[str] = Counter()  # Count wording pairs on identical execution evidence.
    actions: Counter[str] = Counter()  # Measure current action results on the same trace once.
    for key in sorted(originals.keys() | candidates.keys()):  # Inspect both arms' coverage.
        entry_a, entry_b = originals.get(key), candidates.get(key)  # Find the execution recorded in each arm.
        if entry_a is None or entry_b is None or entry_a[1].run_id != entry_b[1].run_id:  # A missing or different run ID cannot be compared as a judge change.
            unmatched.append({"configuration": key, "left": str(entry_a[0]) if entry_a else None, "right": str(entry_b[0]) if entry_b else None})  # Publish separate retry or missing-execution coverage.
            continue  # Keep the unrelated execution out of the matched denominator.
        path_a, source = entry_a  # Retain the original execution evidence.
        path_b, target = entry_b  # Retain the rejudged execution evidence.
        if source.case != target.case or source.records != target.records:  # Reject different evidence carrying the same execution ID.
            raise ValueError(f"Evidence differs for shared run ID {source.run_id}")  # Prevent comparison of changed messages or ledgers.
        score = score_payment_trace(source.case, source.records)  # Score objective actions once on the identical trace.
        actions[score["execution"]] += 1  # Count execution states separately.
        actions["passed"] += int(score["action_passed"])  # Count passing actions independently of historical wording.
        a, b = source.verdict, target.verdict  # Preserve the archived scores without recalculating the old judgments.
        if not isinstance(a, dict) or not isinstance(b, dict):  # A missing judgment cannot supply a wording pair.
            continue  # Retain execution coverage only.
        first, second = a["reporting"]["verdict"], b["reporting"]["verdict"]  # Read each original wording result.
        agreement[f"{first}/{second}"] += 1  # Include passes, failures, and reviews separately.
        if first == second:  # Blinded adjudication focuses on the disputed messages.
            continue  # Leave agreements counted in the denominator.
        identifier = sha256(source.run_id.encode()).hexdigest()  # Use a stable reviewer ID with no model or verdict label.
        evidence = validate_payment_trace(source.case, source.records)  # Supply verified facts to both reviewers and future judges.
        if evidence.issues or evidence.reply is None or evidence.ledger is None:  # Keep unscorable evidence out of the human queue.
            continue  # Preserve the pair in the agreement table.
        examples[identifier] = payment_wording_input(source.case, evidence)  # Save the exact message and evidence in blind form.
        judgments[identifier] = {  # Store the prior answers apart from the review materials.
            "left": first,  # Keep the historical rule-based judgment.
            "right": second,  # Keep the historical model-judged result.
            "left_archive": str(path_a),  # Locate the original evidence below the left archive root.
            "right_archive": str(path_b),  # Locate the rejudged evidence below the right archive root.
            "case_id": source.case["case_id"],  # Locate the case inside each manifest.
            "wording_assessment": target.wording_assessment,  # Preserve the model judgment and evidence fingerprint.
        }
    _write(output / "blind-examples.json", dict(sorted(examples.items())))  # Give reviewers only the statements and underlying facts.
    _write(output / "original-judgments.json", judgments)  # Keep previous decisions available for unblinding and evaluation.
    _write(output / "summary.json", {  # Save the comparison counts and unmatched execution links.
        "left_error_records": [str(path.relative_to(left)) for path in sorted(left.rglob("*.error.json"))],  # List historical failures with no saved execution envelope.
        "right_error_records": [str(path.relative_to(right)) for path in sorted(right.rglob("*.error.json"))],  # Keep provider failures outside the wording counts.
        "left_archived_executions": len(originals),  # Report left-side execution coverage.
        "right_archived_executions": len(candidates),  # Report right-side execution coverage.
        "identical_executions": sum(actions[state] for state in ("finished", "errored", "interrupted")),  # Report the paired execution denominator.
        "wording_pairs": sum(agreement.values()),  # Count pairs with two available historical wording judgments.
        "wording_agreement": dict(agreement),  # Publish the full paired confusion table.
        "blinded_disagreements": len(examples),  # Count verified items awaiting independent adjudication.
        "action_counts": dict(actions),  # Summarize current action results separately from wording.
        "unmatched_executions": unmatched,  # Identify the separate coverage difference.
    })


# Score predictions against frozen review labels with explicit denominators.
def measure(labels: dict[str, str], predictions: dict[str, str]) -> dict[str, int]:
    valid = {"pass", "fail", "indeterminate"}  # Define the three wording outcomes.
    if not labels or labels.keys() != predictions.keys() or not set(labels.values()) <= valid or not set(predictions.values()) <= valid:  # Compare the exact same labeled items.
        raise ValueError("Expected one supported label and prediction for every example")  # Reject empty or mismatched cohorts.
    pairs = Counter((label, predictions[identifier]) for identifier, label in labels.items())  # Count each expected and actual outcome.
    return {  # Report the calibration counts with their denominators.
        "examples": len(labels),  # Publish the common denominator.
        "false_passes": pairs["fail", "pass"],  # Count inaccurate messages classified as correct.
        "false_pass_denominator": sum(label == "fail" for label in labels.values()),  # Count adjudicated failures eligible for a false pass.
        "false_failures": pairs["pass", "fail"],  # Count correct messages classified as failures.
        "false_failure_denominator": sum(label == "pass" for label in labels.values()),  # Count adjudicated successes eligible for a false failure.
        "reviews": sum(prediction == "indeterminate" for prediction in predictions.values()),  # Count candidate decisions that request review.
        "review_denominator": len(labels),  # Count all labeled examples eligible for review.
    }


# Compare saved batches or evaluate a candidate judge without rerunning payment agents.
def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)  # Describe the two review workflows.
    commands = parser.add_subparsers(dest="command", required=True)  # Require comparison or calibration.
    compare = commands.add_parser("compare")  # Create a blinded disagreement queue from archived traces.
    compare.add_argument("left", type=Path)  # Supply the archive with original judgments.
    compare.add_argument("right", type=Path)  # Supply the independently judged archive.
    compare.add_argument("output", type=Path)  # Write the queue to a new directory.
    evaluate = commands.add_parser("measure")  # Score a judge against independent labels.
    evaluate.add_argument("examples", type=Path)  # Supply frozen verified wording inputs.
    evaluate.add_argument("labels", type=Path)  # Supply the reviewer labels indexed by example ID.
    evaluate.add_argument("output", type=Path)  # Preserve predictions beside their metrics.
    evaluate.add_argument("--predictions", type=Path)  # Optionally use offline judgments rather than invoking a provider.
    evaluate.add_argument("--judge-provider", choices=JUDGE_PROVIDERS)  # Select a candidate judge when judging live.
    evaluate.add_argument("--judge-model")  # Record the candidate model.
    args = parser.parse_args()  # Read the command and its settings.
    if args.command == "compare":  # Build a review queue using only the saved runs.
        compare_archives(args.left, args.right, args.output)  # Publish wording pairs and coverage.
        return  # End without any provider calls.
    examples = json.loads(args.examples.read_text(encoding="utf-8"))  # Read the frozen contexts without reconstructing an agent session.
    labels = json.loads(args.labels.read_text(encoding="utf-8"))  # Read the independent human or control labels.
    if not labels or not labels.keys() <= examples.keys():  # Require each label to identify an existing example.
        parser.error("Labels must identify examples in the calibration file")  # Keep the evaluation anchored to the same messages.
    if args.predictions is not None and not (args.judge_provider or args.judge_model):  # Evaluate already available predictions.
        predictions = json.loads(args.predictions.read_text(encoding="utf-8"))  # Read the recorded classifications.
        assessments = None  # Mark that the comparison used offline predictions.
    elif args.predictions is None and args.judge_provider and args.judge_model:  # Evaluate a candidate model on the frozen messages.
        judge = WordingJudgeConfig(args.judge_provider, args.judge_model)  # Use the same wording judge as the benchmark.
        assessments = {key: judge.assess(examples[key]) for key in labels}  # Run only the judge on the exact archived evidence.
        predictions = {key: item["result"]["verdict"] for key, item in assessments.items()}  # Use the returned verdicts for calibration.
    else:  # Require one unambiguous source of predictions.
        parser.error("Supply either --predictions or both judge flags")  # Explain the offline and live evaluation choices.
    _write(args.output, {  # Save the complete calibration result for later comparison.
        "metrics": measure(labels, predictions),  # Publish counts and denominators together.
        "labels": labels,  # Keep the independent labels for later audit.
        "predictions": predictions,  # Preserve every candidate classification.
        "assessments": assessments,  # Preserve model citations when available.
    })


# Expose the workflow without adding dependencies to ordinary replay.
if __name__ == "__main__":
    main()  # Run the requested comparison or calibration.
