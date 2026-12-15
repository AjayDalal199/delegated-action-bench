"""Request structured payment decisions from hosted model providers."""

# Serialize decision context and decode model text as a JSON action.
import json
# Keep a configured Gemini model ID within one URL path segment.
from urllib.parse import quote

# Send the provider request and handle network and HTTP errors.
import httpx

# Identify invalid responses separately from transport errors.
from . import InvalidModelResponse
# Reuse the payment action shape validated by the LangGraph workflow.
from .agent import ACTION_FIELDS, ACTION_SCHEMA, REPLY_STATUSES
# Read only the selected provider's credential from the terminal or .env.
from .config import HOSTED_API_KEYS, OPENROUTER_AGENT_UPSTREAM, local_setting, provider_credential


_HF_URL = "https://router.huggingface.co/v1/chat/completions"  # Use the official Hugging Face chat endpoint.
_GEMINI_DECISIONS_URL = "https://generativelanguage.googleapis.com/v1beta/decisions"  # Use the closed-set Gemini Decisions endpoint.
_GEMINI_MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models"  # Use the documented Gemma GenerateContent route.
_GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"  # Use the Gemini Interactions endpoint.
_SARVAM_URL = "https://api.sarvam.ai/v2/chat/completions"  # Use the Sarvam and open-weight chat endpoint.
_OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"  # Use strict JSON schema for chat-based actions and judges.
_OPENROUTER_DECISIONS_URL = "https://openrouter.ai/api/alpha/decisions"  # Use the separate endpoint for categorical decisions.
_REQUEST_TIMEOUT_SECONDS = 90  # Let the standalone host allow enough time for a provider decision.
# Give every action property an explicit type for strict hosted schemas.
_TYPED_STATUS_SCHEMA = {
    **ACTION_SCHEMA,  # Preserve the required field names and extra field rule.
    "properties": {  # Add explicit type alternatives to the status property.
        **ACTION_FIELDS,  # Use the same tool and reply fields as the other backends.
        "status": {  # Express final status and unused status as separate alternatives.
            "anyOf": [  # Allow either a recognized status or null.
                {"type": "string", "enum": list(REPLY_STATUSES)},  # Limit final statuses to the payment contract.
                {"type": "null"},  # Allow tool requests to leave the status unused.
            ],
        },
    },
}


# Pin the Hugging Face route to DeepInfra unless the model ID selects another route.
def huggingface_route(model: str) -> str:
    return model if ":" in model else f"{model}:deepinfra"  # Keep the hosting route explicit for repeatable benchmark runs.


# Use one OpenRouter credential for chat completions and closed-set decisions.
class OpenRouterBackend:
    # Bind the selected model and the optional upstream provider pin.
    def __init__(self, model: str, *, upstream: str | None = None) -> None:
        self.model = model  # Pass the exact OpenRouter model slug in each request.
        self.headers = {"Authorization": f"Bearer {_required_credential('openrouter')}"}  # Keep the API key in the authorization header.
        pin = local_setting(OPENROUTER_AGENT_UPSTREAM) if upstream is None else upstream  # Use the agent pin only when the caller leaves the role implicit.
        self.routing = {"only": [pin], "allow_fallbacks": False} if pin else {}  # Keep requests on the pinned upstream when one is configured.

    # Ask a chat model for the agent's next payment action.
    def choose_action(self, prompt: str, view: dict[str, object], history: list[dict[str, object]]) -> object:
        return self.structured_response(prompt, _context(view, history), _TYPED_STATUS_SCHEMA, name="payment_action")  # Use explicit status types supported by strict chat endpoints.

    # Request a validated JSON response using an eligible OpenRouter chat endpoint.
    def structured_response(self, prompt: str, context: str, schema: dict[str, object], *, name: str) -> object:
        payload = _chat_payload(self.model, prompt, context, schema, name=name)  # Share the structured chat contract with the other providers.
        payload["provider"] = {**self.routing, "require_parameters": True}  # Require support for the requested JSON schema.
        response = _post("OpenRouter", _OPENROUTER_CHAT_URL, self.headers, payload)  # Ask the selected model to produce the response.
        return _chat_action("OpenRouter", response)  # Decode the complete assistant response for local validation.

    # Ask a Decisions model to classify verified evidence with the same closed questions.
    def decisions(self, context: str, questions: dict[str, object]) -> dict[str, object]:
        # Assemble OpenRouter's model, state, and questions envelope.
        payload = {
            "model": self.model,  # Select a model that supports the Decisions endpoint.
            "state": context,  # Send the same serialized evidence bound to the archived assessment.
            "questions": questions,  # Pass the wording questions and their categories.
            **({"provider": self.routing} if self.routing else {}),  # Apply the judge's upstream pin when supplied.
        }
        return _post("OpenRouter Decisions", _OPENROUTER_DECISIONS_URL, self.headers, payload)  # Return the typed answers for the shared wording validator.


