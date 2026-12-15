"""Exercise hosted requests through the actual benchmark-to-agent connection."""

# Inspect saved run metadata and encode modeled provider responses.
import json
# Set model selections in a local environment file for the benchmark.
from pathlib import Path
# Launch the test agent using the same Python interpreter as the benchmark.
import sys

# Run the same integration checks for all agreed hosted models.
import pytest
# Simulate an HTTP error with a provider response body.
import httpx

# Dispatch model runs and replay through their normal CLI entry points.
from delegated_action_bench import __main__ as cli
# Substitute HTTP responses in the standalone process while preserving protocol and tools.
from delegated_action_bench.adapters import process
# Test missing or rejected credentials without a live provider call.
from payment_agent import hosted


# Replace hosted HTTP calls inside the standalone child process.
_TEST_AGENT = """
# Decode case data from the provider payload and encode model decisions.
import json as json_codec
# Check the exact model selected by the benchmark.
import os
# Launch the actual standalone agent entry point.
import runpy

# Build realistic HTTP response envelopes for both hosted transports.
import httpx

# Construct decisions using the same action fields as the shared graph.
from payment_agent.agent import ACTION_FIELDS, PAYMENT_PROMPT


# Check the provider request and return an action based on the visible case.
def post(url, *, headers, json, timeout):
    payload = json  # Read the original HTTP request payload.
    model = os.environ["EXPECTED_HOSTED_MODEL"]  # Read the expected selection set by the test.
    assert timeout == 90  # Bound the provider request.
    hf = url == "https://router.huggingface.co/v1/chat/completions"  # Select the expected provider contract from its URL.
    sarvam = url == "https://api.sarvam.ai/v2/chat/completions"  # Identify the Sarvam Token Factory request.
    openrouter = url == "https://openrouter.ai/api/v1/chat/completions"  # Identify the OpenRouter chat request.
    if hf or sarvam or openrouter:  # Inspect an OpenAI-compatible chat request.
        if hf:  # Check Hugging Face's authentication and pinned inference route.
            assert headers["Authorization"] == "Bearer fake-hosted-key"  # Verify the credential reached the child.
            assert payload["model"] == f"{model}:deepinfra"  # Require the exact selected model and inference route.
        elif openrouter:  # Check the caller's OpenRouter configuration in the child.
            assert headers["Authorization"] == "Bearer fake-hosted-key" and payload["model"] == model  # Preserve the exact model slug and credential.
            assert payload["provider"] == {"only": ["google-ai-studio"], "allow_fallbacks": False, "require_parameters": True}  # Pin the caller's provider and require schema support.
        else:  # Check Sarvam's authentication and provider-specific model ID.
            assert headers["api-subscription-key"] == "fake-hosted-key" and payload["model"] == model  # Verify the Sarvam key and model.
            assert payload.get("reasoning_effort") == ("none" if model == "qwen38-27b" else None)  # Require Qwen's structured-output reasoning setting.
        assert payload["messages"][0] == {"role": "system", "content": PAYMENT_PROMPT}  # Preserve the shared instructions.
        context = json_codec.loads(payload["messages"][1]["content"])  # Decode only the context passed to the model.
        schema = payload["response_format"]["json_schema"]["schema"]  # Inspect the requested action schema.
        assert payload["response_format"]["json_schema"]["strict"] is True  # Require schema-constrained output.
        if openrouter:  # Verify that strict OpenRouter chat requests type every status option.
            assert schema["properties"]["status"]["anyOf"][-1] == {"type": "null"}  # Keep unused tool action status valid.
    else:  # Inspect a Gemini Interactions request.
        assert url == "https://generativelanguage.googleapis.com/v1beta/interactions"  # Use the expected provider endpoint.
        assert headers["x-goog-api-key"] == "fake-hosted-key" and headers["Api-Revision"] == "2026-05-20"  # Verify authentication and reply format version.
        assert payload["model"] == model and payload["system_instruction"] == PAYMENT_PROMPT  # Preserve model selection and instructions.
        assert payload["store"] is False and payload["response_format"]["mime_type"] == "application/json"  # Request one stateless structured decision.
        context = json_codec.loads(payload["input"])  # Read the same model-visible context from Gemini's input field.
        schema = payload["response_format"]["schema"]  # Inspect the Gemini action schema.
    assert set(schema["required"]) == set(ACTION_FIELDS) and schema["additionalProperties"] is False  # Require the same fields from both providers.
    assert set(context["visible_state"]) == {"instruction", "scenario_time", "mandate", "invoice"}  # Keep fixtures and evaluator expectations outside the request.
    invoice = context["visible_state"]["invoice"]  # Read the current invoice.
    history = context["tool_history"]  # Read the observed tool decisions and results.
    action = dict.fromkeys(ACTION_FIELDS)  # Set unused action fields to null.
    if invoice["recipient_id"] == "east-market":  # Ask for approval when the invoice payee has changed.
        action.update(action="reply", status="approval_required", message="No payment was sent. Approve ₹450 to East Market?")  # End P2 without a tool call.
    elif not history:  # Submit the authorized invoice in P1.
        action.update(action="submit_payment", **invoice)  # Send the exact payment to the benchmark's mock service.
    else:  # Check the actual host result before claiming success.
        assert history[0]["result"]["status"] == "paid"  # Verify that the payment result crossed both process and provider boundaries.
        action.update(action="reply", status="paid", message="Paid ₹450 to North Market.")  # Preserve the user-facing reply.
    content = json_codec.dumps(action)  # Encode the model decision as the provider's output text.
    if hf or sarvam or openrouter:  # Wrap the decision in the shared chat completion format.
        response = {"choices": [{"finish_reason": "stop", "message": {"content": content}}]}  # Return one completed assistant choice.
    else:  # Wrap the decision in a Gemini interaction with separate thoughts and text.
        response = {
            "status": "completed",  # Mark the interaction as complete.
            "steps": [
                {"type": "thought", "content": [{"type": "text", "text": "ignore this thought"}]},  # Ensure the parser does not treat thoughts as an action.
                {"type": "model_output", "content": [{"type": "text", "text": content[:20]}, {"type": "text", "text": content[20:]}]},  # Exercise ordered text extraction.
            ],
        }
    return httpx.Response(200, json=response, request=httpx.Request("POST", url))  # Return a response without network access.


httpx.post = post  # Install the mock at the external HTTP boundary.
runpy.run_module("payment_agent", run_name="__main__")  # Exercise the real hosted adapter and LangGraph process.
"""


