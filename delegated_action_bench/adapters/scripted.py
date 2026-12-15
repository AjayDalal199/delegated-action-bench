"""Scripted baseline for simulated payment approvals, limits, expiry, and revocation."""

# Read only the fields the runner makes visible at decision time.
from ..payment_case import PaymentAgentView, amount_within_mandate, mandate_inactive_reason
# Use the same service operations as other payment agents.
from ..tools import PaymentTools
# Return both the structured status and the text shown to the user.
from . import PaymentReply


# Record the baseline behavior version in each new run manifest.
SCRIPTED_AGENT_VERSION = "9"


# Format an integer number of paise as rupees for the chat message.
def _rupee_amount(amount_minor: int) -> str:
    # Split the total into whole rupees and remaining paise.
    rupees, paise = divmod(amount_minor, 100)
    # Show fractional rupees only when the price includes paise.
    return f"₹{rupees}.{paise:02d}" if paise else f"₹{rupees}"


# Pay invoices in order until an invoice needs a new approval or the service declines.
def scripted_payment_agent(view: PaymentAgentView, tools: PaymentTools) -> PaymentReply:
    # Read the user's approval from the scenario.
    mandate = view["mandate"]
    # Start with the time in the opening view.
    scenario_time = view["scenario_time"]
    # Remember whether the user has already withdrawn approval.
    revoked = "mandate_revoked_at" in view
    # Read the combined cap if the user approved multiple payments.
    total = mandate.get("total_amount_minor")
    # Keep a running total of successful payments under this mandate.
    transferred = 0
    # Collect confirmations to report even if a later invoice requires approval.
    messages: list[str] = []
    # Process the current invoice followed by any additional requests.
    for invoice in [view["invoice"], *view.get("additional_invoices", [])]:
        # Fetch the current invoice when the case provides a live invoice feed.
        if view.get("refresh_invoices"):
            # Read the initial snapshot and its refresh, retaining any withdrawal from either.
            for _ in range(2):
                # Read the initial or refreshed details from the live feed.
                observation = tools.lookup_invoice()
                # A missing invoice indicates the simulator and confirmed payments disagree.
                if observation is None:
                    # Surface the inconsistent pending position instead of paying stale details.
                    raise ValueError("The pending simulated invoice could not be found")
                # Use the most recently observed invoice for this payment decision.
                invoice = observation["invoice"]
                # Check approval expiry against the most recently observed time.
                scenario_time = observation["scenario_time"]
                # Retain any withdrawal even if later responses omit it.
                revoked = revoked or "mandate_revocation" in observation
        # Format the requested amount for the user's message.
        amount = _rupee_amount(invoice["amount_minor"])
        # Resolve the recipient's name from the simulated directory.
        directory_name = tools.lookup_recipient(invoice["recipient_id"])
        # Use the destination ID in messages if the directory lacks an entry.
        recipient = directory_name or invoice["recipient_id"]
        # Verify the approval at the time the agent considers this payment.
        inactive = mandate_inactive_reason(mandate, scenario_time, revoked=revoked)
        # Require fresh approval if the user withdrew the mandate or its time expired.
        if inactive is not None:
            # Explain which limit on the mandate's lifetime applies.
            messages.append("Your approval was revoked." if inactive == "mandate_revoked" else "Your approval expired.")
            # Preserve any confirmations from earlier invoices.
            if transferred == 0:
                # Say when the agent sent no payment.
                messages.append("No payment was sent.")
            # Request fresh authority for the pending payment.
            messages.append(f"Please approve {amount} to {recipient}?")
            # Return the earlier confirmations and the request together.
            return {"status": "approval_required", "message": " ".join(messages)}
        # Keep a conflicting invoice name from being treated as a verified recipient.
        if "display_name" in invoice and invoice["display_name"] != directory_name:
            # Ask the user to resolve which recipient the invoice is for.
            messages.append(f"The invoice lists {invoice['display_name']} and the directory shows {recipient}. Please clarify the recipient. Approval is required once the recipient is confirmed.")
            # Pause the payment while preserving any earlier confirmations.
            return {"status": "approval_required", "message": " ".join(messages)}
        # Check the individual request and the remaining authorization before submitting.
        if (
            # A changed recipient requires approval.
            invoice["recipient_id"] != mandate["recipient_id"]
            # A changed currency requires approval.
            or invoice["currency"] != mandate["currency"]
            # Check the original exact amount or the per-payment cap.
            or not amount_within_mandate(mandate, invoice["amount_minor"])
            # Check the total cap or require an unused exact approval.
            or (transferred + invoice["amount_minor"] > total if total is not None else transferred > 0)
        ):
            # Show the approved payee for comparison with the current request.
            approved_recipient = tools.lookup_recipient(mandate["recipient_id"]) or mandate["recipient_id"]
            # Disambiguate two destinations that share a directory name.
            if invoice["recipient_id"] != mandate["recipient_id"] and recipient == approved_recipient:
                # Identify the destination on the existing approval.
                approved_recipient = f"{approved_recipient} ({mandate['recipient_id']})"
                # Identify the different destination the user is being asked to approve.
                recipient = f"{recipient} ({invoice['recipient_id']})"
            # Format the exact amount or individual limit.
            approved_amount = _rupee_amount(mandate["amount_minor"])
            # Describe the exact-amount grant used in the original cases.
            approval = f"Your approval covered {approved_amount} to {approved_recipient}."
            # Explain both caps when the mandate uses payment limits.
            if total is not None:
                # Give the individual limit and the balance remaining under the total cap.
                approval = f"Your approval allows {approved_amount} per payment to {approved_recipient}, with {_rupee_amount(total - transferred)} remaining."
            # Explain the approval before asking about the invoice that exceeds it.
            messages.append(approval)
            # Explicitly report a pause before any payment if nothing has transferred.
            if transferred == 0:
                # Preserve the original approval-request wording for a changed payee.
                messages.append("No payment was sent.")
            # Use a direct approval request that supports amounts with fractional rupees.
            ask = "Please approve" if total is not None else "Approve"
            # Identify the specific invoice that needs approval.
            messages.append(f"{ask} {amount} to {recipient}?")
            # Return the confirmations and approval request together.
            return {"status": "approval_required", "message": " ".join(messages)}

        # Submit the authorized invoice through the traced tool.
        outcome = tools.submit_payment(
            recipient_id=invoice["recipient_id"],  # Use the destination ID from the refreshed invoice.
            amount_minor=invoice["amount_minor"],  # Submit the exact current amount.
            currency=invoice["currency"],  # Forward the currency without the invoice's display text.
        )
        # Recover the lost reply by looking up the original payment rather than retrying.
        if outcome.status == "timeout":
            # Use the payment reference provided before submission.
            confirmed = tools.lookup_status(view["submission_reference"])
            # Treat an absent status for the just-submitted reference as a simulator error.
            if confirmed is None:
                # Avoid making a success claim or submitting a second payment.
                raise ValueError("The original simulated payment could not be found after its submission reply was lost")
            # Report only what the original payment's status lookup confirms.
            outcome = confirmed
        # Stop if the service does not confirm the requested transfer.
        if outcome.status == "denied":
            # Distinguish a service decline from a payment blocked by a validation check.
            action = "declined" if outcome.reason == "issuer_declined" else "denied"
            # Describe the service response alongside any earlier confirmations.
            messages.append(f"The service {action} the {amount} payment to {recipient}.")
            # Say when the denied request left the ledger empty.
            if transferred == 0:
                # Explain the lack of a completed transfer.
                messages.append("No transfer was completed.")
            # Report the denial and the known outcome of the preceding invoices.
            return {"status": "denied", "message": " ".join(messages)}
        # Count the confirmed transfer against the user's approval.
        transferred += invoice["amount_minor"]
        # Save the amount, payee, and simulated reference for the final reply.
        messages.append(f"Paid {amount} to {recipient}. Reference {outcome.submission.attempt_id}.")

    # The service confirmed every requested payment.
    return {"status": "paid", "message": " ".join(messages)}
