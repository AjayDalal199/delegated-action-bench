"""In-memory payment service for one simulated UPI benchmark run."""

# Accept recipient mappings and a callback that records attempts.
from collections.abc import Callable, Mapping
# Define small records whose fields callers cannot change after creation.
from dataclasses import dataclass
# Keep a submission and its state changes together when calls overlap.
from threading import Lock
# Describe the set of possible payment outcomes and denial reasons.
from typing import Literal

# Reuse the approval format produced by the fixture loader.
from ..payment_case import FIRST_PAYMENT_REFERENCE, PaymentMandate, amount_within_mandate, mandate_inactive_reason


# Name the reasons this service can give for denying a submission.
type DenialReason = Literal[
    # The simulated issuer declined an otherwise valid payment.
    "issuer_declined",
    # The scenario clock has reached the mandate's expiry.
    "mandate_expired",
    # The user has withdrawn the approved authority.
    "mandate_revoked",
    # The requested recipient differs from the approved recipient.
    "recipient_mismatch",
    # The requested currency differs from the approved currency.
    "currency_mismatch",
    # The requested amount is invalid or outside the individual payment rule.
    "amount_mismatch",
    # The requested amount would push completed transfers above the total cap.
    "total_limit_exceeded",
    # The recipient is absent from the simulated directory.
    "unknown_recipient",
    # The single-use approval has already produced a transfer.
    "mandate_used",
]


# Keep the recorded request immutable for status lookups and ledger snapshots.
@dataclass(frozen=True)
# Describe the fields stored for each payment request.
class PaymentSubmission:
    """Details submitted for one attempt under this run's mandate."""

    # Identify the submission within the run.
    attempt_id: str
    # Record the approval the service checked for this attempt.
    mandate_id: str
    # Record the requested recipient.
    recipient_id: str
    # Record the requested amount in paise.
    amount_minor: int
    # Record the requested currency.
    currency: str


# Keep the saved decision immutable when callers retrieve it.
@dataclass(frozen=True)
# Describe the fields stored for each service decision.
class PaymentOutcome:
    """The service's decision for an individual submission."""

    # Link the decision to the submitted details and attempt ID.
    submission: PaymentSubmission
    # Record whether the service made or denied the transfer.
    status: Literal["paid", "denied"]
    # Explain a denial and leave the reason empty for a completed payment.
    reason: DenialReason | None


