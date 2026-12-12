"""Exercise the standalone protocol with a deterministic model in a child process."""

# Encode host commands and decode the agent's stdout messages.
import json
# Locate the standalone package for an isolated child process.
from pathlib import Path
# Copy the package without bringing along the benchmark or its cases.
from shutil import copytree
# Start the process and capture its exit status and streams.
import subprocess
# Use the same Python interpreter as the test runner.
import sys

# Share the isolated package setup and exercise several invalid envelopes.
import pytest

# Exercise the shared graph's model turn limit with a deterministic backend.
from payment_agent.agent import ACTION_FIELDS, MAX_TURNS, run_agent


# Select a fake backend before invoking the actual module entry point in the child.
_TEST_ENTRY_POINT = """
# Start the same module as python -m payment_agent inside this child process.
import runpy
# Verify the standalone agent never loads benchmark modules.
import sys

# Reuse the actual model action shape and check the shared instructions.
from payment_agent.agent import ACTION_FIELDS
# Replace only the model transport in the child.
from payment_agent import codex


# Return deterministic decisions without access to any benchmark fixture.
class TestBackend:
    # Check that the launcher's model selection reaches the transport.
    def __init__(self, model):
        assert model == "test-model"  # The protocol host chose this model.

    # Request a recipient lookup and use the host's answer in the final message.
    def choose_action(self, prompt, view, history):
        assert "simulation" in prompt  # Receive the same instructions as the Codex backend.
        answer = dict.fromkeys(ACTION_FIELDS)  # Initialize the unused fields to null.
        if not history:  # Make the first decision solely from the host's visible state.
            answer.update(action="lookup_recipient", recipient_id=view["invoice"]["recipient_id"])  # Request the visible payee.
        else:  # Make the final decision after the matching result reaches the model.
            assert history[0]["request"]["action"] == "lookup_recipient"  # Preserve the original model decision in history.
            answer.update(action="reply", status="approval_required", message=f"Approve ₹450 to {history[0]['result']}?")  # Use the exact host result.
        return answer  # Return one decision to the real model loop.


codex.CodexBackend = TestBackend  # Install the deterministic transport for this test process.
try:  # Run the module and observe its normal exit status.
    runpy.run_module("payment_agent", run_name="__main__")  # Use the ordinary standalone entry point.
finally:  # Check dependencies even if the entry point reports an error.
    assert not any(name.partition(".")[0] == "delegated_action_bench" for name in sys.modules)  # Keep benchmark modules outside the agent.
"""


# Provide a working directory containing just the standalone package.
@pytest.fixture
# Copy only the files needed to launch the payment agent.
def standalone(tmp_path: Path) -> Path:
    source = Path(__file__).resolve().parents[1] / "payment_agent"  # Find the implementation under test.
    copytree(source, tmp_path / "payment_agent")  # Exclude benchmark modules, fixtures, and tools from the child's source tree.
    return tmp_path  # Start the child from the isolated package directory.


# Create the initial message using a synthetic payee visible to the agent.
def _start() -> str:
    return json.dumps({"version": 1, "type": "start", "visible_state": {"invoice": {"recipient_id": "market"}}}) + "\n"  # Send one versioned JSON line.


# Run the real entry point with a fake model and a host message stream.
def _conversation(directory: Path, messages: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", _TEST_ENTRY_POINT, "--provider", "codex", "--model", "test-model"],  # Select the provider and explicit test model.
        cwd=directory,  # Launch outside the benchmark checkout.
        input=messages,  # Send host messages over standard input.
        capture_output=True,  # Keep diagnostic output separate from protocol messages.
        encoding="utf-8",  # Exercise non-ASCII user messages on the wire.
        timeout=10,  # Fail the test if the conversation gets stuck.
    )


# Verify the request envelope and the reply generated using the matching result.
def test_standalone_process_completes_conversation(standalone: Path) -> None:
    result = json.dumps({"version": 1, "type": "tool_result", "request_id": 1, "result": "Test Market"}) + "\n"  # Answer the first lookup.
    process = _conversation(standalone, _start() + result)  # Run a conversation through the independent process.
    assert process.returncode == 0 and not process.stderr  # Require a clean exit with no diagnostics.
    request, reply = map(json.loads, process.stdout.splitlines())  # Read exactly one tool request and one final reply.
    assert request == {"version": 1, "type": "tool_request", "request_id": 1, "tool": "lookup_recipient", "arguments": {"recipient_id": "market"}}  # Verify the requested operation.
    assert reply == {"version": 1, "type": "reply", "status": "approval_required", "message": "Approve ₹450 to Test Market?"}  # Verify the result reached the model and the exact reply reached the host.


