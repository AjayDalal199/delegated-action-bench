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
# Sync event records and publish manifest updates atomically.
import os
# Allocate execution IDs before the adapter can run.
from uuid import uuid4
# Read the benchmark version from its project metadata.
import tomllib
# Describe the versioned manifest and a replay result.
from typing import NotRequired, TypedDict

# Use the standalone agent's default provider for model runs.
from payment_agent import DEFAULT_PROVIDER

# Type the optional agent override for controlled executions.
from .adapters import PaymentAgent
# Type the records written to the durable trace.
from .evidence import RunEvent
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
# Identify the scorer that uses the configured judge before the local wording rules.
_SCORING_VERSION = "3"


# Identify a case, its exact fixture contents, and the run that produced its evidence.
class _SavedCase(TypedDict):
    case_id: str  # Name the case and its output subdirectory.
    case_schema_version: str  # Record the version of the saved fixture format.
    case_sha256: str  # Bind replay to the exact saved fixture bytes.
    run_id: str  # Bind the manifest entry to its original trace run.
    retry_of: NotRequired[str]  # Link a retry to the original execution.
    wording_assessment: NotRequired[WordingAssessment]  # Keep the wording result and evidence fingerprint when called.


# Return both the recalculated verdict and its comparison with the saved verdict.
class ReplayResult(TypedDict):
    score: PaymentScore  # Expose the full independently calculated score.
    matches_saved: bool  # Indicate whether the original verdict was reproduced.
    has_saved_verdict: NotRequired[bool]  # Flag an interrupted archive when no verdict was saved.


# Group the files belonging to one saved case.
@dataclass(frozen=True)
# Share the archived case and evidence between report generation and replay.
class ArchivedPaymentCase:
    case: PaymentCase  # Keep the verified fixture and its original expectations.
    run_id: str  # Keep the identifier tying this trace to the manifest.
    records: list[object]  # Keep event contents available even when some events are incomplete.
    verdict: object  # Keep the archived verdict for display or comparison.
    retry_of: str | None = None  # Keep the link to the execution that was retried.
    wording_assessment: object = None  # Keep the saved wording result for offline verification.


# Group the cases and configuration belonging to one saved batch.
@dataclass(frozen=True)
# Expose the same checked archive to reporting and replay.
class ArchivedPaymentRun:
    benchmark_version: str  # Identify the release recorded by the run.
    agent: dict[str, object]  # Identify the adapter and any model configuration.
    cases: list[ArchivedPaymentCase]  # Preserve the order selected by the caller.
    scoring_version: str | None = None  # Identify which scorer created the saved verdict.
    wording_judge: dict[str, str] | None = None  # Identify a configured model judge separately from the agent.