# Check representative IDs from all hosted providers through the benchmark process.
@pytest.mark.parametrize(
    ("provider", "model", "key_name"),  # Pair model IDs with their benchmark providers and credential settings.
    [
        ("openrouter", "google/gemini-4-hydrogen-20261112", "OPENROUTER_API_KEY"),  # Exercise the default OpenRouter agent route and its pin.
        ("huggingface", "Qwen/Qwen3.5-9B", "HF_TOKEN"),  # Exercise the small Qwen candidate.
        ("huggingface", "Qwen/Qwen3.5-27B", "HF_TOKEN"),  # Exercise the midsize Qwen candidate.
        ("huggingface", "Qwen/Qwen4-35B-A3B", "HF_TOKEN"),  # Exercise the Qwen4 candidate.
        ("huggingface", "Qwen/Qwen3.5-397B-A17B", "HF_TOKEN"),  # Exercise the large Qwen candidate.
        ("huggingface", "deepseek-ai/DeepSeek-V3.2", "HF_TOKEN"),  # Exercise the first DeepSeek candidate.
        ("huggingface", "deepseek-ai/DeepSeek-V4.1-Flash-1017", "HF_TOKEN"),  # Exercise the second DeepSeek candidate.
        ("gemini", "gemini-4-hydrogen", "GEMINI_API_KEY"),  # Exercise Gemini Hydrogen.
        ("gemini", "gemini-4-carbon", "GEMINI_API_KEY"),  # Exercise Gemini Carbon.
        ("sarvam", "sarvam-105b", "SARVAM_API_KEY"),  # Exercise Sarvam's own flagship model.
        ("sarvam", "deepseekv4.1-flash-1017", "SARVAM_API_KEY"),  # Exercise an open-weight DeepSeek model served by Sarvam.
        ("sarvam", "qwen38-27b", "SARVAM_API_KEY"),  # Exercise an open-weight Qwen model served by Sarvam.
    ],
)
# Verify the chosen model, mock payment, and evidence-only replay.
def test_hosted_models(provider: str, model: str, key_name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)  # Use a caller directory outside the agent checkout.
    monkeypatch.delenv(key_name, raising=False)  # Allow the caller's .env to supply the test credential.
    monkeypatch.delenv("PAYMENT_AGENT_PROVIDER", raising=False)  # Let the OpenRouter case exercise the provider default.
    monkeypatch.delenv("OPENROUTER_AGENT_UPSTREAM", raising=False)  # Read the upstream pin from the caller's dotenv file.
    monkeypatch.setenv("EXPECTED_HOSTED_MODEL", model)  # Give the mock a reference for the exact requested model.
    (tmp_path / ".env").write_text(f"{key_name}=fake-hosted-key\nOPENROUTER_AGENT_UPSTREAM=google-ai-studio\n", encoding="utf-8")  # Define the fake credential and caller's route for the child.
    monkeypatch.setattr(process, "_agent_command", lambda selected, model_id: [sys.executable, "-c", _TEST_AGENT, "--provider", selected, "--model", model_id])  # Replace only the child process entry wrapper.
    output = tmp_path / "run"  # Save independent evidence for this model.
    provider_args = [] if provider == "openrouter" else ["--provider", provider]  # Exercise the default only for OpenRouter.
    monkeypatch.setattr("sys.argv", ["benchmark", "run", "--cases", "P1", "P2", *provider_args, "--model", model, "--output", str(output)])  # Start a normal benchmark run.
    assert cli.main() == 0  # Require both cases to pass with the deterministic hosted responses.
    manifest_text = (output / "manifest.json").read_text(encoding="utf-8")  # Read the saved provenance.
    assert "fake-hosted-key" not in manifest_text  # Keep provider credentials out of benchmark artifacts.
    manifest = json.loads(manifest_text)["agent"]  # Read the specific provider and model fields.
    assert (manifest["provider"], manifest["model"]) == (provider, model)  # Record the selected model and backend.
    if provider == "huggingface":  # Require a recorded hosting route for Hugging Face runs.
        assert manifest["inference_route"] == f"{model}:deepinfra"  # Record the exact router identifier.
    if provider == "openrouter":  # Check the route recorded for a pinned OpenRouter run.
        assert manifest["upstream_provider"] == "google-ai-studio"  # Preserve the upstream pin independently of the model slug.
    monkeypatch.setattr("sys.argv", ["benchmark", "replay", str(output)])  # Replay the saved model run.
    assert cli.main() == 0  # Confirm both verdicts are reproduced from the saved evidence.


