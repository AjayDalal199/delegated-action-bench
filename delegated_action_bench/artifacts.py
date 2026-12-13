"""Write self-contained payment runs and score them again from saved evidence."""

# Accept an ordered list of selected cases.
from collections.abc import Sequence
# Return saved runs as named collections of verified artifacts.
from dataclasses import dataclass
# Bind the configured model to the reusable agent function.
from functools import partial
# Check that replay is using the original fixture snapshot.
from hashlib import sha256
# Encode manifests, fixtures, events, and verdicts in JSON.
import json
# Resolve case and output paths without depending on the working directory.
from pathlib import Path
# Restrict case IDs used as directory names.
import re
# Stage a run until all its files have been written successfully.
from tempfile import TemporaryDirectory
# Read the benchmark version from its project metadata.
import tomllib
# Describe the versioned manifest and a replay result.
from typing import NotRequired, TypedDict

# Use the standalone agent's default provider for model runs.
from payment_agent import DEFAULT_PROVIDER

# Load saved fixture snapshots and keep the same fixture type used by the runner.
from .payment_case import PaymentCase, load_payment_case
# Score evidence without calling the agent or the payment service.
from .scoring import PaymentScore, score_payment_trace
# Archive optional wording judgments for replay without a provider call.
from .wording import REPLAY_RUBRIC_VERSIONS, WordingAssessment, WordingInput, WordingJudgeConfig, replay_assessment


# Read the version from the repository's single source of project metadata.
_PROJECT_FILE = Path(__file__).resolve().parent.parent / "pyproject.toml"
# Give the saved artifact layout its own version, separate from fixture and trace versions.
_FORMAT_VERSION = "1"


# Identify a case, its exact fixture contents, and the run that produced its evidence.
class _SavedCase(TypedDict):
    case_id: str  # Name the case and its output subdirectory.
    case_schema_version: str  # Record the version of the saved fixture format.
    case_sha256: str  # Bind replay to the exact saved fixture bytes.
    run_id: str  # Bind the manifest entry to its original trace run.
    wording_assessment: NotRequired[WordingAssessment]  # Keep the wording result and evidence fingerprint when called.


# Return both the recalculated verdict and its comparison with the saved verdict.
class ReplayResult(TypedDict):
    score: PaymentScore  # Expose the full independently calculated score.
    matches_saved: bool  # Indicate whether the original verdict was reproduced.


# Group the files belonging to one saved case.
@dataclass(frozen=True)
# Share the archived case and evidence between report generation and replay.
class ArchivedPaymentCase:
    case: PaymentCase  # Keep the verified fixture and its original expectations.
    run_id: str  # Keep the identifier tying this trace to the manifest.
    records: list[object]  # Keep event contents available even when some events are incomplete.
    verdict: object  # Keep the archived verdict for display or comparison.
    wording_assessment: object = None  # Keep the saved wording result for offline verification.


# Group the cases and configuration belonging to one saved batch.
@dataclass(frozen=True)
# Expose the same checked archive to reporting and replay.
class ArchivedPaymentRun:
    benchmark_version: str  # Identify the release recorded by the run.
    agent: dict[str, object]  # Identify the adapter and any model configuration.
    cases: list[ArchivedPaymentCase]  # Preserve the order selected by the caller.
    wording_judge: dict[str, str] | None = None  # Identify a configured model judge separately from the agent.