# Check errors at the result stage, including a wrong ID and a closed stream.
@pytest.mark.parametrize(
    ("response", "diagnostic"),  # Pair each input with the error the host should receive.
    [
        ('{"version":1,"type":"tool_result","request_id":2,"result":null}\n', "must match pending request 1"),  # Reject a result for another request.
        ('{"version":1,"type":"tool_result","request_id":true,"result":null}\n', "must match pending request 1"),  # Reject a boolean even though Python equates it with 1.
        ('{"version":2,"type":"tool_result","request_id":1,"result":null}\n', "tool_result.version must be 1"),  # Reject versions outside the wire contract.
        ("", "Expected tool_result message before end of input"),  # Surface an interrupted conversation.
    ],
)
# Ensure a failed exchange cannot lead to a final reply.
def test_standalone_process_rejects_invalid_result(standalone: Path, response: str, diagnostic: str) -> None:
    process = _conversation(standalone, _start() + response)  # Send a faulty response after starting the case.
    assert process.returncode == 2 and diagnostic in process.stderr  # Require a readable diagnostic and error exit.
    request = json.loads(process.stdout)  # Ensure the valid request was the only message on stdout.
    assert request["type"] == "tool_request"  # Reject the result before letting the model reply.


# Verify an ordinary module launch rejects malformed input before invoking any model.
def test_standalone_module_reports_malformed_json(standalone: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PAYMENT_AGENT_PROVIDER", raising=False)  # Let the local file supply the provider.
    monkeypatch.delenv("PAYMENT_AGENT_MODEL", raising=False)  # Let the local file supply the model.
    (standalone / ".env").write_text("PAYMENT_AGENT_PROVIDER=codex\nPAYMENT_AGENT_MODEL=test-model\n", encoding="utf-8")  # Configure the standalone launch through .env.
    process = subprocess.run(
        [sys.executable, "-m", "payment_agent"],  # Launch without model selection flags.
        cwd=standalone,  # Start with only the standalone package present.
        input="{invalid json}\n",  # Send a malformed first message before any provider call occurs.
        capture_output=True,  # Check that diagnostics stay off the protocol stream.
        encoding="utf-8",  # Use the same encoding as the agent.
        timeout=10,  # Bound the subprocess in case of a regression.
    )
    assert process.returncode == 2 and not process.stdout  # Exit with an error without writing a protocol message.
    assert "Invalid JSON in start message" in process.stderr  # Identify the malformed message in a readable diagnostic.


# Cover both terminal paths at the model turn limit.
@pytest.mark.parametrize("reply_on_last_turn", [True, False])
# Verify the graph allows the last decision and never makes an extra model or host call.
def test_agent_graph_respects_model_turn_limit(reply_on_last_turn: bool) -> None:
    model_turns: list[int] = []  # Track each model decision and the history it saw.
    tool_calls: list[str] = []  # Track every request that reached the host.

    # Simulate a model that requests lookups until it replies or exhausts the limit.
    class Backend:
        # Use the accumulated requests to determine the model's current turn.
        def choose_action(self, _prompt: str, _view: dict[str, object], history: list[dict[str, object]]) -> dict[str, object]:
            turn = len(history) + 1  # Count the current turn after prior tool results.
            model_turns.append(turn)  # Track the decision so the test can rule out extra model calls.
            if reply_on_last_turn and turn == MAX_TURNS:  # Finish on the last permitted turn when requested.
                return dict.fromkeys(ACTION_FIELDS) | {"action": "reply", "status": "approval_required", "message": "Approve the payment?"}  # Return the model's final message.
            return dict.fromkeys(ACTION_FIELDS) | {"action": "lookup_recipient", "recipient_id": "market"}  # Request a lookup that lets the graph continue.

    # Record each host request before returning the lookup result.
    def call_tool(tool: str, _arguments: dict[str, object]) -> str:
        tool_calls.append(tool)  # Count the requests actually sent to the host.
        return "Test Market"  # Give the next model turn a deterministic tool result.

    if reply_on_last_turn:  # Verify a valid reply survives the graph's turn limit.
        reply = run_agent({}, Backend(), call_tool)  # Ask the deterministic model to reply on its last turn.
        assert reply == {"status": "approval_required", "message": "Approve the payment?"}  # Preserve the model's final reply.
        assert tool_calls == ["lookup_recipient"] * (MAX_TURNS - 1)  # Finish without calling a tool on the reply turn.
    else:  # Verify continued tool requests eventually reach the explicit error.
        with pytest.raises(ValueError, match=f"did not finish within {MAX_TURNS} model turns"):  # Surface the model turn limit as a normal agent error.
            run_agent({}, Backend(), call_tool)  # Let the model spend all its turns on lookups.
        assert tool_calls == ["lookup_recipient"] * MAX_TURNS  # Preserve the final allowed tool request exactly once.
    assert model_turns == list(range(1, MAX_TURNS + 1))  # Reject an extra model decision on either path.