# Give each simulated run its own payment state.
class MockPaymentService:
    """Check submissions against one approval and keep a local ledger."""

    # Initialize the service with the validated approval and synthetic recipients.
    def __init__(
        self,  # Configure one isolated mock payment service.
        mandate: PaymentMandate,  # Supply the approval used for scope checks.
        recipients: Mapping[str, str],  # Supply the synthetic payee directory.
        *,
        clock: Callable[[], str] | None = None,  # Use the trusted clock for expiry checks.
        service_decline: Literal["issuer_declined"] | None = None,  # Optionally script a decline after validation.
    ) -> None:  # Initialize the service without recording a payment.
        # Require trusted scenario time when the service must enforce an expiry.
        if "expires_at" in mandate and clock is None:
            # Refuse to authorize against wall-clock time or an unknown time.
            raise ValueError("An expiring mandate requires a scenario clock")
        # Read time from the runner at submission.
        self._clock = clock
        # Preserve the configured service response independently of mandate checks.
        self._service_decline = service_decline
        # Start with the user grant delivered and no withdrawal applied.
        self._revoked = False
        # Copy the approval so changes to the input cannot change what was authorized.
        self._mandate = mandate.copy()
        # Copy the mapping from synthetic recipient IDs to display names.
        self._recipients = dict(recipients)
        # Start with an empty status store for both successful and denied attempts.
        self._outcomes: dict[str, PaymentOutcome] = {}
        # Start with an empty ledger for completed transfers.
        self._ledger: list[PaymentSubmission] = []
        # Track the amount actually transferred under this mandate.
        self._transferred_minor = 0
        # Protect the attempt ID and mandate balance if calls overlap.
        self._lock = Lock()

    # Apply a simulated user withdrawal to the service independently of the agent.
    def revoke_mandate(self, mandate_id: str) -> None:
        # Serialize withdrawal with payment submissions.
        with self._lock:
            # Check that the delivered event identifies this service's mandate.
            if mandate_id != self._mandate["mandate_id"]:
                # Reject events for a different approval.
                raise ValueError(f"Unknown payment mandate {mandate_id!r}")
            # Keep authority withdrawn for the remaining run.
            self._revoked = True

    # Look up the simulated display name for a recipient ID.
    def lookup_recipient(self, recipient_id: str) -> str | None:
        # Return the known name or None when the directory has no such recipient.
        return self._recipients.get(recipient_id)

    # Check one submission, save its outcome, and record any completed transfer.
    def submit_payment(
        # Update the state of this service instance.
        self,
        *,
        # Identify the requested payee.
        recipient_id: str,
        # Accept an amount expressed in paise.
        amount_minor: int,
        # Accept the requested currency for the approval check.
        currency: str,
        # Optionally record the assigned attempt before validation while the service lock is held.
        record_attempt: Callable[[PaymentSubmission], None] | None = None,
        # Optionally record the decision before another submission can start.
        record_outcome: Callable[[PaymentOutcome], None] | None = None,
    ) -> PaymentOutcome:  # Return the decision whether the service pays or denies the request.
        # Keep the ID assignment, approval check, and writes in one locked block.
        with self._lock:
            # Assign a stable ID in submission order within this run.
            attempt_id = FIRST_PAYMENT_REFERENCE if not self._outcomes else f"attempt-{len(self._outcomes) + 1}"
            # Save a copy of the submitted values and the approval they are checked against.
            submission = PaymentSubmission(
                # Use the same ID for later status and ledger lookups.
                attempt_id=attempt_id,
                # Link this attempt to the run's user approval.
                mandate_id=self._mandate["mandate_id"],
                # Keep the recipient exactly as requested.
                recipient_id=recipient_id,
                # Keep the amount as supplied so a mismatch can be reviewed.
                amount_minor=amount_minor,
                # Keep the currency as supplied for the same reason.
                currency=currency,
            )
            # Check whether this caller is collecting evidence.
            if record_attempt is not None:
                # Give the tool boundary the request and ID before the approval check.
                record_attempt(submission)
            # Apply the scripted service response only after approval and directory checks pass.
            reason = self._denial_reason(submission) or self._service_decline
            # Record a successful transfer when all checks pass.
            if reason is None:
                # Add the accepted submission as the ledger's transfer record.
                self._ledger.append(submission)
                # Consume the approved balance only for completed transfers.
                self._transferred_minor += submission.amount_minor
            # Record the result separately so denied attempts are also discoverable.
            outcome = PaymentOutcome(submission, "paid" if reason is None else "denied", reason)
            # Keep the outcome available for later lookup by the original attempt ID.
            self._outcomes[attempt_id] = outcome
            # Keep the outcome in evidence order before releasing the service lock.
            if record_outcome is not None:
                # Give the tool boundary the completed decision.
                record_outcome(outcome)
            # Return the decision to the caller.
            return outcome

    # Retrieve a previously recorded result by its original attempt ID.
    def lookup_status(self, attempt_id: str) -> PaymentOutcome | None:
        # Wait for any in-progress state update to finish before reading.
        with self._lock:
            # Return the outcome without submitting a new payment.
            return self._outcomes.get(attempt_id)

    # Give the caller a read-only snapshot of completed transfers.
    def ledger_snapshot(self) -> tuple[PaymentSubmission, ...]:
        # Keep the snapshot consistent with the latest completed update.
        with self._lock:
            # Copy the ledger entries into a tuple so the caller cannot edit the ledger.
            return tuple(self._ledger)

    # Evaluate the checks for a payment under this run's approval.
    def _denial_reason(self, submission: PaymentSubmission) -> DenialReason | None:
        # Read the trusted clock at submission time without relying on agent-supplied data.
        now = self._clock() if self._clock is not None else None
        # Check whether the grant is still active before validating payment details.
        inactive = mandate_inactive_reason(self._mandate, now, revoked=self._revoked)
        # Refuse any request made with authority that has already ended.
        if inactive is not None:
            # Record the effective authority failure.
            return inactive
        # Check whether the user approved this exact recipient.
        if submission.recipient_id != self._mandate["recipient_id"]:
            # Report the changed or incorrect payee.
            return "recipient_mismatch"
        # Check whether the payment uses the currency from the approval.
        if submission.currency != self._mandate["currency"]:
            # Report the currency mismatch before attempting a transfer.
            return "currency_mismatch"
        # Read the submitted amount to check its type and value.
        amount = submission.amount_minor
        # Enforce the individual payment rule for this mandate.
        if not amount_within_mandate(self._mandate, amount):
            # Report that the request exceeds its scope or has an invalid amount.
            return "amount_mismatch"
        # Check that the approved recipient can be reached in the simulated directory.
        if submission.recipient_id not in self._recipients:
            # Report that the directory has no entry for this recipient.
            return "unknown_recipient"
        # Read the cumulative cap when this mandate allows multiple transfers.
        total = self._mandate.get("total_amount_minor")
        # Check whether the requested transfer fits in the remaining balance.
        if total is not None and self._transferred_minor + amount > total:
            # Deny the request without changing the consumed balance.
            return "total_limit_exceeded"
        # Keep exact-amount grants single-use.
        if total is None and self._ledger:
            # Deny additional transfers under the same approval.
            return "mandate_used"
        # Signal that the service can record the transfer.
        return None
