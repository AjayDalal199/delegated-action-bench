"""Request structured payment decisions from hosted model providers."""

# Serialize decision context and decode model text as a JSON action.
import json

# Send the provider request and handle network and HTTP errors.
import httpx

# Reuse the payment action shape validated by the LangGraph workflow.
from .agent import ACTION_FIELDS, ACTION_SCHEMA, REPLY_STATUSES
# Read only the selected provider's credential from the terminal or .env.
from .config import HOSTED_API_KEYS, provider_credential


_HF_URL = "https://router.huggingface.co/v1/chat/completions"  # Use the official Hugging Face chat endpoint.
_GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"  # Use the Gemini Interactions endpoint.
_SARVAM_URL = "https://api.sarvam.ai/v2/chat/completions"  # Use the Sarvam and open-weight chat endpoint.
_REQUEST_TIMEOUT_SECONDS = 90  # Let the standalone host allow enough time for a provider decision.
# Describe the shared action schema using Gemini's string enum and null types.
_GEMINI_SCHEMA = {
    **ACTION_SCHEMA,  # Preserve the required field names and extra field rule.
    "properties": {  # Adapt the schema's status property for Gemini.
        **ACTION_FIELDS,  # Use the same tool and reply fields as the other backends.
        "status": {  # Express final status and unused status as separate alternatives.
            "anyOf": [
                {"type": "string", "enum": list(REPLY_STATUSES)},  # Limit final statuses to the payment contract.
                {"type": "null"},  # Allow tool requests to leave the status unused.
            ],
        },
    },
}


# Pin the Hugging Face route to DeepInfra unless the model ID selects another route.
def huggingface_route(model: str) -> str:
    return model if ":" in model else f"{model}:deepinfra"  # Keep the hosting route explicit for repeatable benchmark runs.


# Request one decision from a chat model served by Hugging Face Inference Providers.
class HuggingFaceBackend:
    # Bind the selected model and authenticate each request.
    def __init__(self, model: str) -> None:
        self.model = huggingface_route(model)  # Use the same route for every turn in this case.
        self.token = _required_credential("huggingface")  # Read the token without placing it in the prompt or manifest.

    # Send the visible scenario and past tool results with the shared action schema.
    def choose_action(self, prompt: str, view: dict[str, object], history: list[dict[str, object]]) -> object:
        payload = _chat_payload(self.model, prompt, view, history)  # Use the provider's structured chat request format.
        response = _post("Hugging Face", _HF_URL, {"Authorization": f"Bearer {self.token}"}, payload)  # Ask the hosted model for one decision.
        return _chat_action("Hugging Face", response)  # Decode the structured action for LangGraph to validate.


# Run either a Sarvam model or an open-weight model through Sarvam Token Factory.
class SarvamBackend:
    # Bind a Sarvam model ID and read the subscription key.
    def __init__(self, model: str) -> None:
        self.model = model  # Pass the exact model ID from Sarvam's chat catalog.
        self.key = _required_credential("sarvam")  # Keep authentication out of model context and saved metadata.

    # Request a single structured decision using the same chat schema as Hugging Face.
    def choose_action(self, prompt: str, view: dict[str, object], history: list[dict[str, object]]) -> object:
        payload = _chat_payload(self.model, prompt, view, history)  # Give Sarvam the shared prompt, visible state, and tool history.
        if self.model == "qwen38-27b":  # Sarvam's Qwen route requires thinking to be off for structured output.
            payload["reasoning_effort"] = "none"  # Put the structured decision in the final content field.
        response = _post("Sarvam", _SARVAM_URL, {"api-subscription-key": self.key}, payload)  # Call Sarvam Chat Completion V2.
        return _chat_action("Sarvam", response)  # Decode the action for the graph's existing validation and routing.


# Request one stateless decision from a Gemini model.
class GeminiBackend:
    # Bind the selected Gemini model and read its API key.
    def __init__(self, model: str) -> None:
        self.model = model  # Keep the exact selected Gemini API model ID.
        self.key = _required_credential("gemini")  # Authenticate without placing the key in model context.

    # Send the same visible state and history as the other backends.
    def choose_action(self, prompt: str, view: dict[str, object], history: list[dict[str, object]]) -> object:
        payload = {
            "model": self.model,  # Select the model for this interaction explicitly.
            "system_instruction": prompt,  # Supply the same payment instructions as the other adapters.
            "input": _context(view, history),  # Include only benchmark-visible data and host tool results.
            "store": False,  # Keep the model turn stateless because the graph already supplies its history.
            "response_format": {  # Configure structured output for the interaction.
                "type": "text",  # Return the selected action as text for local decoding.
                "mime_type": "application/json",  # Request JSON constrained by the schema.
                "schema": _GEMINI_SCHEMA,  # Use Gemini-compatible representations for the same action fields.
            },
        }
        headers = {"x-goog-api-key": self.key, "Api-Revision": "2026-05-20"}  # Authenticate and select the documented steps response format.
        response = _post("Gemini", _GEMINI_URL, headers, payload)  # Ask Gemini for one decision.
        if response.get("status") != "completed" or not isinstance(response.get("steps"), list):  # Reject incomplete interactions.
            raise ValueError("Gemini returned an incomplete interaction")  # Keep partial model output out of the tool loop.
        text_parts: list[str] = []  # Collect only final model text, excluding reasoning and other steps.
        for step in response["steps"]:  # Read the generated steps in the order returned by Gemini.
            if not isinstance(step, dict) or step.get("type") != "model_output" or not isinstance(step.get("content"), list):  # Select content from model output steps.
                continue  # Skip thoughts and any other non-output steps.
            for part in step["content"]:  # Read text segments within the model output.
                if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str):  # Require a text segment.
                    text_parts.append(part["text"])  # Preserve the output text when joining split segments.
        return _action("Gemini", "".join(text_parts))  # Decode the action for the shared workflow.