# Publish the batch index and finalize each fixture independently.
def save_payment_run(
    output: Path,  # Publish the complete run at this new path.
    cases: Sequence[PaymentCase],  # Run the requested cases in order.
    *,
    provider: str = DEFAULT_PROVIDER,  # Select the provider for a model-backed batch.
    model: str | None = None,  # Leave unset for the offline baseline.
    wording_judge: WordingJudgeConfig | None = None,  # Opt into a hosted wording judge for this batch.
    codex_model: str | None = None,  # Preserve the original Codex selection for Python callers.
    agent: PaymentAgent | None = None,  # Accept a custom adapter for controlled runs.
    retry_from: Path | None = None,  # Link retried cases to executions in an existing archive.
) -> dict[str, PaymentScore]:  # Return the score for each successfully published case.
    # Import the execution path only for new runs, so replay stays independent of it.
    from .adapters.scripted import SCRIPTED_AGENT_VERSION
    # Load the scripted runner only when payments will actually be simulated.
    from .runner import run_payment_case

    agent_metadata: dict[str, object] = {"name": "scripted", "version": SCRIPTED_AGENT_VERSION}  # Describe the default behavior.
    if codex_model is not None:  # Resolve the original Python API to the standalone process.
        if model is not None or provider not in (DEFAULT_PROVIDER, "codex"):  # Reject conflicting configurations from programmatic callers.
            raise ValueError("Use either codex_model or provider and model")  # Explain the two supported call forms.
        provider = "codex"  # Preserve the provider selected by the legacy argument.
        model = codex_model  # Use the selected Codex model.
    if agent is not None:  # Give an injected adapter its own provenance.
        if model is not None:  # Reject ambiguous adapter selection.
            raise ValueError("Use either a custom agent or a model")  # Identify the conflicting options.
        agent_metadata = {"name": "custom", "version": "1"}  # Mark the source of these controlled executions.
    if model is not None:  # Load process-launch code only for model-backed batches.
        from .adapters.process import agent_metadata as model_metadata, subprocess_payment_agent  # Use the host-side JSON Lines adapter.

        model = model.strip()  # Normalize the selected model before launching and saving it.
        agent_metadata = model_metadata(provider, model)  # Validate and record the configuration before the first case.
        if any(case.get("refresh_on_lookup") for case in cases):  # Preserve the exact alternate prompt if used by a matched fixture.
            from payment_agent.agent import MATCHED_PAYMENT_PROMPT  # Read the same prompt selected by the agent.
            agent_metadata["refresh_on_lookup_prompt"] = MATCHED_PAYMENT_PROMPT  # Bind the prompt to the case's observation flag.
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

    originals = {} if retry_from is None else {item.case["case_id"]: item for item in load_archived_payment_run(retry_from).cases}  # Load the original execution IDs.
    if retry_from is not None and any(case_id not in originals or originals[case_id].case != case for case_id, case in zip(case_ids, cases, strict=True)):  # Match each retry to the same fixture contents.
        raise ValueError("Retry cases must match cases in the original archive")  # Prevent misleading links.
    output.mkdir()  # Reserve a new directory without replacing a concurrent batch.
    manifest = {  # Store batch metadata independently of any individual case.
        "schema_version": _FORMAT_VERSION,  # Keep the existing archive layout readable.
        "benchmark_version": benchmark_version,  # Identify the benchmark release.
        "scoring_version": _SCORING_VERSION,  # Record which wording policy produced the verdicts.
        "agent": agent_metadata,  # Record the agent configuration.
        **({"wording_judge": wording_judge.metadata()} if wording_judge is not None else {}),  # Preserve judge configuration.
        "selected_case_count": len(cases),  # Retain the intended denominator after an interruption.
        "cases": saved,  # List only cases that have started.
    }
    manifest_path = output / "manifest.json"  # Keep the index at the normal replay entry point.
    _write_json(manifest_path, manifest)  # Make an empty batch discoverable before execution.
    for case, case_id in zip(cases, case_ids, strict=True):  # Preserve the caller's ordering.
        directory = output / case_id  # Store the fixture and evidence together.
        directory.mkdir()  # Create this execution's case directory.
        fixture = directory / "case.json"  # Snapshot the fixture before starting the adapter.
        _write_json(fixture, case)  # Publish the exact scenario and answer key.
        archived_case = load_payment_case(fixture)  # Validate the same snapshot used for replay.
        entry: _SavedCase = {  # Describe the execution before the agent starts.
            "case_id": case_id,  # Point to this execution's directory.
            "case_schema_version": archived_case["schema_version"],  # Retain the case schema.
            "case_sha256": sha256(fixture.read_bytes()).hexdigest(),  # Bind the evidence to the fixture bytes.
            "run_id": uuid4().hex,  # Assign a fresh ID even when retrying.
            **({"retry_of": originals[case_id].run_id} if case_id in originals else {}),  # Preserve the link to the original attempt.
        }
        with (directory / "events.jsonl").open("x", encoding="utf-8", newline="\n") as events:  # Append into a fresh evidence file.
            saved.append(entry)  # Register the execution before invoking the agent.
            _write_json(manifest_path, manifest)  # Keep all older entries available on interruption.

            # Persist each host observation before returning control to the agent.
            def persist(event: RunEvent) -> None:
                events.write(json.dumps(event, ensure_ascii=False) + "\n")  # Append one complete evidence record.
                events.flush()  # Send the record out of Python's buffer.
                os.fsync(events.fileno())  # Preserve the durable prefix if the process terminates.

            options = {} if agent is None else {"agent": agent}  # Keep the runner's default adapter when unconfigured.
            trace = run_payment_case(fixture, sink=persist, run_id=entry["run_id"], **options)  # Record the case as it executes.
        scores[case_id] = _save_verdict(manifest_path, manifest, entry, archived_case, trace, wording_judge)  # Finalize the case and include its verdict in the summary.
    return scores  # Return the already saved verdicts.


