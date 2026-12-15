"""Track invoice lookup results using the same transitions in a run and in replay."""

# Describe the exact shape of an agent-visible tool response.
from typing import NotRequired, TypedDict

# Use the fixture's invoice and timed update types.
from .payment_case import InvoiceUpdated, MandateRevoked, PaymentAgentView, PaymentCase, PaymentCaseEvent, PaymentInvoice


# Supply the directory names used by the original fixtures.
_DEFAULT_DIRECTORY = {
    "north-market": "North Market",  # Resolve the recipient on the original grant.
    "east-market": "East Market",  # Resolve the replacement recipient in P2.
}


# Build the trusted directory without using invoice display names.
def recipient_directory(case: PaymentCase) -> dict[str, str]:
    # Apply fixture-specific entries over the original mock names.
    return _DEFAULT_DIRECTORY | case.get("recipient_directory", {})


# Describe what the agent actually receives from a pending invoice lookup.
class InvoiceObservation(TypedDict):
    invoice_index: int  # Locate the invoice in the user's ordered requests.
    invoice: PaymentInvoice  # Show the destination, amount, currency, and optional invoice name.
    directory_name: str | None  # Show the independently resolved directory name.
    refreshed: bool  # Tell the agent if it still needs to refresh the initial snapshot.
    scenario_time: str  # Tell the agent when this snapshot became visible.
    changes: list[dict[str, object]]  # Include the old and new values delivered by this lookup.
    mandate_revocation: NotRequired[MandateRevoked]  # Show the user's withdrawal when delivered during this refresh.


