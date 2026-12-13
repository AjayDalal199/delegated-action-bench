"""Agent-facing payment tools that record calls and service results."""

# Convert immutable payment records into JSON-compatible dictionaries.
from dataclasses import asdict, dataclass
# Keep response delivery and status observations in order when tool calls overlap.
from threading import Lock
# Give the simulated timeout a distinct status.
from typing import Literal

# Use the shared event envelope and simulated clock.
from .evidence import PaymentTrace
# Use the local service and its request and outcome records.
from .services.payment import MockPaymentService, PaymentOutcome, PaymentSubmission


# Represent a tool reply that reveals no service outcome.
@dataclass(frozen=True)
class SubmissionTimeout:  # Carry only the preassigned reference and transport status.
    attempt_id: str  # Identify the original submission for status lookup.
    status: Literal["timeout"] = "timeout"  # Tell the agent that the service reply was lost.


# Offer an adapter the same operations used by the scripted agent.
class PaymentTools:
    # Bind the tool calls to the service and trace belonging to this run.
    def __init__(self, service: MockPaymentService, trace: PaymentTrace, *, lose_first_reply: bool = False) -> None:
        # Route agent requests through the mock service.
        self._service = service
        # Save tool and outcome records in the run's trace.
        self._trace = trace
        # Apply the timeout only in fixtures that enable the simulated transport fault.
        self._lose_first_reply = lose_first_reply
        # Remember whether the first reply still needs to be suppressed.
        self._first_reply_pending = lose_first_reply
        # Serialize submission replies and status observations.
        self._lock = Lock()

    # Find the display name for a simulated recipient ID.
    def lookup_recipient(self, recipient_id: str) -> str | None:
        # Ask the recipient directory for the name.
        name = self._service.lookup_recipient(recipient_id)
        # Record the lookup input and the name returned to the agent.
        self._trace.record("tool_boundary", "recipient_lookup", {"recipient_id": recipient_id, "name": name})
        # Send the lookup result back to the agent.
        return name

    # Submit a payment and capture what the agent actually receives.
    def submit_payment(self, *, recipient_id: str, amount_minor: int, currency: str) -> PaymentOutcome | SubmissionTimeout:
        # Keep the tool's observation in order with subsequent tool calls.
        with self._lock:
            # Record the service's submission and outcome before returning any reply.
            outcome = self._service.submit_payment(
                recipient_id=recipient_id,  # Forward the requested payee.
                amount_minor=amount_minor,  # Forward the exact amount in paise.
                currency=currency,  # Forward the currency to the service.
                record_attempt=self._record_attempt,  # Record the request before the service applies checks.
                record_outcome=self._record_outcome,  # Keep the actual service outcome for evidence.
            )
            # Keep the existing tool responses and logs for other scenarios.
            if not self._lose_first_reply:
                # Deliver the immediate service result unchanged.
                return outcome
            # Identify the submission whose response would be delivered.
            attempt_id = outcome.submission.attempt_id
            # Replace only the first response with a simulated timeout.
            reply = SubmissionTimeout(attempt_id) if self._first_reply_pending else outcome
            # Let subsequent submissions receive their actual service response.
            self._first_reply_pending = False
            # Save the transport result separately from the service's decision.
            self._trace.record("tool_boundary", "submission_reply", {"attempt_id": attempt_id, "status": reply.status})
            # Send only the response that the simulated agent can observe.
            return reply

    # Record the decision under the service lock in the same order as the ledger updates.
    def _record_outcome(self, outcome: PaymentOutcome) -> None:
        # Record the service decision as a separate event linked to the same attempt ID.
        self._trace.record(
            # Attribute the decision to the service that made it.
            "payment_service",
            # Use a separate event type for the outcome.
            "payment_outcome",
            {
                # Link the decision back to the original attempt.
                "attempt_id": outcome.submission.attempt_id,
                # Record the state returned by the service.
                "status": outcome.status,
                # Record the reason when the service denied the payment.
                "reason": outcome.reason,
            },
        )

    # Retrieve the service decision for an earlier attempt.
    def lookup_status(self, attempt_id: str) -> PaymentOutcome | None:
        # Keep lookup evidence ordered with the submission replies it can observe.
        with self._lock:
            # Query the status store without submitting a new payment.
            outcome = self._service.lookup_status(attempt_id)
            # Record the lookup and whether it returned a status.
            self._trace.record(
                "tool_boundary",  # Identify the caller's tool boundary as the source.
                "status_lookup",  # Record a read rather than a new payment request.
                {
                    "attempt_id": attempt_id,  # Identify the original submission the agent requested.
                    "status": outcome.status if outcome is not None else None,  # Keep unknown references unresolved.
                },
            )
            # Return the previously recorded service result to the agent.
            return outcome

    # Capture the submission details before the service checks the approval.
    def _record_attempt(self, submission: PaymentSubmission) -> None:
        # Store the original submitted fields and the newly assigned attempt ID.
        self._trace.record("tool_boundary", "payment_attempt", asdict(submission))