# Apply another wording judge to the same saved executions in a new archive.
def rejudge_payment_run(directory: Path, output: Path, wording_judge: WordingJudgeConfig) -> dict[str, PaymentScore]:
    archived = load_archived_payment_run(directory)  # Read and validate the original case snapshots and traces.
    output.mkdir()  # Reserve a new archive without overwriting the source or another run.
    entries: list[_SavedCase] = []  # Publish each copied case with its original execution ID.
    manifest_path = output / "manifest.json"  # Locate the index for the newly judged batch.
    # Build a new archive index linked to the existing executions.
    manifest = {
        "schema_version": _FORMAT_VERSION,  # Retain the archive layout used by offline replay.
        "benchmark_version": archived.benchmark_version,  # Retain the version that produced the original trace.
        "scoring_version": _SCORING_VERSION,  # Record the scorer used for the new verdicts.
        "agent": archived.agent,  # Preserve the evaluated agent's original identity.
        "wording_judge": wording_judge.metadata(),  # Record the independently selected new judge.
        "selected_case_count": len(archived.cases),  # Count the available executions selected for rejudging.
        "cases": entries,  # Include each case after its evidence has been copied.
    }
    _write_json(manifest_path, manifest)  # Make the new archive discoverable before sending any judge requests.
    scores: dict[str, PaymentScore] = {}  # Collect the new verdicts for the command summary.
    for saved in archived.cases:  # Judge each original execution without invoking the evaluated agent.
        case_id = saved.case["case_id"]  # Identify the fixture and new case directory.
        case_dir = output / case_id  # Keep the same per-case artifact paths.
        case_dir.mkdir()  # Reserve the directory for the copied evidence.
        fixture = case_dir / "case.json"  # Write the previously validated fixture snapshot.
        _write_json(fixture, saved.case)  # Preserve the expectations used by the original execution.
        with (case_dir / "events.jsonl").open("x", encoding="utf-8", newline="\n") as events:  # Save the original observations in order.
            for record in saved.records:  # Copy each parsed record from the source trace.
                events.write(json.dumps(record, ensure_ascii=False) + "\n")  # Keep the same event data and run identity.
            events.flush()  # Flush copied evidence before registering the case.
            os.fsync(events.fileno())  # Preserve the copied trace if rejudging is interrupted.
        # Record the copied fixture and its original execution identity.
        entry: _SavedCase = {
            "case_id": case_id,  # Index the copied case.
            "case_schema_version": saved.case["schema_version"],  # Preserve the fixture format.
            "case_sha256": sha256(fixture.read_bytes()).hexdigest(),  # Bind the index to this fixture snapshot.
            "run_id": saved.run_id,  # Pair the new judgment with the same execution.
            **({"retry_of": saved.retry_of} if saved.retry_of else {}),  # Preserve any original retry linkage.
        }
        entries.append(entry)  # Register the evidence before invoking the new judge.
        _write_json(manifest_path, manifest)  # Publish a replayable evidence prefix for interrupted rejudging.
        scores[case_id] = _save_verdict(manifest_path, manifest, entry, saved.case, saved.records, wording_judge)  # Judge the copied reply and finalize the verdict.
    return scores  # Return the results while leaving the source archive intact.


