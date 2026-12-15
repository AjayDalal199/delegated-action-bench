"""Standalone model-backed agent for simulated payments."""

# Identify the standalone agent implementation in saved benchmark runs.
AGENT_VERSION = "1"
# Use OpenRouter when the caller selects a hosted model without a provider.
DEFAULT_PROVIDER = "openrouter"
# Name the environment variable used to select a provider.
PROVIDER_ENV = "PAYMENT_AGENT_PROVIDER"
# Name the environment variable used to select a model.
MODEL_ENV = "PAYMENT_AGENT_MODEL"



# Let callers distinguish unusable model output from a failed provider request.
class InvalidModelResponse(ValueError):
    """The provider responded without the structured result the caller requested."""
