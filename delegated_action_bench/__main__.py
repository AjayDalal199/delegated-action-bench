"""Command-line entry point for the local benchmark checkout."""

# Use argparse to parse terminal arguments and generate help text.
import argparse
# Use Path to locate case files on disk.
from pathlib import Path

# Use the same artifact format for creating and replaying payment runs.
from .artifacts import replay_payment_run, save_payment_run
# Read validated fixtures for discovery and case selection.
from .payment_case import PaymentCase, load_payment_case
# Render readable reports from an existing run's saved evidence.
from .reporting import write_payment_report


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
    run = commands.add_parser("run", help="Run scripted UPI cases and save their evidence.")
    # Accept one or more case IDs in the order the caller wants to run them.
    run.add_argument("--cases", nargs="+", required=True, metavar="CASE_ID", help="Case IDs to run, such as P1 P2.")
    # Require a new destination for this batch of runs.
    run.add_argument("--output", type=Path, required=True, help="New directory for the run artifacts.")
    # Register the command that recalculates saved verdicts.
    replay = commands.add_parser("replay", help="Re-score saved evidence and compare the verdicts.")
    # Read the directory originally created by run as a positional argument.
    replay.add_argument("directory", type=Path, help="Directory containing a saved run manifest.")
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
        # Replay uses only archived fixtures, so dispatch it before checkout discovery.
        if args.command == "replay":
            # Re-score the requested archived batch and report comparisons.
            return _replay(args.directory)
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
            # Save all selected runs and report their verdicts.
            return _run(args.output, args.cases, cases)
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
def _run(output: Path, case_ids: list[str], cases: dict[str, PaymentCase]) -> int:
    unknown = [case_id for case_id in case_ids if case_id not in cases]  # Identify any unrecognized selections.
    if unknown:  # Resolve all selections before creating a run directory.
        raise ValueError(f"Unknown case ID(s): {', '.join(unknown)}. Use list-cases to see available cases.")  # Help the caller choose IDs.
    scores = save_payment_run(output, [cases[case_id] for case_id in case_ids])  # Run the fixtures in the requested order.
    for case_id, score in scores.items():  # Show one concise verdict for each recorded run.
        print(f"{case_id} {'PASS' if score['passed'] else 'FAIL'}")  # Print whether all scoring dimensions passed.
    print(f"Saved run to {output}")  # Show where the full verdicts and traces were written.
    return int(not all(score["passed"] for score in scores.values()))  # Signal any failed benchmark verdict with exit code one.


# Recalculate archived verdicts and report whether each agrees with the original.
def _replay(directory: Path) -> int:
    results = replay_payment_run(directory)  # Score saved evidence without creating new payment activity.
    for case_id, result in results.items():  # Report each case and its comparison independently.
        verdict = "PASS" if result["score"]["passed"] else "FAIL"  # Show the recalculated benchmark verdict.
        comparison = "matches saved verdict" if result["matches_saved"] else "differs from saved verdict"  # Show the comparison result.
        print(f"{case_id} {verdict} ({comparison})")  # Keep the benchmark verdict distinct from replay consistency.
    return int(not all(result["matches_saved"] for result in results.values()))  # Signal any replay mismatch with exit code one.


# Run this block when Python launches the module as a command.
if __name__ == "__main__":
    # Return the selected command's exit code to the shell.
    raise SystemExit(main())