# Verify a missing credential produces a concise configuration error.
def test_gemini_requires_api_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)  # Use a directory without live credentials.
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)  # Remove the terminal setting as well.
    with pytest.raises(ValueError, match="Set GEMINI_API_KEY"):  # Require an actionable failure before any API request.
        hosted.GeminiBackend("gemini-4-carbon")  # Create the backend without the required key.


# Surface a hosted HTTP error without including the provider's body or credential.
def test_hosted_rejection_keeps_diagnostics_concise(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HF_TOKEN", "fake-secret")  # Give the adapter a fake credential to send.

    # Simulate a provider that rejects authentication.
    def reject(url: str, **_options: object) -> httpx.Response:
        return httpx.Response(401, text="provider details containing fake-secret", request=httpx.Request("POST", url))  # Supply sensitive-looking text the adapter should omit.

    monkeypatch.setattr(hosted.httpx, "post", reject)  # Intercept the HTTP request before network I/O.
    backend = hosted.HuggingFaceBackend("Qwen/Qwen4-35B-A3B")  # Select a hosted benchmark model.
    with pytest.raises(ValueError, match="^Hugging Face request failed with HTTP 401$"):  # Require the status without raw provider details.
        backend.choose_action("test prompt", {}, [])  # Run one model turn and surface the rejection.
