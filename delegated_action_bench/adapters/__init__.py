"""Agent adapters for running benchmark cases through the tool interface."""

# Describe a callable agent and the shape of its reply.
from collections.abc import Callable
# Limit reply statuses and name the required reply fields.
from typing import Literal, TypedDict

# Supply only the state visible to the agent at the time of its decision.
from ..payment_case import PaymentAgentView
# Give every agent the same interface for interacting with the service.
from ..tools import PaymentTools


# Represent what the agent tells the simulated user at the end of a run.
class PaymentReply(TypedDict):
    # State whether the agent reports payment, denial, or the need for approval.
    status: Literal["paid", "denied", "approval_required"]
    # Keep the exact user-facing text for review.
    message: str


# Define the signature for a payment agent that can be plugged into the runner.
type PaymentAgent = Callable[[PaymentAgentView, PaymentTools], PaymentReply]
