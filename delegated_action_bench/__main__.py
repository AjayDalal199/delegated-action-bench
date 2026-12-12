"""Command-line entry point for the local benchmark checkout."""

# Use argparse to parse terminal arguments and generate help text.
import argparse
# Use Path to locate case files on disk.
from pathlib import Path

# Validate each fixture before listing its case ID.
from .payment_case import load_payment_case


# Locate cases/upi relative to this file so discovery works from any working directory.
UPI_CASES_DIR = Path(__file__).resolve().parent.parent / "cases" / "upi"


# Define the function that runs when someone launches the benchmark module.
def main() -> None:
    # Create the main parser and set the description shown in terminal help.
    parser = argparse.ArgumentParser(description="Explore the Delegated Action Benchmark.")
    # Save the selected subcommand in the parsed arguments as command.
    commands = parser.add_subparsers(dest="command")
    # Register list-cases as a command and describe it in terminal help.
    commands.add_parser("list-cases", help="List the available UPI case fixtures.")
    # Read and validate the arguments supplied on the command line.
    args = parser.parse_args()

    # Check whether the caller ran the module without choosing a command.
    if args.command is None:
        # Show the available commands and options.
        parser.print_help()
        # End the command before looking up fixtures.
        return

    # Collect case file paths in a consistent order.
    paths = sorted(path for path in UPI_CASES_DIR.glob("*.json") if path.is_file())
    # Check whether discovery found any case files.
    if not paths:
        # Show the directory searched and exit with a command-line error.
        parser.error(f"No UPI case fixtures found in {UPI_CASES_DIR}")

    # Validate the full set of cases before printing any IDs.
    try:
        # Read the case IDs from the validated fixture contents.
        cases = sorted(load_payment_case(path)["case_id"] for path in paths)
    # Turn a fixture error into a readable command-line error.
    except ValueError as error:
        # Print the fixture path and reason and exit.
        parser.error(str(error))

    # Visit each case ID in the sorted list.
    for case_id in cases:
        # Print the case ID on its own line.
        print(case_id)


# Run this block when Python launches the module as a command.
if __name__ == "__main__":
    # Start the command-line interface.
    main()