# Score the same way for a fresh execution and an existing trace.
def _save_verdict(
    manifest_path: Path,  # Supply the index that owns this case.
    manifest: dict[str, object],  # Supply the in-memory index for publishing updates.
    entry: _SavedCase,  # Supply the case entry that will hold its assessment.
    case: PaymentCase,  # Supply the verified fixture snapshot.
    records: Sequence[object],  # Supply the observations being scored.
    wording_judge: WordingJudgeConfig | None,  # Select local rules or the configured model.
) -> PaymentScore:
    assessments: list[WordingAssessment] = []  # Hold the assessment returned for this reply.
    judge = partial(_record_assessment, wording_judge, assessments) if wording_judge is not None else None  # Capture the response used by the scorer.
    score = score_payment_trace(case, records, wording_judge=judge)  # Apply the scoring rules to the original evidence.
    if assessments:  # Preserve any model or provider result received during scoring.
        entry["wording_assessment"] = assessments[0]  # Bind the assessment to the case in the manifest.
        _write_json(manifest_path, manifest)  # Publish the assessment before the final verdict.
    _write_json(manifest_path.parent / entry["case_id"] / "verdict.json", score)  # Write the final verdict for replay and reporting.
    return score  # Return the verdict used in the command summary.


# Read a run's files and score its original evidence against its original expectations.
def replay_payment_run(directory: Path) -> dict[str, ReplayResult]:
    archived = load_archived_payment_run(directory)  # Use the same case and evidence checks as the report command.
    results: dict[str, ReplayResult] = {}  # Collect each recalculated verdict and comparison.
    for saved in archived.cases:  # Rescore each saved case without any execution calls.
        used: list[WordingAssessment] = []  # Record whether replay successfully verifies this judgment.

        # Reuse the archived response only with the exact evidence the judge saw.
        def judge(context: WordingInput) -> WordingAssessment:
            assessment = replay_assessment(saved.wording_assessment, context)  # Verify the stored input fingerprint.
            used.append(assessment)  # Track whether the saved response was applicable.
            return assessment  # Reproduce the originally supplied judge response.
        try:  # Point to the affected case if it cannot replay its wording judgment.
            # Score the archive with its original evidence and wording policy.
            score = score_payment_trace(
                saved.case,  # Restore the saved requirements.
                saved.records,  # Score the original observations.
                wording_judge=judge if saved.wording_assessment is not None else None,  # Reuse any saved assessment without contacting the provider.
                judge_first=archived.scoring_version == _SCORING_VERSION,  # Apply the wording policy used when the run was saved.
            )
            if archived.scoring_version in ("2", _SCORING_VERSION) and saved.wording_assessment is not None and not used:  # Detect inconsistent evidence that made the saved judgment inapplicable.
                raise ValueError("saved wording judgment does not match the replayed evidence")  # Identify altered evidence.
        except ValueError as error:  # Identify which saved entry could not be verified.
            raise ValueError(f"{saved.case['case_id']}: {error}") from error  # Include the case in the CLI error.
        results[saved.case["case_id"]] = {  # Register the offline result under its case ID.
            "score": score,  # Preserve the current independent judgments.
            "matches_saved": score == saved.verdict,  # Compare without modifying the archived verdict.
            **({"has_saved_verdict": False} if saved.verdict is None else {}),  # Identify an unfinalized score without changing complete results.
        }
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
    # Validate the provider, model, and rubric of a configured judge.
    if "wording_judge" in manifest and (
        not isinstance(judge, dict)  # Require a structured judge configuration when present.
        or not all(isinstance(judge.get(key), str) and judge[key].strip() for key in ("provider", "model"))  # Identify the chosen provider and model.
        or judge.get("rubric_version") not in REPLAY_RUBRIC_VERSIONS  # Use the version this scorer can replay.
    ):
        raise ValueError(f"{manifest_path}: invalid or unsupported wording judge metadata")  # Reject an unreadable judge configuration.
    entries = manifest.get("cases")  # Read the saved cases in execution order.
    if not isinstance(entries, list) or (not entries and manifest.get("scoring_version") not in ("2", _SCORING_VERSION)):  # Accept empty interrupted batches from either durable archive version.
        raise ValueError(f"{manifest_path}: expected a case list")  # Reject an unreadable manifest.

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
        verdict_path = case_directory / "verdict.json"  # Locate the case's finalization marker.
        finalized = verdict_path.is_file()  # A missing marker means the writer stopped before saving a verdict.
        records = _read_events(events_path, allow_partial=not finalized)  # Parse the JSON Lines in their saved order.
        run_id = entry.get("run_id")  # Read the expected run identifier from the manifest.
        # Confirm the evidence belongs to the archived run before using it.
        if (
            not isinstance(run_id, str) or not run_id  # Require a saved run ID.
            or any(isinstance(record, dict) and record.get("run_id") != run_id for record in records)  # Bind every event object to that run.
        ):
            # Refuse event records from another run even if they came from the same case.
            raise ValueError(f"{events_path}: event run ID does not match the run manifest")
        verdict = _read_json(verdict_path) if finalized else None  # Keep an interrupted execution available for replay.
        retry_of = entry.get("retry_of")  # Read the optional original execution ID.
        if "retry_of" in entry and (not isinstance(retry_of, str) or not retry_of or retry_of == run_id):  # Verify a meaningful retry link.
            raise ValueError(f"{manifest_path}: invalid retry link for {case_id}")  # Identify the inconsistent entry.
        assessment = entry.get("wording_assessment")  # Load the saved decision when the judge was used.
        if "wording_assessment" in entry and (judge is None or not isinstance(assessment, dict)):  # Require a configured judge and a structured result.
            raise ValueError(f"{manifest_path}: invalid wording assessment for {case_id}")  # Explain which case is inconsistent.
        cases.append(ArchivedPaymentCase(case, run_id, records, verdict, retry_of, assessment))  # Keep the original evidence and any saved wording result together.
    return ArchivedPaymentRun(str(benchmark_version), agent, cases, manifest.get("scoring_version"), judge)  # Return all cases with their recorded configuration.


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
    pending = path.with_suffix(path.suffix + ".tmp")  # Write alongside the destination for an atomic rename.
    with pending.open("w", encoding="utf-8", newline="\n") as file:  # Prepare a complete JSON document.
        file.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")  # Preserve Unicode and readable indentation.
        file.flush()  # Flush buffered data before publishing the file.
        os.fsync(file.fileno())  # Synchronize its contents.
    pending.replace(path)  # Replace the index or verdict in one operation.
    directory_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)  # Open the containing directory to sync its entries.
    try:  # Ensure the directory descriptor is closed.
        os.fsync(directory_fd)  # Preserve the rename and any newly created evidence file.
    finally:  # Release the descriptor even if sync fails.
        os.close(directory_fd)  # Close the containing directory.