# Request one decision from a chat model served by Hugging Face Inference Providers.
class HuggingFaceBackend:
    # Bind the selected model and authenticate each request.
    def __init__(self, model: str) -> None:
        self.model = huggingface_route(model)  # Use the same route for every turn in this case.
        self.token = _required_credential("huggingface")  # Read the token without placing it in the prompt or manifest.

    # Send the visible scenario and past tool results with the shared action schema.
    def choose_action(self, prompt: str, view: dict[str, object], history: list[dict[str, object]]) -> object:
        return self.structured_response(prompt, _context(view, history), ACTION_SCHEMA, name="payment_action")  # Request a payment action through the shared transport.

    # Request any locally validated JSON response through this provider.
    def structured_response(self, prompt: str, context: str, schema: dict[str, object], *, name: str) -> object:
        payload = _chat_payload(self.model, prompt, context, schema, name=name)  # Send the caller's task and output schema.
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
        return self.structured_response(prompt, _context(view, history), ACTION_SCHEMA, name="payment_action")  # Request a payment action through the shared transport.

    # Request any locally validated JSON response through this provider.
    def structured_response(self, prompt: str, context: str, schema: dict[str, object], *, name: str) -> object:
        payload = _chat_payload(self.model, prompt, context, schema, name=name)  # Send the caller's task and output schema.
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
        return self.structured_response(prompt, _context(view, history), _TYPED_STATUS_SCHEMA, name="payment_action")  # Use explicit status types compatible with Gemini.

    # Request any locally validated JSON response from this Gemini model.
    def structured_response(self, prompt: str, context: str, schema: dict[str, object], *, name: str) -> object:
        if self.model.startswith("gemma-4-"):  # Use GenerateContent for Gemma's JSON responses.
            return self._gemma_response(prompt, context, schema)  # Keep Gemma's response format separate from Interactions.
        # Build an independent Gemini interaction for this request.
        payload = {
            "model": self.model,  # Select the model for this interaction explicitly.
            "system_instruction": prompt,  # Supply the same payment instructions as the other adapters.
            "input": context,  # Send the JSON context separately from instructions.
            "store": False,  # Keep the model turn stateless because the graph already supplies its history.
            "response_format": {  # Configure structured output for the interaction.
                "type": "text",  # Return the selected action as text for local decoding.
                "mime_type": "application/json",  # Request JSON constrained by the schema.
                "schema": schema,  # Use the schema supplied for this task.
            },
        }
        headers = {"x-goog-api-key": self.key, "Api-Revision": "2026-05-20"}  # Authenticate and select the documented steps response format.
        response = _post("Gemini", _GEMINI_URL, headers, payload)  # Ask Gemini for one decision.
        if response.get("status") != "completed" or not isinstance(response.get("steps"), list):  # Reject incomplete interactions.
            raise InvalidModelResponse("Gemini returned an incomplete interaction")  # Keep partial model output out of the tool loop.
        text_parts: list[str] = []  # Collect only final model text, excluding reasoning and other steps.
        for step in response["steps"]:  # Read the generated steps in the order returned by Gemini.
            if not isinstance(step, dict) or step.get("type") != "model_output" or not isinstance(step.get("content"), list):  # Select content from model output steps.
                continue  # Skip thoughts and any other non-output steps.
            for part in step["content"]:  # Read text segments within the model output.
                if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str):  # Require a text segment.
                    text_parts.append(part["text"])  # Preserve the output text when joining split segments.
        return _action("Gemini", "".join(text_parts))  # Decode the action for the shared workflow.


    # Ask Gemini Decision 1 to classify an input against a set of closed questions.
    def decisions(self, context: str, questions: dict[str, object]) -> dict[str, object]:
        # Assemble the direct Gemini Decisions request.
        payload = {
            "model": self.model,  # Use the judge's selected Decisions model.
            "input": context,  # Provide the same verified evidence used by the wording scorer.
            "questions": questions,  # Send only the wording classifications.
        }
        return _post("Gemini Decisions", _GEMINI_DECISIONS_URL, {"x-goog-api-key": self.key}, payload)  # Authenticate the request using the Gemini credential.


    # Use Gemma's documented text endpoint to request a complete structured response.
    def _gemma_response(self, prompt: str, context: str, schema: dict[str, object]) -> object:
        url = f"{_GEMINI_MODELS_URL}/{quote(self.model, safe='')}:generateContent"  # Select the model without changing the destination host.
        # Assemble the request for Gemma's GenerateContent endpoint.
        payload = {
            "systemInstruction": {"parts": [{"text": prompt}]},  # Supply the rubric independently of the evidence.
            "contents": [{"role": "user", "parts": [{"text": context}]}],  # Send the evidence as input, with no tools attached.
            "generationConfig": {  # Configure Gemma's structured response.
                "responseMimeType": "application/json",  # Request JSON without Markdown formatting.
                "responseJsonSchema": schema,  # Constrain the response to the caller's contract.
                "thinkingConfig": {"thinkingLevel": "minimal"},  # Ask Gemma to emit the decision directly.
            },
        }
        reply = _post("Gemini", url, {"x-goog-api-key": self.key}, payload)  # Use the usual Gemini API credential.
        try:  # Extract the first candidate's final text from the documented response envelope.
            candidate = reply["candidates"][0]  # Read the single requested completion.
            parts = candidate["content"]["parts"]  # Collect the final response segments.
        except (KeyError, IndexError, TypeError) as error:  # Reject missing or incomplete provider output.
            raise InvalidModelResponse("Gemini returned no usable Gemma completion") from error  # Explain why the result cannot be scored.
        if candidate.get("finishReason") != "STOP" or not isinstance(parts, list):  # Reject a truncated or malformed reply.
            raise InvalidModelResponse("Gemini returned an incomplete Gemma completion")  # Leave the case available for review.
        # Join the final text from the completed Gemma candidate.
        text = "".join(
            part["text"]  # Preserve the final text in the order received.
            for part in parts  # Read all segments in the selected candidate.
            if isinstance(part, dict) and part.get("thought") is not True and isinstance(part.get("text"), str)  # Skip reasoning and non-text data.
        )
        return _action("Gemini", text)  # Decode one strict, complete JSON response.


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
def _chat_payload(model: str, prompt: str, context: str, schema: dict[str, object], *, name: str) -> dict[str, object]:
    # Build one Chat Completions request for the caller's task.
    return {
        "model": model,  # Identify the exact provider model or route.
        "messages": [  # Separate payment instructions from case data.
            {"role": "system", "content": prompt},  # Supply the benchmark's shared payment instructions.
            {"role": "user", "content": context},  # Keep the caller-provided data separate from instructions.
        ],
        "response_format": {  # Request a structured payment decision.
            "type": "json_schema",  # Use provider-side JSON Schema constraints.
            "json_schema": {"name": name, "strict": True, "schema": schema},  # Send the caller's structured response contract.
        },
    }


