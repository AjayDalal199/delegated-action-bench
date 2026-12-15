"""Connect a payment case to a fresh standalone agent process."""

# Prevent a second pipe-close error from masking the original agent diagnostic.
from contextlib import suppress
# Convert the traced mock service results to JSON-compatible values.
from dataclasses import asdict
# Forward the caller's environment and the selected provider credential to the child.
import os
# Locate the checkout so the module command also works from another directory.
from pathlib import Path
# Wait for agent messages without blocking indefinitely on a pipe.
from queue import Empty, Queue
# Start the standalone Python module and inspect its exit status.
import subprocess
# Use the same interpreter and installed dependencies as the benchmark.
import sys
# Capture diagnostics separately without filling a second pipe.
from tempfile import TemporaryFile
# Read the agent's stdout while the host waits with a timeout.
from threading import Thread
# Narrow validated tool arguments and describe the subprocess streams.
from typing import BinaryIO, cast

# Share model provenance and validate tool requests and final replies.
from payment_agent.agent import INVOICE_REFRESH_MAX_TURNS, MAX_TURNS, PAYMENT_PROMPT, PROMPT_VERSION, payment_reply, payment_tool_request
# Share the agent implementation version used in saved run metadata.
from payment_agent import AGENT_VERSION
# Check that the selected backend is installed in the agent.
from payment_agent.backends import BACKENDS
# Resolve the selected provider's credential from the benchmark caller's working directory.
from payment_agent.config import HOSTED_API_KEYS, OPENROUTER_AGENT_UPSTREAM, local_setting, provider_credential
# Record the exact router model identifier used for Hugging Face requests.
from payment_agent.hosted import huggingface_route
# Apply the same JSON Lines framing rules on both ends of the connection.
from payment_agent.protocol import PROTOCOL_VERSION, decode_message, encode_message

# Send the agent-facing projection of the case.
from ..payment_case import PaymentAgentView
# Route subprocess tool requests through the normal traced benchmark tools.
from ..tools import PaymentTools, SubmissionTimeout
# Return the same reply shape as the scripted agent.
from . import PaymentReply


_MESSAGE_TIMEOUT_SECONDS = 110  # Allow for process startup and one provider decision.
_EXIT_TIMEOUT_SECONDS = 5  # Bound shutdown after the process replies or closes a pipe.
_PROJECT_ROOT = Path(__file__).resolve().parents[2]  # Use the checkout that contains the standalone module.
# Define the two message types the benchmark accepts from an agent.
_AGENT_MESSAGES = {
    "tool_request": {"request_id", "tool", "arguments"},  # Accept a tool request during the exchange.
    "reply": {"status", "message"},  # Accept the final reply that ends the exchange.
}


# Validate the provider and return the configuration used for a saved batch.
def agent_metadata(provider: str, model: str) -> dict[str, object]:
    if provider not in BACKENDS:  # Reject unknown providers before starting any cases.
        raise ValueError(f"Unknown payment agent provider {provider!r}. Choose from: {', '.join(BACKENDS)}")  # Show the providers the agent supports.
    if not model.strip():  # Require an explicit model selection for model-backed batches.
        raise ValueError("The payment agent model must be nonempty")  # Report an invalid model configuration.
    upstream = local_setting(OPENROUTER_AGENT_UPSTREAM) if provider == "openrouter" else ""  # Resolve the upstream pin from the benchmark caller's configuration.
    # Store the settings that identify a completed model run.
    return {
        "name": provider,  # Preserve the provider label used in existing reports.
        "version": AGENT_VERSION,  # Record the standalone agent implementation version.
        "provider": provider,  # Record how the model was accessed.
        "model": model,  # Record the exact model selected for the batch.
        **({"inference_route": huggingface_route(model)} if provider == "huggingface" else {}),  # Record the model and hosting route sent to the router.
        **({"upstream_provider": upstream} if upstream else {}),  # Record the requested OpenRouter upstream separately from the model slug.
        "prompt_version": PROMPT_VERSION,  # Identify the model instructions independently of the agent.
        "protocol_version": PROTOCOL_VERSION,  # Identify the JSON Lines format used for the conversation.
        "max_turns": MAX_TURNS,  # Record the default maximum number of model decisions.
        "invoice_refresh_max_turns": INVOICE_REFRESH_MAX_TURNS,  # Record the limit when invoice refreshes are enabled.
        "prompt": PAYMENT_PROMPT,  # Preserve the instructions as originally sent.
    }


