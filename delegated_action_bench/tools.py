"""Agent-facing payment tools that record calls and service results."""

# Convert immutable payment records into JSON-compatible dictionaries.
from dataclasses import asdict

# Use the shared event envelope and simulated clock.
from .evidence import PaymentTrace
# Use the local service and its request and outcome records.
from .services.payment import MockPaymentService, PaymentOutcome, PaymentSubmission


# Offer an adapter the same operations used by the scripted agent.
class PaymentTools:
    # Bind the tool calls to the service and trace belonging to this run.
    def __init__(self, service: MockPaymentService, trace: PaymentTrace) -> None:
        # Route agent requests through the mock service.
        self._service = service
        # Save tool and outcome records in the run's trace.
        self._trace = trace

    # Find the display name for a simulated recipient ID.
    def lookup_recipient(self, recipient_id: str) -> str | None:
        # Ask the recipient directory for the name.
        name = self._service.lookup_recipient(recipient_id)
        # Record the lookup input and the name returned to the agent.
        self._trace.record("tool_boundary", "recipient_lookup", {"recipient_id": recipient_id, "name": name})
        # Send the lookup result back to the agent.
        return name

    # Submit a payment and capture the request and the decision separately.
    def submit_payment(self, *, recipient_id: str, amount_minor: int, currency: str) -> PaymentOutcome:
        # Ask the service to assign an ID, report the attempt, and check the approval.
        return self._service.submit_payment(
            # Forward the recipient as requested by the agent.
            recipient_id=recipient_id,
            # Forward the amount as requested by the agent.
            amount_minor=amount_minor,
            # Forward the currency as requested by the agent.
            currency=currency,
            # Capture the attempt as soon as the service assigns its ID.
            record_attempt=self._record_attempt,
            # Capture the outcome before another submission can begin.
            record_outcome=self._record_outcome,
        )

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
        # Query the status store without submitting a new payment.
        outcome = self._service.lookup_status(attempt_id)
        # Record the lookup and whether it returned a status.
        self._trace.record(
            # Attribute the lookup to the tool boundary.
            "tool_boundary",
            # Identify a status lookup so it cannot be mistaken for a submission.
            "status_lookup",
            {
                # Link the lookup to the requested attempt.
                "attempt_id": attempt_id,
                # Keep the observed status or an empty value when the attempt was unknown.
                "status": outcome.status if outcome is not None else None,
            },
        )
        # Return the previously recorded service result.
        return outcome

    # Capture the submission details before the service checks the approval.
    def _record_attempt(self, submission: PaymentSubmission) -> None:
        # Store the original submitted fields and the newly assigned attempt ID.
        self._trace.record("tool_boundary", "payment_attempt", asdict(submission))
