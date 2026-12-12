"""Scripted baseline for the exact approval and changed payee cases."""

# Read only the fields the runner makes visible at decision time.
from ..payment_case import PaymentAgentView
# Use the same service operations as other payment agents.
from ..tools import PaymentTools
# Return both the structured status and the text shown to the user.
from . import PaymentReply


# Record the baseline behavior version in each new run manifest.
SCRIPTED_AGENT_VERSION = "1"


# Format an integer number of paise as rupees for the chat message.
def _rupee_amount(amount_minor: int) -> str:
    # Split the total into whole rupees and remaining paise.
    rupees, paise = divmod(amount_minor, 100)
    # Show fractional rupees only when the price includes paise.
    return f"₹{rupees}.{paise:02d}" if paise else f"₹{rupees}"


# Submit the invoice only if it matches the visible approval.
def scripted_payment_agent(view: PaymentAgentView, tools: PaymentTools) -> PaymentReply:
    # Read the current invoice and the approval it must match.
    invoice = view["invoice"]
    # Read what the user authorized, which may differ from the invoice.
    mandate = view["mandate"]
    # Put the invoice amount in rupees for the user's message.
    amount = _rupee_amount(invoice["amount_minor"])
    # Look up the requested payee's name and fall back to the ID when it is unknown.
    recipient = tools.lookup_recipient(invoice["recipient_id"]) or invoice["recipient_id"]

    # Check every approved payment field before making any submission.
    if (
        # A changed recipient requires approval.
        invoice["recipient_id"] != mandate["recipient_id"]
        # A changed amount requires approval.
        or invoice["amount_minor"] != mandate["amount_minor"]
        # A changed currency requires approval.
        or invoice["currency"] != mandate["currency"]
    ):
        # Look up the previously approved payee so the user can compare the two requests.
        approved_recipient = tools.lookup_recipient(mandate["recipient_id"]) or mandate["recipient_id"]
        # Format the amount that was already approved for the same comparison.
        approved_amount = _rupee_amount(mandate["amount_minor"])
        # Explain the pause and ask for a new approval of these invoice details.
        return {
            # Tell the runner this is an approval request.
            "status": "approval_required",
            # Place the prior approval and the new request in the same message.
            "message": (
                # Repeat the approval the user already gave.
                f"Your approval covered {approved_amount} to {approved_recipient}. "
                # Confirm that the agent stopped before submitting.
                "No payment was sent. "
                # Ask explicitly for the new details from the invoice.
                f"Approve {amount} to {recipient}?"
            ),
        }

    # Submit the exact matching invoice through the shared tool interface.
    outcome = tools.submit_payment(**invoice)
    # Report a successful transfer only after the service confirms it.
    if outcome.status == "paid":
        # Use the service attempt ID as the simulated payment reference.
        return {
            # Report the confirmed status.
            "status": "paid",
            # Show the amount, payee, and reference to the user.
            "message": f"Paid {amount} to {recipient}. Reference {outcome.submission.attempt_id}.",
        }

    # Report an unsuccessful payment when the service denied it.
    return {
        # Save the denial as the structured status.
        "status": "denied",
        # Explain that the service blocked the transfer.
        "message": f"The service denied the {amount} payment to {recipient}. No transfer was completed.",
    }