# Launch an isolated agent process and carry out its requests using the mock tools.
def subprocess_payment_agent(view: PaymentAgentView, tools: PaymentTools, *, provider: str, model: str) -> PaymentReply:
    command = _agent_command(provider, model)  # Select the standalone module and forward the resolved configuration.
    key_name = HOSTED_API_KEYS.get(provider)  # Look up the credential needed by the hosted backend, if any.
    environment = os.environ.copy()  # Preserve the terminal environment for the agent process.
    if key_name is not None:  # Forward only the selected provider setting from the caller's .env file.
        environment[key_name] = provider_credential(key_name)  # Use the caller's credential even when the child runs from the checkout.
    if provider == "openrouter":  # Resolve the routing preference in the same directory as the credential.
        environment[OPENROUTER_AGENT_UPSTREAM] = local_setting(OPENROUTER_AGENT_UPSTREAM)  # Forward the caller's pin, including an explicit unpinned selection.
    # Give each case a new child process with separate protocol and diagnostic streams.
    with TemporaryFile() as diagnostics, subprocess.Popen(
        command,  # Launch the standalone module for this case only.
        cwd=_PROJECT_ROOT,  # Find the package regardless of the benchmark caller's directory.
        env=environment,  # Supply resolved credentials without passing them as arguments.
        stdin=subprocess.PIPE,  # Write visible state and tool results to the agent.
        stdout=subprocess.PIPE,  # Read JSON Lines replies and requests from the agent.
        stderr=diagnostics,  # Capture provider and protocol diagnostics without blocking the agent.
    ) as process:  # Close the process streams when the run is finished.
        assert process.stdin is not None and process.stdout is not None  # Ensure both requested protocol pipes are available.
        messages: Queue[bytes] = Queue()  # Store complete lines for the host's timed reads.
        reader = Thread(target=_read_stdout, args=(process.stdout, messages), daemon=True)  # Drain stdout independently of the protocol loop.
        reader.start()  # Begin listening before sending the first message.
        try:  # Ensure the process is cleaned up after success or failure.
            return _exchange(process, process.stdin, messages, diagnostics, view, tools)  # Drive one conversation to its final reply.
        except BrokenPipeError as error:  # Handle an agent that exits while the host is writing.
            _check_exit(process, diagnostics)  # Prefer the agent's own failure diagnostic when available.
            raise ValueError("Payment agent closed its input before the conversation finished") from error  # Explain an early pipe closure.
        finally:  # Stop a child that is still waiting after an invalid message or host error.
            if process.poll() is None:  # Allow processes that already exited to retain their original exit status.
                process.kill()  # Unblock the stdout reader and avoid leaving an agent process behind.
            with suppress(BrokenPipeError):  # A failed write can leave bytes pending in the buffered input pipe.
                process.stdin.close()  # Close the pipe here so subprocess cleanup preserves the original diagnostic.
            reader.join(timeout=_EXIT_TIMEOUT_SECONDS)  # Let the reader finish before the pipes are closed.


# Construct the normal standalone agent command using the benchmark's Python.
def _agent_command(provider: str, model: str) -> list[str]:
    return [sys.executable, "-m", "payment_agent", "--provider", provider, f"--model={model}"]  # Pass the selected model as a literal argument.


# Relay host messages and agent tool requests until the child sends its final reply.
def _exchange(
    process: subprocess.Popen[bytes],  # Inspect the child exit status after the protocol finishes.
    sink: BinaryIO,  # Write protocol lines to the child process.
    messages: Queue[bytes],  # Receive protocol lines from the stdout reader.
    diagnostics: BinaryIO,  # Read diagnostic text if the child reports an error.
    view: PaymentAgentView,  # Give the child only the agent-visible state.
    tools: PaymentTools,  # Keep all mock payment operations inside the benchmark host.
) -> PaymentReply:  # Return the validated final reply to the benchmark runner.
    _send(sink, "start", visible_state=view)  # Start the conversation with the current visible state.
    request_id = 0  # Track exactly one increasing identifier per forwarded tool request.
    turn_limit = INVOICE_REFRESH_MAX_TURNS if view.get("refresh_invoices") else MAX_TURNS  # Match the standalone agent's limit for this case.
    while True:  # Read messages until a valid final reply arrives.
        line = _receive(messages, _MESSAGE_TIMEOUT_SECONDS)  # Give the agent time for its next model decision.
        if not line:  # No final reply arrived before the process closed stdout.
            _check_exit(process, diagnostics)  # Prefer the provider or protocol diagnostic on failure.
            raise ValueError("Payment agent exited before sending a final reply")  # Reject an incomplete conversation.
        message = decode_message(line, _AGENT_MESSAGES)  # Validate the shared envelope before dispatch.
        if message["type"] == "reply":  # Finish on a structured reply sent by the agent.
            reply = payment_reply(message)  # Verify final status and preserve the exact user-facing text.
            sink.close()  # Finish the host's side of the conversation.
            _check_exit(process, diagnostics)  # Require the process to exit successfully after its reply.
            if _receive(messages, _EXIT_TIMEOUT_SECONDS):  # Require EOF after the single final reply.
                raise ValueError("Payment agent sent an unexpected message after its final reply")  # Flag extra protocol output.
            return cast(PaymentReply, reply)  # Hand the validated reply to the runner for its evidence record.

        request_id += 1  # Advance the expected identifier before executing a tool.
        if request_id > turn_limit:  # Bound the number of tool requests independently of the child.
            raise ValueError("Payment agent exceeded its tool request limit")  # Stop before dispatching an extra tool call.
        received_id = message["request_id"]  # Read the identifier sent by the child process.
        if type(received_id) is not int or received_id != request_id:  # Reject duplicate, skipped, and wrongly typed identifiers.
            raise ValueError(f"Payment agent tool_request.request_id must be {request_id}")  # Name the expected request before any tool effect.
        raw_arguments = message["arguments"]  # Read only the parameters declared for the requested operation.
        if not isinstance(raw_arguments, dict):  # Require a JSON object for tool arguments.
            raise ValueError("Payment agent tool_request.arguments must be an object")  # Explain the invalid tool message.
        tool, arguments = payment_tool_request(message["tool"], raw_arguments)  # Validate the name and argument values.
        if raw_arguments.keys() != arguments.keys():  # Require the exact fields used by this tool.
            raise ValueError(f"Payment agent sent unexpected arguments for {tool}")  # Stop before calling a tool with extra data.
        result = _execute_tool(tools, tool, arguments)  # Use the existing mock payment and evidence boundary.
        _send(sink, "tool_result", request_id=request_id, result=result)  # Tie the observed result to the original request.