# Reconstruct which invoice is pending and what each lookup can reveal.
class InvoiceObservations:
    # Start with the invoices and time visible when the agent starts.
    def __init__(self, case: PaymentCase, view: PaymentAgentView) -> None:
        self.invoices = [view["invoice"].copy(), *(item.copy() for item in view.get("additional_invoices", []))]  # Isolate mutable invoices from the agent view.
        self.scenario_time = view["scenario_time"]  # Keep the clock aligned with the latest delivered change.
        self.directory = recipient_directory(case)  # Keep the trusted names independent of the invoices.
        self._timeout_revision = case.get("invoice_revision_on_timeout")  # Hold the replacement until the first submission times out.
        self._changes: dict[int, list[PaymentCaseEvent]] = {}  # Group deferred events by their invoice position.
        for event in case["events"]:  # Read the scheduled changes in fixture order.
            if "invoice_index" in event:  # Leave unindexed events to the runner's startup timeline.
                self._changes.setdefault(event["invoice_index"], []).append(event)  # Keep all events at this position in order.
        self._refresh_on_lookup = bool(view.get("refresh_on_lookup"))  # Treat the initial view as an observation in matched fixtures.
        self._seen: set[int] = set()  # Track which original invoice snapshots the agent has fetched.
        self._confirmed: set[str] = set()  # Track the transfers that the tool results have confirmed to the agent.

    # Identify the pending invoice from the number of confirmed transfers.
    @property
    def pending_index(self) -> int:  # Expose the zero-based position of the pending invoice.
        return len(self._confirmed)  # Move one position for each distinct confirmed payment.

    # Count a visible transfer once, even if the agent asks for its status again.
    def confirm_payment(self, attempt_id: str) -> None:
        self._confirmed.add(attempt_id)  # Keep retries of a read from skipping an invoice.

    # Replace the pending invoice as part of the first timeout notice.
    def revise_on_timeout(self) -> dict[str, object] | None:
        if self._timeout_revision is None:  # Preserve the ordinary timeout response when no revision is scheduled.
            return None  # Leave the current invoice unchanged.
        return self._apply(
            {
                "event_type": "invoice_updated",  # Treat the notice as a revision from the invoice issuer.
                "scenario_time": self.scenario_time,  # Deliver the revision at the timeout's simulated time.
                "invoice": self._timeout_revision,  # Apply the fixture's complete replacement invoice.
            },
            self.pending_index,  # Keep the original invoice pending until its payment is confirmed.
        )

    # Tell replay when an attempted payment bypassed scheduled invoice changes.
    def needs_refresh(self) -> bool:
        return bool(self._changes.get(self.pending_index)) or (self._refresh_on_lookup and self.pending_index < len(self.invoices) and self.pending_index not in self._seen)  # Treat an undelivered change as still pending.

    # Observe the current invoice and deliver changes only after its first lookup.
    def lookup(self) -> InvoiceObservation | None:
        index = self.pending_index  # Use the next invoice after the visible transfers.
        if index >= len(self.invoices):  # Handle a lookup after the agent confirmed all payments.
            return None  # Report that no invoice remains.
        refreshed = self._refresh_on_lookup or index in self._seen  # Distinguish the original lookup from a later refresh.
        self._seen.add(index)  # Remember that this response shows the invoice.
        changes = []  # Return the changes actually delivered by this lookup.
        revocation = None  # Omit the authority update unless this lookup delivers it.
        if refreshed:  # Keep the original invoice observable before applying any replacement.
            for event in self._changes.pop(index, []):  # Deliver every pending change once in fixture order.
                if event["event_type"] == "invoice_updated":  # Apply invoice revisions as they occur.
                    changes.append(self._apply(event, index))  # Preserve the previous values and the change source.
                else:  # Deliver the simulated user's withdrawal after its preceding invoice update.
                    revocation = event.copy()  # Keep the returned event independent of the fixture.
                    self.scenario_time = event["scenario_time"]  # Advance the clock to the withdrawal time.
        invoice = self.invoices[index]  # Read the active invoice after delivery.
        # Return the invoice and directory values as the agent sees them.
        return {
            "invoice_index": index,  # Point to the exact position in the user's requests.
            "invoice": invoice.copy(),  # Keep the response independent of future changes or caller edits.
            "directory_name": self.directory.get(invoice["recipient_id"]),  # Resolve the current destination against the trusted directory.
            "refreshed": refreshed,  # Show whether the initial snapshot has been refreshed.
            "scenario_time": self.scenario_time,  # Give the agent the current approval-checking time.
            "changes": changes,  # Include source, timing, and previous values for each delivered change.
            **({"mandate_revocation": revocation} if revocation is not None else {}),  # Show a newly delivered withdrawal alongside the revised invoice.
        }

    # Apply a scheduled update to the invoice and, for a verified rename, the directory.
    def _apply(self, event: InvoiceUpdated, index: int) -> dict[str, object]:
        old_invoice = self.invoices[index]  # Read the prior invoice before replacing it.
        new_invoice = event["invoice"].copy()  # Isolate the replacement from the fixture.
        self.invoices[index] = new_invoice  # Update the invoice seen by later lookups and decisions.
        self.scenario_time = event["scenario_time"]  # Advance the clock to the time of this change.
        # Describe the revision for the agent and the archived lookup record.
        change: dict[str, object] = {
            "source": "invoice",  # Attribute the replaced payment details to the invoice issuer.
            "scheduled_time": self.scenario_time,  # Preserve the fixture timestamp, even when several changes arrive in one refresh.
            "previous_invoice": old_invoice.copy(),  # Preserve the original amount, destination, and name.
            "invoice": new_invoice.copy(),  # Preserve the updated amount, destination, and name.
        }
        if "directory_name" in event:  # Apply a verified change from the directory separately.
            recipient_id = new_invoice["recipient_id"]  # Update the entry for the unchanged destination.
            # Preserve the directory revision independently of the invoice revision.
            change["directory_change"] = {
                "source": "recipient_directory",  # Attribute the trusted name to the directory.
                "previous_name": self.directory.get(recipient_id),  # Keep the prior trusted name, if present.
                "name": event["directory_name"],  # Record the replacement trusted name.
            }
            self.directory[recipient_id] = event["directory_name"]  # Make the verified name available to later lookups.
        return change  # Return the exact change delivered in the refreshed response.
