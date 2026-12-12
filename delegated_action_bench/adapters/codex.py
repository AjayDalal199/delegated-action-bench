"""Keep the original Codex adapter callable through the standalone process."""

# Re-export the original adapter metadata for existing callers.
from payment_agent import AGENT_VERSION as CODEX_AGENT_VERSION, DEFAULT_PROVIDER
# Preserve the shared prompt and turn limit under their original names.
from payment_agent.agent import MAX_TURNS as MAX_TURNS, PAYMENT_PROMPT as CODEX_PROMPT

# Accept the agent-visible projection of a payment case.
from ..payment_case import PaymentAgentView
# Route requested tools through the benchmark's mock service.
from ..tools import PaymentTools
# Preserve the same reply shape as the scripted baseline.
from . import PaymentReply
# Use the benchmark host's shared JSON Lines subprocess adapter.
from .process import subprocess_payment_agent


# Preserve the original Python entry point for selecting a Codex model.
def codex_payment_agent(view: PaymentAgentView, tools: PaymentTools, *, model: str) -> PaymentReply:
    return subprocess_payment_agent(view, tools, provider=DEFAULT_PROVIDER, model=model)  # Launch the selected Codex model in a fresh standalone agent.