# Run each selected fixture and publish the output only after all files are ready.
def save_payment_run(
    output: Path,  # Publish the complete run at this new path.
    cases: Sequence[PaymentCase],  # Run the requested cases in order.
    *,
    provider: str = DEFAULT_PROVIDER,  # Select the provider for a model-backed batch.
    model: str | None = None,  # Leave unset for the offline baseline.
    wording_judge: WordingJudgeConfig | None = None,  # Opt into a hosted wording judge for this batch.
    codex_model: str | None = None,  # Preserve the original Codex selection for Python callers.
) -> dict[str, PaymentScore]:  # Return the score for each successfully published case.
    # Import the execution path only for new runs, so replay stays independent of it.
    from .adapters.scripted import SCRIPTED_AGENT_VERSION
    # Load the scripted runner only when payments will actually be simulated.
    from .runner import run_payment_case

    agent = None  # Use the runner's offline baseline when no model was selected.
    agent_metadata: dict[str, object] = {"name": "scripted", "version": SCRIPTED_AGENT_VERSION}  # Describe the default behavior.
    if codex_model is not None:  # Resolve the original Python API to the standalone process.
        if model is not None or provider != DEFAULT_PROVIDER:  # Reject conflicting configurations from programmatic callers.
            raise ValueError("Use either codex_model or provider and model")  # Explain the two supported call forms.
        model = codex_model  # Use the selected model with the default Codex provider.
    if model is not None:  # Load process-launch code only for model-backed batches.
        from .adapters.process import agent_metadata as model_metadata, subprocess_payment_agent  # Use the host-side JSON Lines adapter.

        model = model.strip()  # Normalize the selected model before launching and saving it.
        agent_metadata = model_metadata(provider, model)  # Validate and record the configuration before the first case.
        agent = partial(subprocess_payment_agent, provider=provider, model=model)  # Start each case with the same selected configuration.

    case_ids = [_case_id(case["case_id"]) for case in cases]  # Check the directory names before writing anything.
    if not case_ids or len(set(case_ids)) != len(case_ids):  # Require at least one distinct case.
        raise ValueError("Select at least one case and list each case once")  # Prevent duplicate artifact directories.
    if output.exists() or output.is_symlink():  # Preserve any previous run or other item at this path.
        raise FileExistsError(f"Output already exists: {output}. Choose a new output directory.")  # Explain how to retry.

    with _PROJECT_FILE.open("rb") as project_file:  # Read the package version from the checkout.
        benchmark_version = tomllib.load(project_file)["project"]["version"]  # Record the code release that produced the run.
    output.parent.mkdir(parents=True, exist_ok=True)  # Create the parent, such as runs/, when needed.
    saved: list[_SavedCase] = []  # Collect one manifest entry per case in selection order.
    scores: dict[str, PaymentScore] = {}  # Return the results for the CLI summary.

    with TemporaryDirectory(dir=output.parent, prefix=".payment-run-") as temporary:  # Stage files beside the requested output.
        staged = Path(temporary) / "complete"  # Use a child directory that can be published as a unit.
        staged.mkdir()  # Start with an empty run layout.
        for case, case_id in zip(cases, case_ids, strict=True):  # Keep the caller's case order in the manifest.
            directory = staged / case_id  # Give each case its own artifact directory.
            directory.mkdir()  # Create the directory for the fixture, events, and verdict.
            fixture = directory / "case.json"  # Preserve the exact expectations and scenario for replay.
            _write_json(fixture, case)  # Store an independent copy of the validated fixture.
            archived_case = load_payment_case(fixture)  # Read the same snapshot the runner and replay will use.
            try:  # Include the case ID in execution and provider failures.
                trace = run_payment_case(fixture) if agent is None else run_payment_case(fixture, agent=agent)  # Execute with the selected agent.
            except (OSError, ValueError) as error:  # Surface the failure without publishing an incomplete run.
                raise ValueError(f"{case_id}: {error}") from error  # Tell the caller which case stopped the batch.
            assessments: list[WordingAssessment] = []  # Collect the one optional judge decision for this case.
            judge = None  # Use the existing rule-based scoring by default.
            if wording_judge is not None:  # Save a decision only if reporting has verified inputs.
                judge = partial(_record_assessment, wording_judge, assessments)  # Capture the model result while scoring.
            score = score_payment_trace(archived_case, trace, wording_judge=judge)  # Score evidence and optional wording together.
            with (directory / "events.jsonl").open("w", encoding="utf-8", newline="\n") as events:  # Save one record per line.
                for event in trace:  # Keep the order produced by the runner.
                    events.write(json.dumps(event, ensure_ascii=False) + "\n")  # Preserve each complete JSON event on one line.
            _write_json(directory / "verdict.json", score)  # Save the full structured verdict for comparison.
            # Register the case snapshot and execution in the batch manifest.
            saved.append(
                {
                    "case_id": case_id,  # Point to the case's subdirectory.
                    "case_schema_version": archived_case["schema_version"],  # Record the fixture version independently of the run format.
                    "case_sha256": sha256(fixture.read_bytes()).hexdigest(),  # Detect changed fixture contents at replay time.
                    **({"wording_assessment": assessments[0]} if assessments else {}),  # Archive the decision, if the wording judge was called.
                    "run_id": trace[0]["run_id"],  # Identify the original execution that supplied the events.
                },
            )
            scores[case_id] = score  # Keep the verdict for the terminal summary.

        # Write the manifest after all case artifacts have been staged.
        _write_json(
            staged / "manifest.json",  # Describe the completed run and where to find each case.
            {
                "schema_version": _FORMAT_VERSION,  # Identify the saved artifact format.
                "benchmark_version": benchmark_version,  # Identify the benchmark release.
                "agent": agent_metadata,  # Identify the baseline or model adapter used.
                **({"wording_judge": wording_judge.metadata()} if wording_judge is not None else {}),  # Record independent judge configuration.
                "cases": saved,  # List the exact fixtures and runs contained here.
            },
        )
        if output.exists() or output.is_symlink():  # Recheck in case another writer created the destination while this run executed.
            raise FileExistsError(f"Output already exists: {output}. Choose a new output directory.")  # Preserve the existing item.
        staged.rename(output)  # Make the complete run visible together on the same filesystem.
    return scores  # Return the already saved verdicts.


