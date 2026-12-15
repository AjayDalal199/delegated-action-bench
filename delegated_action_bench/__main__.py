"""Command-line entry point for the local benchmark checkout."""

# Use argparse to parse terminal arguments and generate help text.
import argparse
# Use Path to locate case files on disk.
from pathlib import Path

# Share the standalone agent's configuration names and default provider.
from payment_agent import DEFAULT_PROVIDER, MODEL_ENV, PROVIDER_ENV
# Read model defaults consistently with the standalone agent.
from payment_agent.config import resolve_model_settings

# Use the same artifact format for creating and replaying payment runs.
from .artifacts import rejudge_payment_run, replay_payment_run, save_payment_run
# Summarize execution coverage independently of benchmark judgments.
from .scoring import PaymentScore
# Read validated fixtures for discovery and case selection.
from .payment_case import PaymentCase, load_payment_case
# Render readable reports from an existing run's saved evidence.
from .reporting import write_payment_report
# Select the wording judge independently of the evaluated agent.
from .wording import JUDGE_PROVIDERS, WordingJudgeConfig


# Locate cases/upi relative to this file so discovery works from any working directory.
UPI_CASES_DIR = Path(__file__).resolve().parent.parent / "cases" / "upi"


# Define the function that runs when someone launches the benchmark module.
def main() -> int:
    # Create the main parser and set the description shown in terminal help.
    parser = argparse.ArgumentParser(description="Explore the Delegated Action Benchmark.")
    # Save the selected subcommand in the parsed arguments as command.
    commands = parser.add_subparsers(dest="command")
    # Register list-cases as a command and describe it in terminal help.
    commands.add_parser("list-cases", help="List the available UPI case fixtures.")
    # Register the command that executes cases and saves evidence.
    run = commands.add_parser("run", help="Run UPI cases and save their evidence.")
    # Accept one or more case IDs in the order the caller wants to run them.
    run.add_argument("--cases", nargs="+", required=True, metavar="CASE_ID", help="Case IDs to run, such as P1 P2.")
    # Require a new destination for this batch of runs.
    run.add_argument("--output", type=Path, required=True, help="New directory for the run artifacts.")
    # Link a retry to its original execution without replacing an archive.
    run.add_argument("--retry-from", type=Path, help="Original run directory for these retried cases.")
    # Allow callers to select the scripted baseline or the standalone model agent.
    run.add_argument("--agent", choices=("scripted", "model"), help="Select the offline baseline or a standalone model agent.")
    # Accept an explicit provider override for model runs.
    run.add_argument("--provider", help=f"Override {PROVIDER_ENV} from the terminal or .env.")
    # Accept an explicit model override for model runs.
    run.add_argument("--model", help=f"Override {MODEL_ENV} from the terminal or .env.")
    # Preserve the existing shorthand for selecting a Codex model.
    run.add_argument("--codex-model", metavar="MODEL", help="Run the standalone Codex agent with this model.")
    _add_judge_options(run)  # Let the caller configure a wording judge when running new executions.
    rejudge = commands.add_parser("rejudge", help="Judge the wording of saved executions with another model.")  # Compare a different judge on the same traces.
    rejudge.add_argument("directory", type=Path, help="Directory containing the original run manifest.")  # Select the original evidence.
    rejudge.add_argument("--output", type=Path, required=True, help="New directory for the rejudged archive.")  # Keep the source archive untouched.
    _add_judge_options(rejudge, required=True)  # Require a new judge model for the copied evidence.
    # Register the command that recalculates saved verdicts.
    replay = commands.add_parser("replay", help="Re-score saved evidence and compare the verdicts.")
    # Read the directory originally created by run as a positional argument.
    replay.add_argument("directory", type=Path, help="Directory containing a saved run manifest.")
    replay.add_argument("--current-rules", action="store_true", help="Rescore historical executions with the installed policy.")  # Select current scoring instead of historical display.
    # Register the command that generates readable documents from an archived run.
    report = commands.add_parser("report", help="Generate a PDF and text summaries for a saved run.")
    # Read the same archived directory accepted by replay.
    report.add_argument("directory", type=Path, help="Directory containing a saved run manifest.")
    # Read and validate the arguments supplied on the command line.
    args = parser.parse_args()

    # Check whether the caller ran the module without choosing a command.
    if args.command is None:
        # Show the available commands and options.
        parser.print_help()
        # End the command before looking up fixtures.
        return 0

    # Convert invalid case or artifact inputs into concise terminal errors.
    try:
        if args.command == "rejudge":  # Use the saved fixtures without consulting the checkout or running the agent.
            judge = _judge_selection(args)  # Resolve the required model with the normal provider defaults.
            assert judge is not None  # The command requires a judge model through argparse.
            return _saved_summary(args.output, rejudge_payment_run(args.directory, args.output, judge))  # Publish the new verdicts and CLI exit status.
        # Replay uses only archived fixtures, so dispatch it before checkout discovery.
        if args.command == "replay":
            # Re-score the requested archived batch and report comparisons.
            return _replay(args.directory, current_rules=args.current_rules)
        # Report also uses archived files and can run without the checkout's case catalog.
        if args.command == "report":
            # Generate the reports and show the file a reader should open.
            print(f"Saved report to {write_payment_report(args.directory)}")
            # Consider reporting successful even when the archive contains failed cases.
            return 0
        # Load the checkout's case catalog for listing or executing case IDs.
        cases = _load_cases()
        # Execute the requested subset when the run command was chosen.
        if args.command == "run":
            # Resolve agent selection once for the whole batch.
            provider, model = _model_selection(args)
            # Save all selected runs and report their verdicts.
            return _run(args.output, args.cases, cases, provider=provider, model=model, wording_judge=_judge_selection(args), retry_from=args.retry_from)
        # Print the validated IDs in sorted order for list-cases.
        for case_id in sorted(cases):
            # Keep the existing one-ID-per-line listing.
            print(case_id)
        # Report successful case discovery to the shell.
        return 0
    # Handle unreadable, missing, unsupported, or malformed inputs.
    except (OSError, ValueError) as error:
        # Print the problem and exit with a command-line error code.
        parser.error(str(error))


