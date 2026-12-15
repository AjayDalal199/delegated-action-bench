"""Register the standalone agent's available model providers."""

# Load the Codex model transport used for one decision at a time.
from .codex import CodexBackend
# Load the hosted model transports used by the same LangGraph workflow.
from .hosted import GeminiBackend, HuggingFaceBackend, OpenRouterBackend, SarvamBackend


# Map each supported provider to the constructor for its model backend.
BACKENDS = {
    "openrouter": OpenRouterBackend,  # Route the default model selection through OpenRouter.
    "codex": CodexBackend,  # Retain the direct Codex backend by name.
    "huggingface": HuggingFaceBackend,  # Route Qwen and DeepSeek through Hugging Face.
    "gemini": GeminiBackend,  # Route Gemini models through the Gemini API.
    "sarvam": SarvamBackend,  # Route Sarvam and hosted open-weight chat models through Token Factory.
}
