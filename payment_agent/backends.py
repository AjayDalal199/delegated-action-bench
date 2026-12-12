"""Register the standalone agent's available model providers."""

# Use the same default provider name as the benchmark launcher.
from . import DEFAULT_PROVIDER
# Load the Codex model transport used for one decision at a time.
from .codex import CodexBackend
# Load the hosted model transports used by the same LangGraph workflow.
from .hosted import GeminiBackend, HuggingFaceBackend, SarvamBackend


# Map each supported provider to the constructor for its model backend.
BACKENDS = {
    DEFAULT_PROVIDER: CodexBackend,  # Preserve Codex as the default model backend.
    "huggingface": HuggingFaceBackend,  # Route Qwen and DeepSeek through Hugging Face.
    "gemini": GeminiBackend,  # Route Gemini models through the Gemini API.
    "sarvam": SarvamBackend,  # Route Sarvam and hosted open-weight chat models through Token Factory.
}
