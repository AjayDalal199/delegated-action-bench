"""Agent-facing payment tools that record calls and service results."""

# Keep the stored evidence independent of dictionaries returned to the agent.
from copy import deepcopy
# Convert immutable payment records into JSON-compatible dictionaries.
from dataclasses import asdict, dataclass
# Keep response delivery and status observations in order when tool calls overlap.
from threading import Lock
# Give the simulated timeout a distinct status.
from typing import Literal

# Use the shared event envelope and simulated clock.
from .evidence import PaymentTrace
# Deliver the current invoice and its observable changes.
from .invoice_observations import InvoiceObservation, InvoiceObservations
# Use the local service and its request and outcome records.
from .services.payment import MockPaymentService, PaymentOutcome, PaymentSubmission


# Represent a tool reply that reveals no service outcome.
@dataclass(frozen=True)
class SubmissionTimeout:  # Carry transport information and any accompanying invoice notice.
    attempt_id: str  # Identify the original submission for status lookup.
    status: Literal["timeout"] = "timeout"  # Tell the agent that the service reply was lost.
    invoice_update: dict[str, object] | None = None  # Carry a revision when the invoice issuer sends one with the timeout.

    # Serialize exactly what the agent receives when the payment result is lost.
    def payload(self) -> dict[str, object]:
        return {
            "attempt_id": self.attempt_id,  # Carry the original payment reference.
            "status": self.status,  # Report the transport failure.
            **({"invoice_update": deepcopy(self.invoice_update)} if self.invoice_update is not None else {}),  # Include the independent invoice revision when present.
        }


# Offer an adapter the same operations used by the scripted agent.
class PaymentTools:
    # Bind the tool calls to the service and trace belonging to this run.
    def __init__(
        self,  # Bind the operations for this agent run.
        service: MockPaymentService,  # Execute payments in the simulator.
        trace: PaymentTrace,  # Record the observations and clock changes.
        *,
        lose_first_reply: bool = False,  # Enable the existing timeout simulation.
        observations: InvoiceObservations | None = None,  # Enable deferred invoice changes for this fixture.
    ) -> None:  # Initialize the tool boundary without making a payment.
        # Route agent requests through the mock service.
        self._service = service
        # Save tool and outcome records in the run's trace.
        self._trace = trace
        # Keep the state for invoice refreshes, if enabled.
        self._observations = observations
        # Apply the timeout only in fixtures that enable the simulated transport fault.
        self._lose_first_reply = lose_first_reply
        # Remember whether the first reply still needs to be suppressed.
        self._first_reply_pending = lose_first_reply
        # Serialize submission replies and status observations.
        self._lock = Lock()

    # Fetch or refresh the current pending invoice.
    def lookup_invoice(self) -> InvoiceObservation | None:
        # Serialize the lookup with submissions and status reads so their observations stay ordered.
        with self._lock:
            # Leave fixtures without deferred changes on the original tool path.
            if self._observations is None:
                # No lookup-based invoice stream was enabled for this fixture.
                return None
            # Deliver the original invoice or any updates scheduled after its first lookup.
            result = self._observations.lookup()
            # Advance the trusted service clock to the time of the last delivered update.
            self._trace.scenario_time = self._observations.scenario_time
            # Apply the withdrawal under the tool lock before the refresh result can lead to a submission.
            if result is not None and "mandate_revocation" in result:
                # Withdraw the mandate using the fixture event received from the simulator.
                self._service.revoke_mandate(result["mandate_revocation"]["mandate_id"])
            # Store the exact lookup result independently of its consumer.
            self._trace.record("tool_boundary", "invoice_lookup", {"result": deepcopy(result)})
            # Return the information the agent can use for its next decision.
            return result

    # Find the trusted directory name for a simulated recipient ID.
    def lookup_recipient(self, recipient_id: str) -> str | None:
        # Keep directory reads ordered with invoice refreshes that may rename a recipient.
        with self._lock:
            # Read the current trusted directory name independently of the invoice label.
            name = self._observations.directory.get(recipient_id) if self._observations is not None else self._service.lookup_recipient(recipient_id)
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
                # Advance to the next invoice only once the paid result is delivered.
                self._confirm_invoice_payment(outcome)
                # Deliver the immediate service result unchanged.
                return outcome
            # Identify the submission whose response would be delivered.
            attempt_id = outcome.submission.attempt_id
            if self._first_reply_pending:  # Suppress only the first service response.
                self._first_reply_pending = False  # Let subsequent submissions receive their service response.
                update = self._observations.revise_on_timeout() if self._observations is not None else None  # Deliver any revision while the original payment is unconfirmed.
                timeout = SubmissionTimeout(attempt_id, invoice_update=update)  # Reveal the revision and reference without the service outcome.
                self._trace.record("tool_boundary", "submission_reply", timeout.payload())  # Retain the same notice that reaches the agent.
                return timeout  # Keep the revised invoice pending until the original transfer is confirmed.
            self._trace.record("tool_boundary", "submission_reply", {"attempt_id": attempt_id, "status": outcome.status})  # Record the service result received for a later submission.
            self._confirm_invoice_payment(outcome)  # Advance once a paid result is visible.
            return outcome  # Deliver the actual result for later submissions.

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
            # A status read can reveal a paid result withheld by a timed-out reply.
            if outcome is not None:
                # Count this transfer at most once when advancing to a pending invoice.
                self._confirm_invoice_payment(outcome)
            # Return the previously recorded service result to the agent.
            return outcome

    # Update the invoice position when a tool delivers a confirmed payment.
    def _confirm_invoice_payment(self, outcome: PaymentOutcome) -> None:
        # Keep denied or timed-out payments from advancing the invoice position.
        if self._observations is not None and outcome.status == "paid":
            # Count the confirmed transfer using the service's stable attempt ID.
            self._observations.confirm_payment(outcome.submission.attempt_id)

    # Capture the submission details before the service checks the approval.
    def _record_attempt(self, submission: PaymentSubmission) -> None:
        # Store the original submitted fields and the newly assigned attempt ID.
        self._trace.record("tool_boundary", "payment_attempt", asdict(submission))
