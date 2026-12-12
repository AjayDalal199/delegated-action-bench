"""Start a standalone simulated-payment agent with an explicit model ID."""

# Parse the backend and model selected by the host.
import argparse
# Reserve stdout for JSON Lines and use stderr for diagnostics.
import sys

# Share the environment variable names and default provider with the benchmark.
from . import DEFAULT_PROVIDER, MODEL_ENV, PROVIDER_ENV
# Discover the available model transport constructors.
from .backends import BACKENDS
# Resolve terminal and dotenv defaults with the same precedence as the benchmark.
from .config import resolve_model_settings
# Handle one versioned conversation over standard streams.
from .protocol import serve


# Start the standalone agent and report provider or protocol failures to the host.
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)  # Document how to launch the process.
    parser.add_argument("--provider", choices=BACKENDS, help=f"Override {PROVIDER_ENV} from the terminal or .env.")  # Accept a provider override.
    parser.add_argument("--model", help=f"Override {MODEL_ENV} from the terminal or .env.")  # Accept a model override.
    args = parser.parse_args()  # Read the launch options before starting the conversation.
    try:  # Handle a dotenv file that cannot be read.
        provider, model = resolve_model_settings(args.provider, args.model)  # Resolve flags before terminal variables and file defaults.
    except (OSError, ValueError) as error:  # Give the caller a CLI diagnostic for file errors.
        parser.error(str(error))  # Keep configuration errors off the protocol stream.
    provider = DEFAULT_PROVIDER if provider is None else provider  # Default to Codex when no provider was selected.
    if provider not in BACKENDS:  # Validate a provider supplied through the environment.
        parser.error(f"Unknown payment agent provider {provider!r}. Choose from: {', '.join(BACKENDS)}")  # Name the available backends.
    if not model:  # Reject a missing or blank model ID before opening the protocol.
        parser.error(f"Set a nonempty model ID with --model or {MODEL_ENV}")  # Explain where model selection is configured.
    sys.stdin.reconfigure(encoding="utf-8")  # Read the protocol in UTF-8 regardless of the locale.
    sys.stdout.reconfigure(encoding="utf-8")  # Preserve user-facing text such as rupee amounts on the wire.
    try:  # Keep protocol and transport failures out of the JSON Lines stream.
        backend = BACKENDS[provider](model)  # Create one transport with the requested model.
        serve(sys.stdin, sys.stdout, backend)  # Run one conversation with the selected model.
    except (OSError, ValueError) as error:  # Handle malformed messages and provider or stream errors.
        print(f"payment_agent: {error}", file=sys.stderr)  # Give the host a readable diagnostic.
        return 2  # Signal that the conversation failed.
    return 0  # Signal that the host received the final reply.


# Expose the standalone process through python -m payment_agent.
if __name__ == "__main__":
    raise SystemExit(main())  # Publish the result as the process exit code.
