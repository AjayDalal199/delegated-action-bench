"""Allow release checks to retain their replay archives."""

# Read the optional evidence destination from the test environment.
import os
# Use the same path type for temporary and retained evidence.
from pathlib import Path

# Provide one fixture shared by the baseline and selected controls.
import pytest


# Expose the evidence destination without changing regular test isolation.
@pytest.fixture
def release_output(tmp_path: Path) -> Path:  # Resolve where a test should write its release archive.
    output = os.environ.get("UPI_RELEASE_OUTPUT")  # Check whether this run should retain the release evidence.
    return Path(output) if output else tmp_path  # Use pytest's temporary path for ordinary test runs.
