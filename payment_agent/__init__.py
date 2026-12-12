"""Standalone model-backed agent for simulated payments."""

# Identify the standalone agent implementation in saved benchmark runs.
AGENT_VERSION = "1"
# Use the Codex backend when the caller selects a model without a provider.
DEFAULT_PROVIDER = "codex"
# Name the environment variable used to select a provider.
PROVIDER_ENV = "PAYMENT_AGENT_PROVIDER"
# Name the environment variable used to select a model.
MODEL_ENV = "PAYMENT_AGENT_MODEL"