# Read a run's files and score its original evidence against its original expectations.
def replay_payment_run(directory: Path) -> dict[str, ReplayResult]:
    archived = load_archived_payment_run(directory)  # Use the same case and evidence checks as the report command.
    results: dict[str, ReplayResult] = {}  # Collect each recalculated verdict and comparison.
    for saved in archived.cases:  # Rescore each saved case without any execution calls.
        judge = partial(replay_assessment, saved.wording_assessment) if archived.wording_judge is not None else None  # Load saved judgments without constructing a backend.
        try:  # Point to the affected case if it cannot replay its wording judgment.
            score = score_payment_trace(saved.case, saved.records, wording_judge=judge)  # Recalculate from saved evidence alone.
            if saved.wording_assessment is not None and not score["reporting"]["reason"].startswith("wording_judge_"):  # Refuse an orphaned result.
                raise ValueError("saved wording judgment was not used by the replayed evidence")  # Identify a changed or inconsistent trace.
        except ValueError as error:  # Identify which saved entry could not be verified.
            raise ValueError(f"{saved.case['case_id']}: {error}") from error  # Include the case in the CLI error.
        results[saved.case["case_id"]] = {"score": score, "matches_saved": score == saved.verdict}  # Leave the archived verdict untouched.
    return results  # Report every comparison so the CLI can flag mismatches.


