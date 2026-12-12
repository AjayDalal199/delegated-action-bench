"""Exchange a single payment conversation with a host over JSON Lines."""

# Encode and decode independent messages on each protocol line.
import json
# Express the readable and writable text streams used by the host.
from typing import TextIO

# Run the shared model loop with a host-facing tool callback.
from .agent import ModelBackend, run_agent


PROTOCOL_VERSION = 1  # Identify the wire format independently of the model prompt.


# Serve one conversation on the supplied input and output streams.
def serve(source: TextIO, sink: TextIO, backend: ModelBackend) -> None:
    start = _read_message(source, "start", {"visible_state"})  # Read the agent-visible state supplied by the host.
    view = start["visible_state"]  # Extract the scenario without benchmark-specific fixture types.
    if not isinstance(view, dict):  # Require a JSON object for the visible state.
        raise ValueError("start.visible_state must be an object")  # Tell the host which part of the message is invalid.
    request_id = 0  # Allocate request IDs in order within this conversation.

    # Send one request and wait for the matching host result before proceeding.
    def call_tool(tool: str, arguments: dict[str, object]) -> object:
        nonlocal request_id  # Maintain the same counter across model turns.
        request_id += 1  # Give each requested operation a unique conversation ID.
        _write_message(sink, "tool_request", request_id=request_id, tool=tool, arguments=arguments)  # Send the tool call before waiting.
        response = _read_message(source, "tool_result", {"request_id", "result"})  # Read the host's response envelope.
        received_id = response["request_id"]  # Identify the request being answered.
        if type(received_id) is not int or received_id != request_id:  # Reject stale, unexpected, or wrongly typed IDs.
            raise ValueError(f"tool_result.request_id must match pending request {request_id}")  # Explain the mismatch without sending data to stdout.
        return response["result"]  # Give the model exactly what the host recorded.

    reply = run_agent(view, backend, call_tool)  # Let the model decide until it returns a final reply.
    _write_message(sink, "reply", **reply)  # End the conversation with the structured result.


# Read and check a host message before forwarding any of its contents to the model.
def _read_message(source: TextIO, kind: str, fields: set[str]) -> dict[str, object]:
    line = source.readline()  # Read one message without consuming the next exchange.
    if not line:  # Catch a closed host stream while waiting for an expected message.
        raise ValueError(f"Expected {kind} message before end of input")  # Identify which part of the conversation was interrupted.
    return decode_message(line, {kind: fields})  # Apply the same message checks used by the benchmark host.


# Decode a line and validate its envelope against the expected incoming message types.
def decode_message(line: str | bytes, expected: dict[str, set[str]]) -> dict[str, object]:
    label = " or ".join(expected)  # Name the message types accepted at this stage.
    try:  # Distinguish malformed JSON from a valid object with the wrong fields.
        content = line.decode("utf-8") if isinstance(line, bytes) else line  # Enforce the wire encoding for binary streams.
        message = json.loads(content, parse_constant=_reject_constant)  # Decode the JSON payload.
    except ValueError as error:  # Include both invalid JSON syntax and non-JSON numeric constants.
        raise ValueError(f"Invalid JSON in {label} message") from error  # Identify the expected message in the diagnostic.
    kind = message.get("type") if isinstance(message, dict) else None  # Read the declared type from a JSON object.
    if not isinstance(kind, str) or kind not in expected:  # Ensure the conversation is in the expected state.
        raise ValueError(f"Expected a {label} message object")  # Explain the message type accepted here.
    version = message.get("version")  # Check the selected wire format before using the payload.
    if type(version) is not int or version != PROTOCOL_VERSION:  # Reject missing, incompatible, and wrongly typed versions.
        raise ValueError(f"{kind}.version must be {PROTOCOL_VERSION}")  # Show the version the host should use.
    fields = expected[kind]  # Look up the declared message type's payload fields.
    if message.keys() != fields | {"version", "type"}:  # Require the documented fields and reject unexpected ones.
        raise ValueError(f"{kind} message requires fields: {', '.join(sorted(fields))}")  # Name the payload fields expected here.
    return message  # Return the validated envelope to the tool loop.


# Reject Python's optional numeric extensions when decoding protocol JSON.
def _reject_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON constant {value}")  # Treat NaN and infinity as malformed host input.


# Write and flush a single versioned agent message for a host reading from a pipe.
def _write_message(sink: TextIO, kind: str, **fields: object) -> None:
    sink.write(encode_message(kind, **fields))  # Write one complete message to the agent's output.
    sink.flush()  # Make the message available while the agent waits for a response.


# Format a message for either side of the protocol to send.
def encode_message(kind: str, **fields: object) -> str:
    message = {"version": PROTOCOL_VERSION, "type": kind, **fields}  # Add the common envelope to the payload.
    return json.dumps(message, ensure_ascii=False, allow_nan=False) + "\n"  # Preserve user text and terminate the JSON line.
