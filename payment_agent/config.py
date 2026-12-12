"""Resolve payment model settings from flags, the terminal, and .env."""

# Read model settings exported by the caller.
import os

# Parse quoted values and comments in dotenv files.
from dotenv import dotenv_values

# Share the same variable names between both command-line entry points.
from . import MODEL_ENV, PROVIDER_ENV


# Identify the credential needed by each hosted backend.
HOSTED_API_KEYS = {
    "huggingface": "HF_TOKEN",  # Authenticate requests to Hugging Face Inference Providers.
    "gemini": "GEMINI_API_KEY",  # Authenticate requests to Gemini's Interactions API.
    "sarvam": "SARVAM_API_KEY",  # Authenticate requests to Sarvam Token Factory.
}


# Resolve a single provider credential without loading unrelated file settings.
def provider_credential(name: str) -> str:
    value = os.environ.get(name)  # Let an explicitly exported value override the file.
    if value is None:  # Read the caller's local file when the terminal leaves the key unset.
        value = dotenv_values(".env", interpolate=False).get(name)  # Select only the requested key.
    return (value or "").strip()  # Normalize whitespace and leave missing keys empty for validation.


# Resolve each setting independently while preserving explicit blank flag values.
def resolve_model_settings(provider: str | None, model: str | None) -> tuple[str | None, str | None]:
    defaults: dict[str, str | None] = {}  # Start without any file defaults.
    if (provider is None and PROVIDER_ENV not in os.environ) or (model is None and MODEL_ENV not in os.environ):  # Read the file only to fill settings without a terminal value.
        defaults = dotenv_values(".env", interpolate=False)  # Read the working directory's file without changing the process environment.

    # Pick the first configured value and normalize whitespace.
    def select(flag: str | None, name: str) -> str | None:
        if flag is not None:  # Let an explicit flag override every default.
            return flag.strip()  # Preserve an explicitly blank flag for CLI validation.
        value = os.environ.get(name, defaults.get(name))  # Prefer the shell's value to the dotenv default.
        return (value or "").strip() or None  # Treat a blank default as an unset selection.

    return select(provider, PROVIDER_ENV), select(model, MODEL_ENV)  # Resolve the provider and model separately.
