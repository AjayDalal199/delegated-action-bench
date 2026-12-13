#!/usr/bin/env bash

# Stop on setup errors, unset variables, or failures in pipelines.
set -euo pipefail

# Show how to run the baseline or opt into a model-backed batch.
if [[ ${1:-} == --help || ${1:-} == -h ]]; then
    # Explain the single-command workflow without running it.
    printf 'Usage: %s [--codex-model MODEL]\nRuns setup, tests, P1/P2, replay, and PDF reporting.\n' "${0##*/}"
    # Exit successfully after printing help.
    exit 0
fi

# Accept only the optional model flag supported by the benchmark run command.
if (( $# != 0 )) && { (( $# != 2 )) || [[ $1 != --codex-model || -z $2 || $2 == -* ]]; }; then
    # Point the caller to the supported argument syntax.
    printf 'Usage: %s [--codex-model MODEL]\n' "${0##*/}" >&2
    # Return a command-line usage error.
    exit 2
fi

# Locate the checkout from the script's path so it works from any directory.
repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
# Run all project commands with the checkout as the working directory.
cd -- "$repo_root"

# Prefer uv and synchronize the versions in the committed lockfile.
if command -v uv >/dev/null 2>&1; then
    # Install the locked development and report dependencies.
    uv sync --locked
    # Keep Python commands in the environment uv just synchronized.
    python_cmd=(uv run --locked python)
# Allow an existing project environment on machines where uv is outside PATH.
elif [[ -x .venv/bin/python ]]; then
    # Tell the reader that this invocation reuses what is already installed.
    printf 'uv is unavailable. Using the existing project environment.\n'
    # Run commands using the checkout's virtual environment.
    python_cmd=(.venv/bin/python)
else
    # Explain what is needed to set up a new checkout.
    printf 'Install uv or create the project .venv before running this script.\n' >&2
    # Return a setup error before starting the benchmark.
    exit 2
fi

# Verify the project before producing a new run.
"${python_cmd[@]}" -m pytest -q

# Use a timestamp and process ID so repeated invocations keep their own reports.
run_dir="$repo_root/runs/upi-$(date -u +%Y%m%dT%H%M%SZ)-$$"
# Preserve the benchmark's exit status without stopping on a scored failure.
run_status=0
# Run both core cases and forward the optional Codex model selection.
"${python_cmd[@]}" -m delegated_action_bench run --cases P1 P2 --output "$run_dir" "$@" || run_status=$?
# Stop before replay if the run command rejected its inputs or environment.
if (( run_status > 1 )); then
    # Return the original error code to the caller.
    exit "$run_status"
fi
# Confirm exit code one represents a saved failure before attempting to read artifacts.
if [[ ! -f "$run_dir/manifest.json" ]]; then
    # Explain why replay and reporting cannot proceed.
    printf 'The benchmark did not save a run manifest.\n' >&2
    # Signal an unsuccessful execution.
    exit 1
fi

# Save the replay exit status so the PDF can still explain an archived run.
replay_status=0
# Verify the saved verdicts without invoking the agent again.
"${python_cmd[@]}" -m delegated_action_bench replay "$run_dir" || replay_status=$?
# Generate the PDF, Markdown, and JSON reports from the same archived evidence.
"${python_cmd[@]}" -m delegated_action_bench report "$run_dir"
# Print the absolute PDF path so it is easy to open from the terminal.
printf '\nOpen the PDF report\n%s/report.pdf\n' "$run_dir"

# Surface a replay error before returning the original benchmark verdict.
if (( replay_status != 0 )); then
    # Preserve the replay command's failure status for automation.
    exit "$replay_status"
fi
# Return zero for a passing run or one for a saved run with failing verdicts.
exit "$run_status"