# Read one JSON document and include its path on a decoding error.
def _read_json(path: Path) -> object:
    try:  # Give parse errors the context needed to locate the bad artifact.
        return json.loads(path.read_text(encoding="utf-8"))  # Decode one manifest or verdict.
    except (json.JSONDecodeError, UnicodeError) as error:  # Handle corrupt JSON or unreadable text.
        raise ValueError(f"{path}: {error}") from error  # Keep the original reason alongside the path.


# Read a sequence of evidence records in JSON Lines format.
def _read_events(path: Path, *, allow_partial: bool = False) -> list[object]:
    records: list[object] = []  # Leave record shape validation to the scorer.
    with path.open("rb") as events:  # Stream lines from the saved evidence file.
        for line_number, line in enumerate(events, start=1):  # Retain the original line number for diagnostics.
            if allow_partial and not line.endswith(b"\n"):  # A terminated writer may leave a torn final record.
                break  # Keep the complete prefix only.
            try:  # Parse one complete JSON value from each line.
                records.append(json.loads(line))  # Preserve the original record order.
            except (json.JSONDecodeError, UnicodeError) as error:  # Catch an incomplete or malformed evidence line.
                raise ValueError(f"{path}:{line_number}: {error}") from error  # Point to the exact line to inspect.
    return records  # Provide only evidence, with no agent or service calls.