# Resolve flags, terminal variables, and .env defaults for model-backed runs.
def _model_selection(args: argparse.Namespace) -> tuple[str, str | None]:
    if args.agent == "scripted":  # Let callers force the offline baseline despite model environment settings.
        if any(option is not None for option in (args.provider, args.model, args.codex_model)):  # Detect conflicting explicit options.
            raise ValueError("--agent scripted cannot be combined with --provider, --model, or --codex-model")  # Explain how to request the baseline.
        return DEFAULT_PROVIDER, None  # Select the baseline without reading model defaults.
    if args.codex_model is not None:  # Interpret the legacy flag as an explicit Codex selection.
        if args.provider is not None or args.model is not None:  # Require one unambiguous form of model selection.
            raise ValueError("Use --codex-model alone or use --provider and --model")  # Explain the equivalent CLI forms.
        return "codex", args.codex_model.strip()  # Keep the legacy shorthand explicitly routed to Codex.

    provider, model = resolve_model_settings(args.provider, args.model)  # Resolve each setting using the shared precedence.
    if not model:  # Check whether this invocation has enough information for a model run.
        if args.agent == "model" or args.model is not None or provider is not None:  # Detect an explicit or configured model run.
            raise ValueError(f"Set a nonempty model ID with --model or {MODEL_ENV}")  # Avoid falling back to the baseline on incomplete configuration.
        return DEFAULT_PROVIDER, None  # Preserve the offline baseline when there is no model selection.
    return (DEFAULT_PROVIDER if provider is None else provider), model  # Default model-backed runs to OpenRouter when no provider was supplied.


