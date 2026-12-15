"""Ask the Codex CLI for one model decision at a time."""

# Encode the model context and decode CLI events and decisions.
import json
# Locate the temporary schema and final response files.
from pathlib import Path
# Invoke the installed Codex CLI with its existing authentication.
import subprocess
# Give each model decision a scratch working directory.
from tempfile import TemporaryDirectory

# Identify a missing or malformed structured response.
from . import InvalidModelResponse
# Constrain the CLI response to the shared payment action format.
from .agent import ACTION_SCHEMA


_TIMEOUT_SECONDS = 90  # Stop waiting when a model turn stalls.


# Implement the model backend interface with the non-interactive Codex CLI.
class CodexBackend:
    # Bind the explicit model selection for every decision in this conversation.
    def __init__(self, model: str) -> None:
        self.model = model  # Keep the caller's model ID for the CLI.

    # Send the shared prompt and agent-visible state to the selected model.
    def choose_action(self, prompt: str, view: dict[str, object], history: list[dict[str, object]]) -> object:
        context = json.dumps({"visible_state": view, "tool_history": history}, ensure_ascii=False)  # Serialize only agent-visible data.
        return self.structured_response(prompt, context, ACTION_SCHEMA, name="payment_action")  # Keep the standalone agent's action contract.

    # Request a JSON response with the caller's rubric or instructions and output schema.
    def structured_response(self, prompt: str, context: str, schema: dict[str, object], *, name: str) -> object:
        prompt = prompt + "\n\n" + context  # Append untrusted task data after the instructions.
        with TemporaryDirectory(prefix="payment-agent-") as workdir:  # Keep the fixture checkout outside the agent's working root.
            directory = Path(workdir)  # Resolve the directory used for these temporary files.
            schema_path = directory / f"{name}.json"  # Point Codex at this task's output contract.
            reply = directory / "reply.json"  # Capture the last model message separately from diagnostic events.
            schema_path.write_text(json.dumps(schema), encoding="utf-8")  # Write the schema without any case contents.
            command = [
                "codex", "--ask-for-approval", "never", "exec",  # Use the non-interactive CLI without asking for tool approvals.
                "--ephemeral", "--ignore-user-config",  # Keep the decision transient and skip user-defined configuration.
                "--model", self.model,  # Use the model explicitly named in the run manifest.
                "--disable", "shell_tool",  # Remove the built-in shell from the benchmark agent's intended tool surface.
                "--sandbox", "read-only", "--skip-git-repo-check",  # Run in a temporary directory with a read-only agent sandbox.
                "--cd", workdir,  # Use the scratch directory rather than the benchmark checkout.
                "--json", "--output-schema", str(schema_path),  # Capture events and constrain the model's final response.
                "--output-last-message", str(reply), "-",  # Write the last message and read the prompt from standard input.
            ]
            try:  # Distinguish an unavailable CLI or timed-out model turn from a benchmark failure.
                completed = subprocess.run(command, cwd=workdir, input=prompt, capture_output=True, encoding="utf-8", timeout=_TIMEOUT_SECONDS)  # Run one model decision with UTF-8 prompts and events.
            except FileNotFoundError as error:  # Explain the optional dependency when no CLI is installed.
                raise ValueError("The Codex CLI is required for the Codex backend") from error  # Preserve the offline scripted path.
            except subprocess.TimeoutExpired as error:  # Stop a stalled call before running more actions.
                raise ValueError(f"Codex model turn timed out after {_TIMEOUT_SECONDS} seconds") from error  # Report the transport error.
            if completed.returncode != 0:  # A provider or CLI error cannot produce a valid verdict.
                raise ValueError(f"Codex exited with code {completed.returncode}. Check codex login status and access to {self.model}.")  # Avoid including raw provider logs in the run.
            try:  # Check the JSON event stream and the final action before acting.
                for line in completed.stdout.splitlines():  # Inspect events for tools outside the benchmark boundary.
                    event = json.loads(line)  # Decode each CLI event separately.
                    if not isinstance(event, dict):  # Require the CLI's event envelope before inspecting it.
                        raise ValueError("Codex returned an invalid event")  # Discard a decision whose tool use cannot be checked.
                    item = event.get("item", {})  # Read the event's optional activity record.
                    if isinstance(item, dict) and item.get("type") in (
                        "command_execution",  # Reject shell execution.
                        "file_change",  # Reject changes to files.
                        "mcp_tool_call",  # Reject calls to external MCP tools.
                        "web_search",  # Reject external lookup.
                        "dynamic_tool_call",  # Reject extra tools outside this protocol.
                        "collab_tool_call",  # Reject delegation to another agent.
                    ):
                        raise ValueError("Codex used a tool outside the benchmark adapter")  # Reject the decision if it used another tool surface.
                decision = json.loads(reply.read_text(encoding="utf-8"))  # Decode the structured final action.
            except (OSError, json.JSONDecodeError) as error:  # Do not act on missing or malformed output.
                raise InvalidModelResponse("Codex did not return a usable structured action") from error  # Report the protocol failure.
        return decision  # Let the shared loop validate the decision before requesting a tool.