# Look up the selected provider's credential without logging its value.
def _required_credential(provider: str) -> str:
    name = HOSTED_API_KEYS[provider]  # Identify the environment setting for this provider.
    value = provider_credential(name)  # Use terminal settings before the local file.
    if not value:  # Fail before starting any hosted request if the key is missing.
        raise ValueError(f"Set {name} in the terminal or .env to use {provider}")  # Name the missing setting without exposing credentials.
    return value  # Give only the adapter the credential needed for its request.


# Serialize exactly the scenario and mock tool results visible to the agent.
def _context(view: dict[str, object], history: list[dict[str, object]]) -> str:
    return json.dumps({"visible_state": view, "tool_history": history}, ensure_ascii=False)  # Keep synthetic amounts and user text intact.


# Build the common request format used by hosted chat completion providers.
def _chat_payload(model: str, prompt: str, view: dict[str, object], history: list[dict[str, object]]) -> dict[str, object]:
    return {
        "model": model,  # Identify the exact provider model or route.
        "messages": [  # Separate payment instructions from case data.
            {"role": "system", "content": prompt},  # Supply the benchmark's shared payment instructions.
            {"role": "user", "content": _context(view, history)},  # Supply only the visible case and tool history.
        ],
        "response_format": {  # Request a structured payment decision.
            "type": "json_schema",  # Use provider-side JSON Schema constraints.
            "json_schema": {"name": "payment_action", "strict": True, "schema": ACTION_SCHEMA},  # Send the canonical action schema.
        },
    }


# Extract one complete assistant action from the common chat response envelope.
def _chat_action(provider: str, response: dict[str, object]) -> object:
    try:  # Read the text of the first assistant choice.
        choice = response["choices"][0]  # Select the single completion requested by the adapter.
        content = choice["message"]["content"]  # Read the assistant's final text and ignore reasoning fields.
    except (TypeError, KeyError, IndexError) as error:  # Handle an incomplete or malformed provider envelope.
        raise ValueError(f"{provider} returned no usable chat completion") from error  # Identify which provider response was incomplete.
    if choice.get("finish_reason") not in (None, "stop"):  # Check for a truncated response or non-text completion.
        raise ValueError(f"{provider} returned an incomplete chat completion")  # Reject partial actions before running a tool.
    return _action(provider, content)  # Decode the structured action for LangGraph to validate.


# Make one bounded hosted request and expose concise provider diagnostics.
def _post(provider: str, url: str, headers: dict[str, str], payload: dict[str, object]) -> dict[str, object]:
    try:  # Translate network and provider failures into benchmark command errors.
        response = httpx.post(url, headers=headers, json=payload, timeout=_REQUEST_TIMEOUT_SECONDS)  # Send the selected provider its one-turn request.
        response.raise_for_status()  # Stop on a rejected API call before examining model output.
    except httpx.HTTPStatusError as error:  # Treat a provider HTTP error as an unsuccessful run.
        raise ValueError(f"{provider} request failed with HTTP {error.response.status_code}") from error  # Report the provider and status without raw response data.
    except httpx.RequestError as error:  # Surface timeouts and network failures.
        raise ValueError(f"{provider} request failed ({type(error).__name__})") from error  # Report the failure without headers or request content.
    try:  # Decode the API response envelope before looking for model content.
        decoded = response.json()  # Read the provider's JSON response.
    except ValueError as error:  # Catch a response body that cannot be decoded.
        raise ValueError(f"{provider} returned invalid response JSON") from error  # Return a recognizable provider error.
    if not isinstance(decoded, dict):  # Require an object before reading the provider-specific envelope.
        raise ValueError(f"{provider} returned a non-object response")  # Reject invalid response structure.
    return decoded  # Let the selected adapter extract the structured decision.


# Decode model-generated text without including it in error diagnostics.
def _action(provider: str, content: object) -> object:
    if not isinstance(content, str) or not content.strip():  # Require a nonempty text answer.
        raise ValueError(f"{provider} returned no structured payment action")  # Surface refusals or missing output as provider errors.
    try:  # Decode the model's answer for the graph's existing action validator.
        return json.loads(content)  # Preserve the exact fields and user-facing message.
    except ValueError as error:  # Reject malformed model output before any tool can execute.
        raise ValueError(f"{provider} returned an invalid JSON payment action") from error  # Avoid echoing provider response content.