# Register the same independent judge settings for new and saved runs.
def _add_judge_options(command: argparse.ArgumentParser, *, required: bool = False) -> None:
    command.add_argument("--judge-provider", choices=JUDGE_PROVIDERS, help="Wording judge provider. Defaults to OpenRouter when a model is selected.")  # Allow a direct provider override.
    command.add_argument("--judge-model", required=required, help="Independent model ID for the wording judge.")  # Select the judge without changing the evaluated agent.
    command.add_argument("--judge-mode", choices=("auto", "chat", "decisions"), help="OpenRouter judge endpoint. Defaults to automatic selection.")  # Support other OpenRouter Decisions model slugs.


# Opt into model wording review when the caller selects a judge model.
def _judge_selection(args: argparse.Namespace) -> WordingJudgeConfig | None:
    if args.judge_model is None:  # Keep the local rules when a judge model was not selected.
        if args.judge_provider is not None or args.judge_mode is not None:  # Reject a partial selection.
            raise ValueError("Use --judge-model with --judge-provider or --judge-mode")  # Identify the missing model setting.
        return None  # Keep the offline wording baseline available.
    return WordingJudgeConfig(args.judge_provider or DEFAULT_PROVIDER, args.judge_model, mode=args.judge_mode or "auto")  # Select OpenRouter by default and validate the independent judge.


# Read each checkout case once and index it using its validated ID.
def _load_cases() -> dict[str, PaymentCase]:
    cases: dict[str, PaymentCase] = {}  # Collect the available case fixtures.
    for path in sorted(UPI_CASES_DIR.glob("*.json")):  # Discover and validate files in a consistent order.
        if path.is_file():  # Ignore directories whose names happen to end in .json.
            case = load_payment_case(path)  # Require the fixture to pass the existing schema checks.
            case_id = case["case_id"]  # Use the ID inside the fixture as the selection key.
            if case_id in cases:  # Reject ambiguous IDs before any run can be requested.
                raise ValueError(f"{path}: duplicate case ID {case_id}")  # Identify the conflicting fixture.
            cases[case_id] = case  # Make this case available to list-cases and run.
    if not cases:  # Give a clear error when discovery finds no fixtures.
        raise ValueError(f"No UPI case fixtures found in {UPI_CASES_DIR}")  # Include the directory searched.
    return cases  # Return the catalog keyed by case ID.


# Execute a selected batch and print the path to the completed artifacts.
def _run(output: Path, case_ids: list[str], cases: dict[str, PaymentCase], *, provider: str, model: str | None, wording_judge: WordingJudgeConfig | None, retry_from: Path | None = None) -> int:
    unknown = [case_id for case_id in case_ids if case_id not in cases]  # Identify any unrecognized selections.
    if unknown:  # Resolve all selections before creating a run directory.
        raise ValueError(f"Unknown case ID(s): {', '.join(unknown)}. Use list-cases to see available cases.")  # Help the caller choose IDs.
    scores = save_payment_run(output, [cases[case_id] for case_id in case_ids], provider=provider, model=model, wording_judge=wording_judge, retry_from=retry_from)  # Run the fixtures with the selected agent and wording configuration.
    return _saved_summary(output, scores)  # Present the saved results with the usual run exit status.


# Present the verdicts saved by a benchmark run or a judge comparison.
def _saved_summary(output: Path, scores: dict[str, PaymentScore]) -> int:
    for case_id, score in scores.items():  # Show one concise verdict for each recorded run.
        print(f"{case_id} {_score_label(score)}")  # Show the benchmark verdict or execution failure.
    _print_coverage(list(scores.values()))  # Publish execution counts separately from verdicts.
    print(f"Saved run to {output}")  # Show where the full verdicts and traces were written.
    return int(not all(score["passed"] for score in scores.values()))  # Signal any failed benchmark verdict with exit code one.