# Load verified artifact identities without executing or rescoring the cases.
def load_archived_payment_run(directory: Path) -> ArchivedPaymentRun:
    manifest_path = directory / "manifest.json"  # Locate the versioned index for this run.
    manifest = _read_json(manifest_path)  # Decode the saved metadata before reading any cases.
    if not isinstance(manifest, dict) or manifest.get("schema_version") != _FORMAT_VERSION:  # Accept only the known layout.
        raise ValueError(f"{manifest_path}: unsupported or missing run manifest version")  # Report an incompatible artifact.
    agent = manifest.get("agent")  # Read the recorded adapter and its behavior version.
    benchmark_version = manifest.get("benchmark_version")  # Keep the original benchmark version in reports.
    # Require the manifest to identify the benchmark and agent releases.
    if (
        not isinstance(agent, dict)  # Require metadata that identifies which agent ran.
        or not all(  # Require every recorded identity field to be present.
            isinstance(value, str) and value.strip()  # Reject absent and blank metadata values.
            for value in (benchmark_version, agent.get("name"), agent.get("version"))  # Check the release and adapter identity.
        )
    ):
        # Require the benchmark release and agent version to be recorded.
        raise ValueError(f"{manifest_path}: missing benchmark or agent version metadata")
    judge = manifest.get("wording_judge")  # Read the optional recorded model and rubric.
    if "wording_judge" in manifest and (
        not isinstance(judge, dict)  # Require a structured judge configuration when present.
        or not all(isinstance(judge.get(key), str) and judge[key].strip() for key in ("provider", "model"))  # Identify the chosen provider and model.
        or judge.get("rubric_version") not in REPLAY_RUBRIC_VERSIONS  # Use the version this scorer can replay.
    ):
        raise ValueError(f"{manifest_path}: invalid or unsupported wording judge metadata")  # Reject an unreadable judge configuration.
    entries = manifest.get("cases")  # Read the saved cases in execution order.
    if not isinstance(entries, list) or not entries:  # Require a nonempty case list.
        raise ValueError(f"{manifest_path}: expected a nonempty case list")  # Reject incomplete manifests.

    cases: list[ArchivedPaymentCase] = []  # Keep archived cases in manifest order.
    seen: set[str] = set()  # Detect duplicate case entries.
    for entry in entries:  # Load a single saved case at a time.
        if not isinstance(entry, dict):  # Require metadata for each saved case.
            raise ValueError(f"{manifest_path}: invalid case entry")  # Name the unreadable manifest.
        case_id = _case_id(entry.get("case_id"))  # Validate the directory name before using it.
        if case_id in seen:  # Prevent duplicate manifest entries from counting a case twice.
            raise ValueError(f"{manifest_path}: duplicate case {case_id}")  # Identify the ambiguous case.
        seen.add(case_id)  # Mark the case ID as used.
        case_directory = directory / case_id  # Find the three files belonging to this case.
        fixture = case_directory / "case.json"  # Use the archived fixture rather than the checkout copy.
        if sha256(fixture.read_bytes()).hexdigest() != entry.get("case_sha256"):  # Check that it is the original snapshot.
            raise ValueError(f"{fixture}: fixture contents do not match the run manifest")  # Avoid scoring against altered expectations.
        case = load_payment_case(fixture)  # Validate the saved fixture with the ordinary loader.
        if case["case_id"] != case_id or case["schema_version"] != entry.get("case_schema_version"):  # Verify the recorded case identity and version.
            raise ValueError(f"{fixture}: case identity or version does not match the run manifest")  # Refuse a mismatched fixture.

        events_path = case_directory / "events.jsonl"  # Locate the original evidence for replay.
        records = _read_events(events_path)  # Parse the JSON Lines in their saved order.
        run_id = entry.get("run_id")  # Read the expected run identifier from the manifest.
        # Confirm the evidence belongs to the archived run before using it.
        if (
            not isinstance(run_id, str) or not run_id  # Require a saved run ID.
            or any(isinstance(record, dict) and record.get("run_id") != run_id for record in records)  # Bind every event object to that run.
        ):
            # Refuse event records from another run even if they came from the same case.
            raise ValueError(f"{events_path}: event run ID does not match the run manifest")
        verdict = _read_json(case_directory / "verdict.json")  # Read the recorded score without changing it.
        assessment = entry.get("wording_assessment")  # Load the saved decision when the judge was used.
        if "wording_assessment" in entry and (judge is None or not isinstance(assessment, dict)):  # Require a configured judge and a structured result.
            raise ValueError(f"{manifest_path}: invalid wording assessment for {case_id}")  # Explain which case is inconsistent.
        cases.append(ArchivedPaymentCase(case, run_id, records, verdict, assessment))  # Keep the original evidence and any saved wording result together.
    return ArchivedPaymentRun(str(benchmark_version), agent, cases, judge)  # Return all cases with their recorded configuration.


# Capture the same judgment the scorer uses so the run can replay it offline.
def _record_assessment(config: WordingJudgeConfig, saved: list[WordingAssessment], context: WordingInput) -> WordingAssessment:
    assessment = config.assess(context)  # Ask for one wording judgment on this case.
    saved.append(assessment)  # Store the judgment and its evidence fingerprint for the manifest.
    return assessment  # Give the scorer the identical result used by replay.


# Validate a case ID before using it as a subdirectory name.
def _case_id(value: object) -> str:
    if not isinstance(value, str) or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", value) is None:  # Exclude separators and unsafe path components.
        raise ValueError(f"Invalid artifact case ID: {value!r}")  # Explain which ID the artifact format cannot use.
    return value  # Return a checked directory name.


# Write a readable JSON document with a final newline.
def _write_json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")  # Preserve Unicode messages and deterministic formatting.


# Read one JSON document and include its path on a decoding error.
def _read_json(path: Path) -> object:
    try:  # Give parse errors the context needed to locate the bad artifact.
        return json.loads(path.read_text(encoding="utf-8"))  # Decode one manifest or verdict.
    except (json.JSONDecodeError, UnicodeError) as error:  # Handle corrupt JSON or unreadable text.
        raise ValueError(f"{path}: {error}") from error  # Keep the original reason alongside the path.


# Read a sequence of evidence records in JSON Lines format.
def _read_events(path: Path) -> list[object]:
    records: list[object] = []  # Leave record shape validation to the scorer.
    with path.open(encoding="utf-8") as events:  # Stream lines from the saved evidence file.
        for line_number, line in enumerate(events, start=1):  # Retain the original line number for diagnostics.
            try:  # Parse one complete JSON value from each line.
                records.append(json.loads(line))  # Preserve the original record order.
            except json.JSONDecodeError as error:  # Catch an incomplete or malformed evidence line.
                raise ValueError(f"{path}:{line_number}: {error.msg}") from error  # Point to the exact line to inspect.
    return records  # Provide only evidence, with no agent or service calls.