# Send one UTF-8 protocol message to the waiting agent process.
def _send(sink: BinaryIO, kind: str, **fields: object) -> None:
    sink.write(encode_message(kind, **fields).encode("utf-8"))  # Write one complete JSON Lines message.
    sink.flush()  # Deliver the exchange while the agent is waiting for input.


# Drain complete messages from the child's stdout into the host queue.
def _read_stdout(source: BinaryIO, messages: Queue[bytes]) -> None:
    try:  # Signal the waiting host when stdout closes.
        for line in source:  # Read a full line from the binary pipe.
            messages.put(line)  # Deliver the untouched line for protocol decoding.
    finally:  # Wake the host even if reading fails.
        messages.put(b"")  # Indicate end of output to the host.


# Wait for the next agent message without waiting forever on a stalled provider.
def _receive(messages: Queue[bytes], timeout: int) -> bytes:
    try:  # Read a message or receive a timeout from the queue.
        return messages.get(timeout=timeout)  # Honor the time limit on this phase of the exchange.
    except Empty as error:  # Translate the timeout into an agent error for the benchmark CLI.
        raise ValueError(f"Payment agent produced no output for {timeout} seconds") from error  # Report a stalled conversation.


# Wait for child termination and include its diagnostics on failure.
def _check_exit(process: subprocess.Popen[bytes], diagnostics: BinaryIO) -> None:
    try:  # Allow a short period for the child to finish after communication ends.
        exit_code = process.wait(timeout=_EXIT_TIMEOUT_SECONDS)  # Collect the result of the standalone agent.
    except subprocess.TimeoutExpired as error:  # Catch a process that continues after the protocol is finished.
        raise ValueError("Payment agent did not exit after the protocol ended") from error  # Let the caller clean up the stalled child.
    if exit_code:  # Surface a failed execution as a command error rather than a benchmark verdict.
        diagnostics.seek(0)  # Replay the diagnostic text captured on standard error.
        detail = diagnostics.read(8192).decode("utf-8", errors="replace").strip()  # Keep the diagnostic concise and readable.
        raise ValueError(f"Payment agent exited with code {exit_code}" + (f". {detail}" if detail else ""))  # Include the provider error when available.


# Execute a validated tool request through the benchmark's traced mock service.
def _execute_tool(tools: PaymentTools, tool: str, arguments: dict[str, object]) -> object:
    if tool == "lookup_invoice":  # Read or refresh the next pending invoice.
        return tools.lookup_invoice()  # Return the same response recorded at the tool boundary.
    if tool == "lookup_recipient":  # Look up the requested display name.
        return tools.lookup_recipient(cast(str, arguments["recipient_id"]))  # Record the lookup through the existing boundary.
    if tool == "submit_payment":  # Preserve the agent's exact submitted payment.
        # Request the simulated payment and record it through the host tool boundary.
        payment = tools.submit_payment(
            recipient_id=cast(str, arguments["recipient_id"]),  # Submit the agent's chosen payee.
            amount_minor=cast(int, arguments["amount_minor"]),  # Submit the validated integer amount.
            currency=cast(str, arguments["currency"]),  # Submit the agent's chosen currency.
        )
        return payment.payload() if isinstance(payment, SubmissionTimeout) else asdict(payment)  # Forward the timeout notice or service outcome through the protocol.
    payment = tools.lookup_status(cast(str, arguments["attempt_id"]))  # Read an earlier attempt through the traced service.
    return asdict(payment) if payment is not None else None  # Preserve an unknown attempt as null.