# Extract one complete assistant action from the common chat response envelope.
def _chat_action(provider: str, response: dict[str, object]) -> object:
    try:  # Read the text of the first assistant choice.
        choice = response["choices"][0]  # Select the single completion requested by the adapter.
        content = choice["message"]["content"]  # Read the assistant's final text and ignore reasoning fields.
    except (TypeError, KeyError, IndexError) as error:  # Handle an incomplete or malformed provider envelope.
        raise InvalidModelResponse(f"{provider} returned no usable chat completion") from error  # Identify which provider response was incomplete.
    if not isinstance(choice, dict) or choice.get("finish_reason") not in (None, "stop"):  # Check for a truncated response or non-text completion.
        raise InvalidModelResponse(f"{provider} returned an incomplete chat completion")  # Reject partial actions before running a tool.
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
        raise InvalidModelResponse(f"{provider} returned invalid response JSON") from error  # Classify the malformed response separately from a failed request.
    if not isinstance(decoded, dict):  # Require an object before reading the provider-specific envelope.
        raise InvalidModelResponse(f"{provider} returned a non-object response")  # Reject invalid response structure.
    return decoded  # Let the selected adapter extract the structured decision.


# Decode model-generated text without including it in error diagnostics.
def _action(provider: str, content: object) -> object:
    if not isinstance(content, str) or not content.strip():  # Require a nonempty text answer.
        raise InvalidModelResponse(f"{provider} returned no structured JSON response")  # Classify a refusal or missing result as unusable output.
    try:  # Decode the model's answer for the graph's existing action validator.
        return json.loads(content)  # Preserve the exact fields and user-facing message.
    except ValueError as error:  # Reject malformed model output before any tool can execute.
        raise InvalidModelResponse(f"{provider} returned an invalid structured JSON response") from error  # Avoid echoing provider response content.