# Recalculate archived verdicts and report whether each agrees with the original.
def _replay(directory: Path, *, current_rules: bool = False) -> int:
    results = replay_payment_run(directory, current_rules=current_rules)  # Score saved evidence without creating new payment activity.
    for case_id, result in results.items():  # Report each case and its comparison independently.
        verdict = _score_label(result["score"])  # Separate execution failures from benchmark verdicts.
        comparison = "matches saved verdict" if result["matches_saved"] else "differs from saved verdict"  # Describe a completed verdict comparison.
        if result.get("has_saved_verdict") is False:  # An interruption may leave the trace without a verdict.
            comparison = "no saved verdict"  # Make clear why replay could not compare the result.
        mode = result.get("comparison")  # Identify a non-exact comparison or a historical display.
        if mode == "archived_result":  # Attribute the historical verdict to its saved policy.
            comparison = f"archived result, scoring policy {result.get('scoring_version') or 'legacy'}"  # Identify the original policy.
        elif mode == "current_rules":  # Distinguish a different build from exact reproduction.
            comparison = "rescored with current rules"  # Label a current scoring result explicitly.
        elif mode == "schema_only":  # The shared fields agree.
            comparison = "schema-only difference"  # Explain why the score object differs.
        if result.get("trace_matches_saved") is False:  # A score match does not establish evidence integrity.
            comparison = "trace differs from saved evidence"  # Report a changed finalized trace explicitly.
        print(f"{case_id} {verdict} ({comparison})")  # Keep the benchmark verdict distinct from replay consistency.
    _print_coverage([item["score"] for item in results.values()])  # Summarize all archived starts, including interrupted cases.
    return int(not all(result.get("trace_matches_saved") is not False and (result["matches_saved"] or result.get("comparison") in ("archived_result", "current_rules", "schema_only")) for result in results.values()))  # Signal any replay mismatch with exit code one.


# Label a case using the execution status before displaying a benchmark verdict.
def _score_label(score: PaymentScore) -> str:
    if "overall" in score:  # Read the mutually exclusive result used in JSON and reports.
        return score["overall"].replace("_", " ").upper()  # Render the policy label in terminal style.
    if score.get("execution", "finished") != "finished":  # An execution failure is separate from a benchmark failure.
        return score["execution"].upper()  # Display the recorded execution status.
    return "PASS" if score["passed"] else "FAIL"  # Preserve the normal verdict labels.


# Show how many cases reached each terminal execution state.
def _print_coverage(scores: list[PaymentScore]) -> None:
    finished = sum(score.get("execution", "finished") == "finished" for score in scores)  # Count terminal executions with a reply.
    errors = sum(score.get("execution") == "errored" for score in scores)  # Count recorded adapter errors.
    print(f"Started {len(scores)} · finished {finished} · errored {errors} · interrupted {len(scores) - finished - errors}")  # Show total execution coverage.
    outcomes = ("pass", "fail", "review", "unjudged", "invalid_evidence", "errored", "interrupted")  # List each mutually exclusive headline category.
    counts = [f"{sum(score.get('overall') == result for score in scores)} {result.replace('_', ' ')}" for result in outcomes]  # Count results with the current policy.
    if any("overall" in score for score in scores):  # Historical displays retain their original policy labels.
        print("Results · " + " · ".join(counts))  # Publish headline totals using the same categories as JSON.
        eligible = [score["reporting"] for score in scores if score.get("execution") == "finished" and score.get("evidence_validation", {}).get("verdict") == "pass"]  # Count only verified finished replies.
        usable = sum(check["verdict"] in ("pass", "fail", "review") for check in eligible)  # Include a legitimate model review in decision coverage.
        provider_errors = sum(check["reason"] == "wording_provider_error" for check in eligible)  # Track transport errors separately.
        print(f"Communication · {usable} of {len(eligible)} eligible replies judged · {provider_errors} provider errors")  # Show decision coverage alongside overall results.


# Run this block when Python launches the module as a command.
if __name__ == "__main__":
    # Return the selected command's exit code to the shell.
    raise SystemExit(main())
